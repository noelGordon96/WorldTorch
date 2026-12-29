"""Desktop shortcuts that open the launcher straight to one shared world,
and the installed app's Start menu shortcut. find_shortcuts_to finds them
again (by the exe they open), for the uninstaller to remove.

A shortcut runs the launcher with --world-id <world ID>, which skips the
world picker and starts playing that world. The world is found by its ID in
the player's groups, so the shortcut keeps working when the world's folder
or its group's folder is renamed or moved. In the packaged exe the shortcut
points at the exe; when running from source it points at pythonw.exe with
-m worldtorch.gui, started in the src folder.

Windows has no Python API for .lnk files without an extra package, so the
shortcut is made by PowerShell through the WScript.Shell COM object. The
values are passed in environment variables, never pasted into the script,
so a world name can't change what the script does.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

_INVALID_FILE_NAME_CHARACTERS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

_CREATE_SHORTCUT_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$folder = [Environment]::GetFolderPath($env:OGS_SHORTCUT_SPECIAL_FOLDER)
$path = Join-Path $folder $env:OGS_SHORTCUT_FILE_NAME
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($path)
$shortcut.TargetPath = $env:OGS_SHORTCUT_TARGET
$shortcut.Arguments = $env:OGS_SHORTCUT_ARGUMENTS
$shortcut.WorkingDirectory = $env:OGS_SHORTCUT_WORKING_FOLDER
$shortcut.Description = $env:OGS_SHORTCUT_DESCRIPTION
if ($env:OGS_SHORTCUT_ICON) { $shortcut.IconLocation = $env:OGS_SHORTCUT_ICON }
$shortcut.Save()
Write-Output $path
"""

_FIND_SHORTCUTS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
foreach ($name in $env:OGS_SHORTCUT_SPECIAL_FOLDERS.Split(';')) {
    $folder = [Environment]::GetFolderPath($name)
    if (-not $folder -or -not (Test-Path -LiteralPath $folder)) { continue }
    foreach ($file in Get-ChildItem -LiteralPath $folder -Filter '*.lnk' -File) {
        try { $target = $shell.CreateShortcut($file.FullName).TargetPath } catch { continue }
        if ($target -and ($target -ieq $env:OGS_SHORTCUT_TARGET)) { Write-Output $file.FullName }
    }
}
"""

# Where the app makes shortcuts: world shortcuts on the desktop, its own in the Start menu.
APP_SHORTCUT_SPECIAL_FOLDERS = ("Desktop", "Programs")


class ShortcutError(Exception):
    """The shortcut couldn't be made, explained for the player."""


def shortcut_file_name(world):
    """The .lnk file's name for a world: its name, without characters
    Windows doesn't allow in file names."""
    name = _INVALID_FILE_NAME_CHARACTERS.sub("", world.world_name).strip(" .") or "Shared world"
    return f"{name}.lnk"


def shortcut_command(world):
    """(target exe, arguments, working folder) that open the launcher on this world."""
    world_argument = f"--world-id {world.world_id}"
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable)
        return executable, world_argument, executable.parent
    python_folder = Path(sys.executable).parent
    windowless_python = python_folder / "pythonw.exe"
    target = windowless_python if windowless_python.is_file() else Path(sys.executable)
    source_root = Path(__file__).resolve().parent.parent
    return target, f"-m worldtorch.gui {world_argument}", source_root


def create_desktop_shortcut(world, icon_file=None):
    """Make (or replace) a desktop shortcut that plays this world. Returns
    the shortcut's path. icon_file: an exe or .ico to show, such as the
    game's own exe; the launcher's icon if None."""
    target, arguments, working_folder = shortcut_command(world)
    return _create_shortcut("Desktop", shortcut_file_name(world), target, arguments, working_folder,
                            f"Play the shared world {world.world_name}", icon_file)


def create_start_menu_shortcut(executable):
    """Make (or replace) the app's Start menu shortcut. Returns its path."""
    executable = Path(executable)
    return _create_shortcut("Programs", "WorldTorch.lnk", executable, "", executable.parent,
                            "WorldTorch launcher", None)


def find_shortcuts_to(executable, special_folders=APP_SHORTCUT_SPECIAL_FOLDERS):
    """The .lnk files directly in these special folders (the desktop and the
    Start menu's Programs, by default) that open executable: the shortcuts
    the app made, world shortcuts and its Start menu entry. Returns a list
    of Paths; raises ShortcutError if they can't be looked for."""
    environment = dict(os.environ)
    environment.update({
        "OGS_SHORTCUT_SPECIAL_FOLDERS": ";".join(special_folders),
        "OGS_SHORTCUT_TARGET": str(executable),
    })
    completed = _run_powershell(_FIND_SHORTCUTS_SCRIPT, environment, "look for the app's shortcuts")
    return [Path(line.strip()) for line in completed.stdout.splitlines() if line.strip()]


def _run_powershell(script, environment, doing):
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            env=environment, capture_output=True, text=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ShortcutError(f"Couldn't run PowerShell to {doing}: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or f"exit code {completed.returncode}"
        raise ShortcutError(f"Couldn't {doing}: {detail}")
    return completed


def _create_shortcut(special_folder, file_name, target, arguments, working_folder, description, icon_file):
    environment = dict(os.environ)
    environment.update({
        "OGS_SHORTCUT_SPECIAL_FOLDER": special_folder,
        "OGS_SHORTCUT_FILE_NAME": file_name,
        "OGS_SHORTCUT_TARGET": str(target),
        "OGS_SHORTCUT_ARGUMENTS": arguments,
        "OGS_SHORTCUT_WORKING_FOLDER": str(working_folder),
        "OGS_SHORTCUT_DESCRIPTION": description,
        "OGS_SHORTCUT_ICON": f"{icon_file},0" if icon_file else "",
    })
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", _CREATE_SHORTCUT_SCRIPT],
            env=environment, capture_output=True, text=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ShortcutError(f"Couldn't run PowerShell to make the shortcut: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or f"exit code {completed.returncode}"
        raise ShortcutError(f"Couldn't make the shortcut: {detail}")
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        raise ShortcutError("PowerShell didn't say where it put the shortcut.")
    return Path(lines[-1].strip())
