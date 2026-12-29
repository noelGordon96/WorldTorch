"""Starts the app: installs it on this PC if needed (or starts the installed
copy, if it's the same version or newer), runs first-run setup
(the player's name, then creating a group or adding one a friend shared),
asks about any group whose folder is missing (find it, remove it from this
PC, or not now; never dropped without asking), then shows the main window
(worlds from all the player's groups) and checks for updates.

    python -m worldtorch.gui [--world-id <world ID> | --world "<shared world folder>"]

--world-id (used by desktop shortcuts) opens straight to that world and
plays it if it's free, wherever its folder is now in the player's groups.
--world does the same for the world in that folder; desktop shortcuts made
before world IDs use it.

Run as the uninstaller ("Uninstall WorldTorch.exe", the copy of the app kept
next to it; or with --uninstall), it opens only the uninstall windows
(uninstall_window.py). The installed copy keeps that copy in step each time
it starts (installation.refresh_uninstaller).
"""

import argparse
import sys
from dataclasses import replace

from pathlib import Path

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from .. import __version__, installation
from ..app_config import add_group, load_groups, same_folder, save_groups
from ..identity import load_identity
from ..shared_root import find_world_folders, group_name_from_folder, is_shared_root, read_group_name
from ..shortcuts import ShortcutError, create_start_menu_shortcut
from .main_window import APPLICATION_NAME, MainWindow
from .setup_dialogs import ask_first_group, ask_player_name
from .theme import apply_theme
from .uninstall_window import run_uninstaller


def parse_arguments(argv):
    parser = argparse.ArgumentParser(prog="worldtorch.gui", description=f"{APPLICATION_NAME} launcher.")
    parser.add_argument("--version", action="version", version=__version__)
    chosen_world = parser.add_mutually_exclusive_group()
    chosen_world.add_argument("--world-id", metavar="ID",
                              help="open straight to the shared world with this ID and play it")
    chosen_world.add_argument("--world", metavar="FOLDER", help="open straight to this shared world and play it")
    parser.add_argument("--uninstall", action="store_true",
                        help="open the uninstaller (what Uninstall WorldTorch.exe does)")
    parser.add_argument("--from-app", action="store_true",
                        help="with the uninstaller: started by the app's Uninstall button, so wait for it to close")
    return parser.parse_args(argv)


TASKBAR_APP_ID = "WorldTorch.Launcher"


def set_taskbar_identity():
    """Running from source, Windows groups the window under pythonw.exe and
    shows Python's icon on the taskbar; an app ID of its own makes the
    taskbar show the window's icon (the app's). The packaged exe already
    carries the icon, so it keeps Windows' default (matching its shortcuts)."""
    if installation.is_packaged():
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(TASKBAR_APP_ID)
    except (AttributeError, OSError):
        pass  # not Windows, or the call failed: only the taskbar icon is affected


def install_if_needed(argv):
    """The packaged exe, run from outside its install folder. If the
    installed copy is the same version or newer, start it instead (never
    downgrade it). Otherwise (no installed copy, or this exe is newer) copy
    this exe there, add a Start menu shortcut and start that copy. True if
    it started the installed copy (this process should then exit)."""
    installation.remove_previous_executable()
    if not installation.needs_install():
        return False
    if not installation.should_replace_installed_copy():
        try:
            installation.launch(installation.installed_executable(), argv)
        except OSError as error:
            QMessageBox.warning(None, APPLICATION_NAME, f"Couldn't start the installed app ({error}). It runs "
                                "from here this time.")
            return False
        return True
    try:
        installed = installation.install_running_copy()
    except OSError as error:
        QMessageBox.warning(None, APPLICATION_NAME, f"Couldn't install the app on this PC ({error}). It runs from "
                            "here this time.")
        return False
    try:
        create_start_menu_shortcut(installed)
    except ShortcutError:
        pass  # the app still works; it just has no Start menu entry
    installation.launch(installed, argv)
    return True


def name_for_moved_group(group, new_folder):
    """The group's name once its folder is found somewhere new: the name in
    the folder's marker file if it has one; otherwise the group's own name,
    unless that was only guessed from the old folder's name (no name was ever
    given), in which case it's guessed again from the new folder."""
    named = read_group_name(new_folder)
    if named:
        return named
    if group.name == group_name_from_folder(group.path):
        return group_name_from_folder(new_folder)
    return group.name


def pick_moved_group_folder(group, other_groups=(), parent=None):
    """Ask where a group's shared folder is now. Returns the group at its new
    folder (named as name_for_moved_group says, keeping its nickname and
    player name), or None if the player
    cancelled. A folder another of the player's groups (other_groups) already
    uses is refused: a missing folder is never swapped for another group's.
    A folder whose marker names a different group is only used once the
    player confirms (its group may have been renamed for everyone)."""
    shown = group.display_name
    while True:
        chosen = QFileDialog.getExistingDirectory(parent, f"Where is the shared folder of \"{shown}\" now?",
                                                  str(group.path.parent))
        if not chosen:
            return None
        if not is_shared_root(chosen):
            QMessageBox.warning(parent, APPLICATION_NAME, f"{chosen} isn't a group's shared folder. Pick the folder "
                                "named WorldTorch (group name).")
            continue
        taken = next((other for other in other_groups if same_folder(other.path, chosen)), None)
        if taken is not None:
            QMessageBox.warning(parent, APPLICATION_NAME, f"{chosen} is the shared folder of your group "
                                f"\"{taken.display_name}\", so it can't be \"{shown}\"'s too. Pick \"{shown}\"'s "
                                "own folder, or, if it's gone, choose Remove from this PC.")
            continue
        named = read_group_name(chosen)
        if named and named.casefold() != group.name.casefold():
            answer = QMessageBox.question(
                parent, APPLICATION_NAME,
                f"{chosen} is the shared folder of the group \"{named}\", not \"{group.name}\".\n\nUse it for "
                f"\"{shown}\" anyway? Only if that's the same group under a new name (say, it was renamed for "
                f"everyone); its name becomes \"{named}\".")
            if answer != QMessageBox.StandardButton.Yes:
                continue
        return replace(group, name=name_for_moved_group(group, chosen), path=Path(chosen))


def ask_about_missing_group(group, other_groups=()):
    """A group's folder isn't where the config says. Ask what to do: find it
    (point the group at where its folder is now), remove the group from this
    PC, or not now. The group is only ever removed when the player says so,
    and never pointed at a folder one of other_groups uses (see
    pick_moved_group_folder). Returns the group at its new folder, None to
    remove it, or the group unchanged to keep it as it is."""
    while True:
        box = QMessageBox()
        box.setWindowTitle(APPLICATION_NAME)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"The shared folder of your group \"{group.display_name}\" isn't at {group.path}.")
        box.setInformativeText(
            "Find it: pick where the folder is now (if it moved, or OneDrive put it somewhere else).\n"
            "Remove from this PC: forget the group here. Its shared folder and worlds aren't touched, and you can "
            "add it again later.\n"
            "Not now: keep the group; its worlds don't show until the folder is back, and you're asked again next "
            "time.")
        find_button = box.addButton("Find it...", QMessageBox.ButtonRole.AcceptRole)
        remove_button = box.addButton("Remove from this PC", QMessageBox.ButtonRole.DestructiveRole)
        not_now_button = box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(not_now_button)
        box.setEscapeButton(not_now_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is find_button:
            found = pick_moved_group_folder(group, other_groups)
            if found is not None:
                return found
            continue  # cancelled the folder picker: ask again
        if clicked is remove_button:
            return None
        return group


def choose_groups(ask_missing=ask_about_missing_group):
    """The player's groups from the config. First run asks to create one or
    add one a friend shared. For each group whose folder is missing, the
    player chooses to find it, remove it from this PC or leave it for now
    (ask_missing, given the group and the player's other groups, whose
    folders it can't take); a group is never dropped without asking. Returns
    the list of groups, or None if the player cancelled first-run setup."""
    groups = load_groups()
    if not groups:
        group = ask_first_group()
        if group is None:
            return None
        return add_group(group.name, group.path, group.nickname)
    kept = []
    changed = False
    for index, group in enumerate(groups):
        if group.path.is_dir():
            kept.append(group)
            continue
        answer = ask_missing(group, kept + groups[index + 1:])
        if answer is None:
            changed = True  # the player removed it
        else:
            kept.append(answer)
            changed = changed or answer != group
    if changed:
        save_groups(kept)
    return kept


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    arguments = parse_arguments(argv)
    set_taskbar_identity()  # before any window is shown
    application = QApplication.instance() or QApplication([sys.argv[0]])
    application.setApplicationName(APPLICATION_NAME)
    application.setApplicationVersion(__version__)
    # The window hides to the tray during play, so closing the last
    # visible window mustn't end the app; the main window quits it.
    application.setQuitOnLastWindowClosed(False)
    apply_theme(application)

    if installation.is_uninstaller() or arguments.uninstall:
        return run_uninstaller(from_app=arguments.from_app)
    if install_if_needed(argv):
        return 0
    if installation.is_installed_copy():
        installation.refresh_uninstaller()  # in step after an install or update
    try:
        identity = load_identity()
    except (OSError, ValueError, KeyError) as error:
        QMessageBox.critical(None, APPLICATION_NAME, f"Couldn't read this install's player identity: {error}")
        return 1
    first_run = identity is None
    if first_run:
        identity = ask_player_name()
        if identity is None:
            return 0
    try:
        groups = choose_groups()
    except (OSError, ValueError) as error:
        QMessageBox.critical(None, APPLICATION_NAME, f"Couldn't save your groups: {error}")
        return 1
    if groups is None:
        return 0
    present = [group for group in groups if group.path.is_dir()]

    window = MainWindow(identity, open_world_folder=arguments.world, groups=groups, open_world_id=arguments.world_id)
    window.show()
    window.check_for_updates()
    if present and not any(find_world_folders(group.path) for group in present):
        window.add_world()
    return application.exec()
