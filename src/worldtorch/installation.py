"""Where the app lives on this PC: installed locally, never in the shared
folder.

The app ships as one packaged exe. Run from anywhere else (Downloads, a USB
stick, the shared folder), it copies itself to
%LOCALAPPDATA%\\Programs\\WorldTorch and starts that copy, which adds a
Start menu shortcut. That's done only when there's no installed copy yet,
or the running exe is a newer version than it. If the installed copy is the
same version or newer, the running exe just starts it, so a downloaded exe
kept and run like a portable program never downgrades the app
(should_replace_installed_copy). The updater (updater.py) replaces this
installed copy. The installed copy's version is recorded next to it
(installed_version.json) whenever it's installed or updated. Running from
source, nothing is installed.

The uninstaller is a copy of the installed exe kept next to it, named
"Uninstall WorldTorch.exe" (uninstaller_executable). Run under that name,
the app opens only its uninstall window (is_uninstaller; see uninstall.py).
The installed copy refreshes it each time it starts (refresh_uninstaller),
so it's in step after an install or an update.
"""

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from . import __version__
from .json_files import read_json, write_json_atomically

INSTALL_FOLDER_NAME = "WorldTorch"
INSTALLED_EXECUTABLE_NAME = "WorldTorch.exe"
UNINSTALLER_EXECUTABLE_NAME = "Uninstall WorldTorch.exe"
INSTALLED_VERSION_FILE_NAME = "installed_version.json"
INSTALLED_VERSION_FORMAT_VERSION = 1


def is_packaged():
    """Whether this is the packaged exe (not running from source)."""
    return bool(getattr(sys, "frozen", False))


def install_folder():
    return Path(os.environ["LOCALAPPDATA"]) / "Programs" / INSTALL_FOLDER_NAME


def installed_executable():
    return install_folder() / INSTALLED_EXECUTABLE_NAME


def previous_executable():
    """Where the updater moves the replaced exe (it can't be deleted while it runs)."""
    executable = installed_executable()
    return executable.with_name(executable.name + ".old")


def running_executable():
    """The packaged exe that's running, or None when running from source."""
    return Path(sys.executable) if is_packaged() else None


def _same_file(first, second):
    return str(Path(first).resolve()).lower() == str(Path(second).resolve()).lower()


def is_installed_copy():
    """Whether the running exe is the installed copy on this PC."""
    running = running_executable()
    return running is not None and _same_file(running, installed_executable())


def needs_install():
    """Whether this packaged exe is running from somewhere other than its install folder."""
    return is_packaged() and not is_installed_copy()


def installed_version_path():
    return installed_executable().with_name(INSTALLED_VERSION_FILE_NAME)


def installed_version():
    """The installed copy's version, as recorded when it was installed or
    updated. None if there's no installed copy, or its version wasn't
    recorded or can't be read."""
    if not installed_executable().is_file():
        return None
    try:
        version = read_json(installed_version_path()).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return version.strip() if isinstance(version, str) and version.strip() else None


def record_installed_version(version):
    """Record the installed copy's version next to it. A failure is ignored:
    the exe is already in place, and a missing record only means the next
    exe run from elsewhere installs itself."""
    try:
        write_json_atomically(installed_version_path(), {
            "format_version": INSTALLED_VERSION_FORMAT_VERSION,
            "version": version,
        })
    except OSError:
        pass


def should_replace_installed_copy(running_version=__version__):
    """Whether the running exe (of running_version), run from outside its
    install folder, should install itself: only when there's no installed
    copy, or it's older than running_version. An installed copy whose
    version isn't known (not recorded, or not a version number) can't be
    shown to be the same or newer, so it's replaced."""
    if not installed_executable().is_file():
        return True
    installed = installed_version()
    if installed is None:
        return True
    from .updater import UpdateError, version_key  # imported here: updater needs this module
    try:
        return version_key(running_version) > version_key(installed)
    except UpdateError:
        return True


def install_running_copy():
    """Copy the running exe to the install folder (written to a temporary
    name, then renamed into place), and record its version. Returns the
    installed exe's path."""
    running = running_executable()
    if running is None:
        raise RuntimeError("Only the packaged exe can be installed.")
    target = installed_executable()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
    shutil.copy2(running, temporary)
    try:
        if target.exists():
            # A copy that's running can't be overwritten, but it can be moved aside.
            os.replace(target, previous_executable())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    record_installed_version(__version__)
    return target


def uninstaller_executable():
    """The uninstaller: a copy of the installed exe, next to it."""
    return install_folder() / UNINSTALLER_EXECUTABLE_NAME


def is_uninstaller():
    """Whether the running exe is the uninstaller (the app's exe under the uninstaller's name)."""
    running = running_executable()
    return running is not None and running.name.lower() == UNINSTALLER_EXECUTABLE_NAME.lower()


def refresh_uninstaller():
    """Make the uninstaller a copy of the installed exe, if it's missing or
    isn't one (its size or time differs: copies keep the time). Written to a
    temporary name, then renamed into place. Returns whether it's in step
    afterwards; a failure (say, it's running) is left for the next start."""
    source, target = installed_executable(), uninstaller_executable()
    try:
        if not source.is_file():
            return False
        if target.is_file():
            source_status, target_status = source.stat(), target.stat()
            if (source_status.st_size == target_status.st_size
                    and int(source_status.st_mtime) == int(target_status.st_mtime)):
                return True
        temporary = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            shutil.copy2(source, temporary)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def remove_previous_executable():
    """Delete the exe an update replaced, once it's no longer running."""
    try:
        previous_executable().unlink(missing_ok=True)
    except OSError:
        pass  # still running or locked: try again next start


def clean_launch_environment(environment=None):
    """A copy of environment (default: this process's) for starting another
    packaged exe: without the variables PyInstaller sets for this exe
    (_PYI_..., and _MEIPASS2 from older builds), and with
    PYINSTALLER_RESET_ENVIRONMENT=1, which tells the new exe's bootloader to
    ignore any it still finds. Otherwise the new exe takes itself for a
    child of this one and loads its files from this exe's temporary folder,
    which this exe deletes as it exits ("No module named '_socket'")."""
    environment = dict(os.environ if environment is None else environment)
    for name in list(environment):
        if name.upper().startswith("_PYI_") or name.upper() == "_MEIPASS2":
            del environment[name]
    environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return environment


def launch(executable, arguments=(), start=subprocess.Popen):
    """Start the exe on its own (it keeps running after this process exits),
    with a clean environment (clean_launch_environment)."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    start([str(executable), *arguments], close_fds=True, creationflags=flags,
          cwd=str(Path(executable).parent), env=clean_launch_environment())
