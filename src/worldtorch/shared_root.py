"""A group's shared root folder: one folder a group of friends shares once,
holding everything that group shares. A player can belong to several
groups, each with its own shared root, and each group sees only its own.

    WorldTorch (<group name>)/     the shared root, named by whoever set it up
        worldtorch.json            marks the folder as a shared root, with the group's name
        <Game>/                    one folder per game (the profile's display name)
            <World>/               one folder per shared world (see world.py)
        updates/                   new builds of the app, copied in by the first
                                   player to download one (see updater.py)
        player_logs/               per player: <player ID>.log, their log lines for the
                                   group's worlds, written only by them (see activity_log.py)

A shared root made before the app was called WorldTorch is marked by
offline_game_server.json instead. It's still recognised, and its marker is
read and written where it is (it isn't renamed, so a friend on an older
build still sees the folder).

The app itself installs on each PC, never in a shared root. Each player's
config (app_config.py) lists their groups and where each shared root is on
their PC.
"""

import os
import re
from pathlib import Path

from .json_files import read_json, write_json_atomically
from .world import WORLD_SETTINGS_FILE_NAME, open_world

SHARED_ROOT_FORMAT_VERSION = 1
ROOT_MARKER_FILE_NAME = "worldtorch.json"
# The marker of a shared root made before the app was called WorldTorch.
LEGACY_ROOT_MARKER_FILE_NAME = "offline_game_server.json"
UPDATES_FOLDER_NAME = "updates"
GROUP_FOLDER_NAME_FORMAT = "WorldTorch ({})"
_GROUP_FOLDER_NAME_PATTERN = re.compile(r"WorldTorch \((.+)\)")
_INVALID_FOLDER_NAME_CHARACTERS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class GroupFolderRenameError(Exception):
    """A group's shared folder couldn't be renamed, explained for the player."""


def safe_folder_name(text):
    """A folder name from text, without characters Windows doesn't allow."""
    return _INVALID_FOLDER_NAME_CHARACTERS.sub("", text).strip(" .")


def marker_path(folder):
    """The shared root's marker file: worldtorch.json, or the older
    offline_game_server.json if only that one is there."""
    folder = Path(folder)
    marker = folder / ROOT_MARKER_FILE_NAME
    legacy = folder / LEGACY_ROOT_MARKER_FILE_NAME
    return legacy if not marker.is_file() and legacy.is_file() else marker


def is_shared_root(folder):
    return marker_path(folder).is_file()


def prepare_shared_root(folder, group_name=None):
    """Create the shared root (if needed) and mark it, recording the group's
    name. An existing marker (either name) is left as it is. Returns its Path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    marker = marker_path(folder)
    if not marker.exists():
        data = {
            "format_version": SHARED_ROOT_FORMAT_VERSION,
            "about": "The shared folder of WorldTorch: a folder per game, a folder per world under it.",
        }
        if group_name:
            data["group_name"] = group_name.strip()
        write_json_atomically(marker, data)
    return folder


def group_folder_name(group_name):
    """The shared root's folder name for a group: WorldTorch (<group name>)."""
    name = safe_folder_name(group_name)
    if not name:
        raise ValueError(f"{group_name!r} can't be used as a group's name.")
    return GROUP_FOLDER_NAME_FORMAT.format(name)


def rename_shared_root(root, group_name):
    """Rename a group for everyone: write the new name into the shared
    folder's marker file and rename the folder to WorldTorch (<group name>)
    next to where it is, so the two always match. Nothing on this PC needs
    changing: its worlds are found by scanning the folder. A folder already
    named so only has its marker updated. Renaming the
    folder is refused while any world in it is claimed (by anyone, live or
    not), so nobody's session loses its folder
    partway, or while a claim can't be read; every other member then has to
    point their app at the renamed folder (Find it). If the folder can't be
    renamed, the marker's old name is put back. Returns the folder.
    Raises GroupFolderRenameError."""
    root = Path(root)
    group_name = group_name.strip()
    target = root.parent / group_folder_name(group_name)
    if str(target) == str(root):
        _write_marker_group_name(root, group_name)
        return root
    if target.exists() and str(target).lower() != str(root).lower():
        raise GroupFolderRenameError(f"The folder wasn't renamed: {target} already exists.")
    _check_no_world_is_claimed(root)
    marker = marker_path(root)
    try:
        previous_marker = read_json(marker)
    except (OSError, ValueError) as error:
        raise GroupFolderRenameError(f"The shared folder's marker file couldn't be read ({error}), so nothing was "
                                     "renamed.") from error
    _write_marker_group_name(root, group_name)
    try:
        os.rename(root, target)
    except OSError as error:
        try:
            write_json_atomically(marker, previous_marker)
        except OSError:
            pass  # the folder keeps its old name either way; only the marker's name would differ
        raise GroupFolderRenameError(
            f"The folder wasn't renamed ({error}), so the group's name wasn't changed for everyone. OneDrive "
            f"refuses some folder renames: rename it to {target.name} in File Explorer or on OneDrive's website, "
            "then pick it with Find it when the app asks, and rename the group again.") from error
    return target


def _write_marker_group_name(root, group_name):
    """Record the group's name in the shared folder's marker file, keeping
    whatever else it holds. Raises GroupFolderRenameError if it can't."""
    marker = marker_path(root)
    try:
        data = read_json(marker)
        if not isinstance(data, dict):
            raise ValueError("it isn't a JSON object")
        data["group_name"] = group_name
        write_json_atomically(marker, data)
    except (OSError, ValueError) as error:
        raise GroupFolderRenameError(f"The group's name couldn't be written into {marker} ({error}), so "
                                     "nothing was renamed for everyone.") from error


def _check_no_world_is_claimed(root):
    """Raise GroupFolderRenameError if anyone has one of the root's worlds
    (or it's in maintenance), or a world's claims can't be read yet."""
    busy = []
    for folder in find_world_folders(root):
        try:
            snapshot = open_world(folder).read_claims()
        except (OSError, ValueError):
            busy.append(folder.name)
            continue
        if snapshot.unreadable_files or any(claim.is_active for claim in snapshot.claims):
            busy.append(folder.name)
    if busy:
        raise GroupFolderRenameError(f"The folder wasn't renamed: someone has {', '.join(busy)} (or it's in "
                                     "maintenance, or its claims can't be read yet). Try again once they're "
                                     "released.")


def read_group_name(folder):
    """The group's name from the shared root's marker file, or None if it
    has none (roots made before groups) or can't be read yet."""
    try:
        data = read_json(marker_path(folder))
    except (OSError, ValueError):
        return None
    name = data.get("group_name") if isinstance(data, dict) else None
    return name.strip() if isinstance(name, str) and name.strip() else None


def group_name_from_folder(folder):
    """A group's name guessed from its folder: X for "WorldTorch (X)",
    otherwise the folder's own name."""
    name = Path(folder).name
    match = _GROUP_FOLDER_NAME_PATTERN.fullmatch(name)
    return match.group(1) if match else name


def game_folder(root, profile):
    """The game's folder in the shared root."""
    name = safe_folder_name(profile.display_name)
    if not name or name.lower() == UPDATES_FOLDER_NAME:
        raise ValueError(f"{profile.display_name!r} can't be used as a game's folder name.")
    return Path(root) / name


def world_folder(root, profile, world_name):
    """Where a world called world_name goes in the shared root."""
    name = safe_folder_name(world_name)
    if not name:
        raise ValueError(f"{world_name!r} can't be used as a world's folder name.")
    return game_folder(root, profile) / name


def updates_folder(root):
    return Path(root) / UPDATES_FOLDER_NAME


def find_world_folders(root):
    """Every shared world folder in the shared root (<Game>/<World>/ with a
    world.json), sorted. Empty if the root can't be read."""
    found = []
    try:
        games = [entry for entry in Path(root).iterdir() if entry.is_dir()]
    except OSError:
        return []
    for game in games:
        if game.name.lower() == UPDATES_FOLDER_NAME or game.name.startswith("."):
            continue
        try:
            found.extend(entry for entry in game.iterdir() if (entry / WORLD_SETTINGS_FILE_NAME).is_file())
        except OSError:
            continue
    return sorted(found, key=lambda folder: str(folder).lower())
