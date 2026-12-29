"""Removing the app from this PC (the uninstaller's work; its window is
gui/uninstall_window.py).

Only the local install is touched: the installed exe and its version
record, the uninstaller itself, and the shortcuts the app made (world
shortcuts on the desktop, its Start menu entry). Shared group folders and
shared worlds are never touched: they belong to the whole group, and have
to be removed by hand. This PC's settings (app_config.app_home_folder: the
player's identity, groups, settings, local backups and log) are only
cleared if the player chooses to.

The uninstaller won't go on while WorldTorch is running (find_running_apps),
or while anything on this PC isn't in good standing (find_uninstall_blockers):
a world this player still holds (a session that didn't finish, or a failed
put-back), one they put in maintenance, or a world or group that can't be
checked. Uninstalling then would strand a lock for everyone else. It never
releases a lock itself: that's done in the main app.

The running uninstaller can't delete its own exe, so once it's done it
starts a hidden PowerShell that deletes it after it closes, then the
install folder if it's empty (schedule_self_delete).
"""

import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from . import installation
from .app_config import app_home_folder
from .claims import ClaimKind, is_superseded
from .shared_root import find_world_folders
from .shortcuts import ShortcutError, find_shortcuts_to
from .world import open_world

# How long the uninstaller waits for the app to close when the app's Uninstall button started it.
APP_CLOSE_WAIT_SECONDS = 30
APP_CLOSE_POLL_SECONDS = 0.5
# How long the self-delete keeps trying to delete the uninstaller after it closes.
SELF_DELETE_ATTEMPTS = 120
SELF_DELETE_INTERVAL_MILLISECONDS = 500

_SELF_DELETE_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
for ($attempt = 0; $attempt -lt [int]$env:OGS_UNINSTALL_ATTEMPTS; $attempt++) {
    Start-Sleep -Milliseconds ([int]$env:OGS_UNINSTALL_INTERVAL)
    Remove-Item -LiteralPath $env:OGS_UNINSTALL_EXECUTABLE -Force
    if (-not (Test-Path -LiteralPath $env:OGS_UNINSTALL_EXECUTABLE)) { break }
}
$folder = $env:OGS_UNINSTALL_FOLDER
if ($folder -and (Test-Path -LiteralPath $folder) -and -not (Get-ChildItem -LiteralPath $folder -Force)) {
    Remove-Item -LiteralPath $folder -Force
}
"""


@dataclass(frozen=True)
class UninstallBlocker:
    """Something that holds the uninstall up: where (a world, or a group) and why."""
    place: str
    reason: str


@dataclass
class UninstallResult:
    removed: list = field(default_factory=list)   # Paths that were deleted
    problems: list = field(default_factory=list)  # what couldn't be removed, explained

    @property
    def succeeded(self):
        return not self.problems


def find_running_apps(own_process_id=None):
    """WorldTorch processes running on this PC (by the app's exe name), not counting this one."""
    own_process_id = os.getpid() if own_process_id is None else own_process_id
    wanted = installation.INSTALLED_EXECUTABLE_NAME.lower()
    found = []
    for process in psutil.process_iter(["name"]):
        name = process.info.get("name")
        if name and name.lower() == wanted and process.pid != own_process_id:
            found.append(process)
    return found


def wait_for_app_to_close(timeout_seconds=APP_CLOSE_WAIT_SECONDS, find=find_running_apps, sleep=time.sleep,
                          clock=time.monotonic):
    """Wait up to timeout_seconds for WorldTorch to close (the app's Uninstall
    button closes it as it starts the uninstaller). Returns what's still
    running: empty once it has closed."""
    deadline = clock() + timeout_seconds
    running = find()
    while running and clock() < deadline:
        sleep(APP_CLOSE_POLL_SECONDS)
        running = find()
    return running


def find_uninstall_blockers(identity, groups, open_world_at=open_world, find_worlds=find_world_folders):
    """What on this PC isn't in good standing, in every world of the player's
    groups: a session of this player's that's still active (it didn't finish,
    or putting the world back failed; one another player took over doesn't
    count), a world they put in maintenance, a group whose folder is missing,
    and a world or claim file that can't be read (it can't be shown to be in
    good standing). Returns a list of UninstallBlocker; empty means it can go
    ahead. No identity yet means nothing can be held."""
    if identity is None:
        return []
    blockers = []
    for group in groups:
        group_place = f"The group \"{group.display_name}\""
        if not Path(group.path).is_dir():
            blockers.append(UninstallBlocker(group_place, f"Its shared folder isn't at {group.path}, so its worlds "
                                             "can't be checked. Find it, or forget the group, in WorldTorch."))
            continue
        try:
            folders = find_worlds(group.path)
        except OSError as error:
            blockers.append(UninstallBlocker(group_place, f"Its worlds can't be listed: {error}"))
            continue
        for folder in folders:
            try:
                world = open_world_at(folder)
                snapshot = world.read_claims()
            except (OSError, ValueError) as error:
                blockers.append(UninstallBlocker(f"{Path(folder).name} ({group.display_name})",
                                                 f"The world can't be read: {error}"))
                continue
            place = f"{world.world_name} ({group.display_name})"
            if snapshot.unreadable_files:
                blockers.append(UninstallBlocker(place, "Some of its claim files can't be read (they may still be "
                                                 "syncing), so it can't be checked. Try again in a moment."))
            for claim in snapshot.claims:
                if claim.player_id != identity.player_id or not claim.is_active:
                    continue
                if claim.kind is ClaimKind.MAINTENANCE:
                    blockers.append(UninstallBlocker(place, "You put it in maintenance. Clear maintenance in "
                                                     "WorldTorch."))
                elif claim.put_back_failed:
                    blockers.append(UninstallBlocker(place, "Putting it back failed, so you still hold it. Put it "
                                                     "back in WorldTorch."))
                elif not is_superseded(claim, snapshot.claims):
                    blockers.append(UninstallBlocker(place, "You still hold it: your last session didn't finish "
                                                     "putting it back. Resume or put it back in WorldTorch."))
    return blockers


def app_files():
    """The install folder's files besides the uninstaller: the exe, the one
    an update replaced, one an update left half-copied, the version record,
    and leftover temporary copies."""
    executable = installation.installed_executable()
    files = [executable, installation.previous_executable(), executable.with_name(f"{executable.name}.new"),
             installation.installed_version_path()]
    folder = installation.install_folder()
    if folder.is_dir():
        for prefix in (installation.INSTALLED_EXECUTABLE_NAME, installation.UNINSTALLER_EXECUTABLE_NAME):
            files.extend(sorted(folder.glob(f"{prefix}.*.tmp")))
    return files


def _same_file(first, second):
    return str(Path(first)).lower() == str(Path(second)).lower()


def uninstall(clear_settings, find_shortcuts=find_shortcuts_to, running_uninstaller=None):
    """Remove the app from this PC: its shortcuts, the installed exe and its
    files, and, if clear_settings, this PC's settings folder. The running
    uninstaller (running_uninstaller, the running exe if not given) is left
    for schedule_self_delete; an uninstaller that isn't running is removed
    too, and the install folder if that leaves it empty. Shared folders are
    never touched. Returns an UninstallResult."""
    result = UninstallResult()
    running = installation.running_executable() if running_uninstaller is None else running_uninstaller
    try:
        shortcuts = find_shortcuts(installation.installed_executable())
    except ShortcutError as error:
        shortcuts = []
        result.problems.append(f"The shortcuts couldn't be looked for, so any on the desktop or in the Start menu "
                               f"are left: {error}")
    files = list(shortcuts) + app_files()
    uninstaller = installation.uninstaller_executable()
    if running is None or not _same_file(running, uninstaller):
        files.append(uninstaller)
    for path in files:
        path = Path(path)
        if not path.exists():
            continue
        try:
            path.unlink()
            result.removed.append(path)
        except OSError as error:
            result.problems.append(f"Couldn't delete {path}: {error}")
    folder = installation.install_folder()
    try:
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            result.removed.append(folder)
    except OSError:
        pass  # left for schedule_self_delete
    if clear_settings:
        home = app_home_folder()
        if home.exists():
            try:
                shutil.rmtree(home)
                result.removed.append(home)
            except OSError as error:
                result.problems.append(f"Couldn't clear this PC's settings in {home}: {error}")
    return result


def schedule_self_delete(executable, folder=None, start=subprocess.Popen):
    """Delete the running uninstaller (executable) once it has closed, and
    then folder if it's empty: a hidden PowerShell keeps trying for about a
    minute. Raises OSError if it can't be started."""
    environment = dict(os.environ)
    environment.update({
        "OGS_UNINSTALL_EXECUTABLE": str(executable),
        "OGS_UNINSTALL_FOLDER": str(folder) if folder is not None else "",
        "OGS_UNINSTALL_ATTEMPTS": str(SELF_DELETE_ATTEMPTS),
        "OGS_UNINSTALL_INTERVAL": str(SELF_DELETE_INTERVAL_MILLISECONDS),
    })
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    start(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
           "-Command", _SELF_DELETE_SCRIPT],
          env=environment, close_fds=True, creationflags=flags,
          cwd=tempfile.gettempdir())  # not the install folder, which it removes
