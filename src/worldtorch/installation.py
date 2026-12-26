"""Where the app lives on this PC: installed locally, never in the shared
folder.

The app ships as one packaged exe. Run from anywhere else (Downloads, a USB
stick, the shared folder), it copies itself to
%LOCALAPPDATA%\\Programs\\WorldTorch and starts that copy, which adds a
Start menu shortcut. The updater (updater.py) replaces this installed copy.
Running from source, nothing is installed.
"""

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

INSTALL_FOLDER_NAME = "WorldTorch"
INSTALLED_EXECUTABLE_NAME = "WorldTorch.exe"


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


def install_running_copy():
    """Copy the running exe to the install folder (written to a temporary
    name, then renamed into place). Returns the installed exe's path."""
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
    return target


def remove_previous_executable():
    """Delete the exe an update replaced, once it's no longer running."""
    try:
        previous_executable().unlink(missing_ok=True)
    except OSError:
        pass  # still running or locked: try again next start


def launch(executable, arguments=()):
    """Start the exe on its own (it keeps running after this process exits)."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(executable), *arguments], close_fds=True, creationflags=flags,
                     cwd=str(Path(executable).parent))
