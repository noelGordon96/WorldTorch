"""This install's small config in AppData: the player's identity, the
groups they belong to, and where each game saves on this PC.

A player can belong to several groups (sets of friends), each with its own
shared folder (see shared_root.py). The config lists them as
    "groups": [{"name": "Weekend Crew", "path": "<the group's shared folder>"}, ...]
with each path as the folder is on this PC.

Every world of a game saves to the same folder on a PC, so the save folder
is one setting per game, not per world:
    "game_save_folders": {"valheim": "<the game's save folder on this PC>"}
keyed by the game profile's file name. A game with no setting uses its
profile's usual folder if that exists (game_save_folder).

    "silent_update": true
installs updates at startup without asking (the default, also when it's
missing); false asks the player before each update is downloaded
(silent_update). It's
written into the config, as true, the first time the config is saved
without it, so the player can find it.

It never goes in the shared folder: a synced config would make every player
the same player. Earlier builds kept the identity alone in identity.json;
that file is still read when there's no config.json yet, and its values are
carried into config.json the first time the config is written. Builds with
a single group kept its folder as "shared_root"; that's read as one group
until the groups are first saved.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from .json_files import read_json, write_json_atomically

CONFIG_FORMAT_VERSION = 1
CONFIG_FILE_NAME = "config.json"
LEGACY_IDENTITY_FILE_NAME = "identity.json"
SILENT_UPDATE_KEY = "silent_update"

# Set this to keep a separate config, e.g. to act as a second player when
# testing on one PC.
APP_HOME_ENVIRONMENT_VARIABLE = "WORLDTORCH_HOME"
# The same, from before the app was called WorldTorch; still read.
LEGACY_APP_HOME_ENVIRONMENT_VARIABLE = "OFFLINE_GAME_SERVER_HOME"
APP_HOME_FOLDER_NAME = "WorldTorch"
# This install's folder from before the app was called WorldTorch.
LEGACY_APP_HOME_FOLDER_NAME = "OfflineGameServer"


def app_home_folder():
    """Folder for this install's local data (config, local backups),
    %APPDATA%\\WorldTorch. A folder from before the app was called WorldTorch
    (%APPDATA%\\OfflineGameServer) is renamed to it the first time it's
    needed, so the identity, groups and settings carry over; if it can't be
    renamed, it's used where it is."""
    override = os.environ.get(APP_HOME_ENVIRONMENT_VARIABLE) or os.environ.get(LEGACY_APP_HOME_ENVIRONMENT_VARIABLE)
    if override:
        return Path(override)
    folder = Path(os.environ["APPDATA"]) / APP_HOME_FOLDER_NAME
    legacy = folder.with_name(LEGACY_APP_HOME_FOLDER_NAME)
    if not folder.exists() and legacy.is_dir():
        try:
            legacy.rename(folder)
        except OSError:
            return legacy
    return folder


def config_path():
    return app_home_folder() / CONFIG_FILE_NAME


def read_config():
    """The config's values as a dict (empty if there's no config yet)."""
    path = config_path()
    if path.exists():
        return read_json(path)
    legacy = app_home_folder() / LEGACY_IDENTITY_FILE_NAME
    if legacy.exists():
        data = read_json(legacy)
        return {key: data[key] for key in ("player_id", "player_name") if key in data}
    return {}


def write_config(**values):
    """Change some of the config's values, keeping the rest."""
    data = read_config()
    data.update(values)
    data.setdefault(SILENT_UPDATE_KEY, True)  # written out so the player can find and change it
    data["format_version"] = CONFIG_FORMAT_VERSION
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomically(path, data)


@dataclass(frozen=True)
class SharedGroup:
    """A group of friends this player belongs to: its name, and where its
    shared folder is on this PC."""
    name: str
    path: Path


def same_folder(first, second):
    """Whether two paths name the same folder (ignoring case and a trailing slash)."""
    return str(Path(first)).lower().rstrip("\\/") == str(Path(second)).lower().rstrip("\\/")


def load_groups():
    """The player's groups, in the order they were added. A config from a
    single-group build gives that one group, named from its marker file or
    its folder."""
    data = read_config()
    if "groups" not in data:
        legacy = data.get("shared_root")
        if not legacy:
            return []
        from .shared_root import group_name_from_folder, read_group_name  # imported here: shared_root needs this module
        return [SharedGroup(read_group_name(legacy) or group_name_from_folder(legacy), Path(legacy))]
    groups = []
    for entry in data.get("groups") or []:
        try:
            name, path = str(entry["name"]).strip(), Path(entry["path"])
        except (KeyError, TypeError):
            continue  # a damaged entry; the rest still load
        if name:
            groups.append(SharedGroup(name, path))
    return groups


def save_groups(groups):
    """Replace the config's list of groups. Two groups can't use the same
    folder."""
    for index, group in enumerate(groups):
        if not Path(group.path).is_absolute():
            raise ValueError(f"{group.path} must be a full path.")
        if not group.name.strip():
            raise ValueError("A group needs a name.")
        if any(same_folder(group.path, other.path) for other in groups[:index]):
            raise ValueError(f"Two groups can't use the same folder ({group.path}).")
    write_config(groups=[{"name": group.name.strip(), "path": str(group.path)} for group in groups])


def add_group(name, folder):
    """Add a group, or rename the one already at that folder. Two groups
    can't share a name, since a world's card tells them apart by it.
    Returns the new list of groups."""
    name, folder = name.strip(), Path(folder)
    if not name:
        raise ValueError("A group needs a name.")
    groups = [group for group in load_groups() if not same_folder(group.path, folder)]
    if any(group.name.casefold() == name.casefold() for group in groups):
        raise ValueError(f"You already have a group called \"{name}\".")
    groups.append(SharedGroup(name, folder))
    save_groups(groups)
    return groups


def rename_group(folder, new_name):
    """Rename the group at that folder on this PC, keeping its place in the
    list and its folder. The shared folder isn't touched (not its name, nor
    the name in its marker file). Two groups can't share a name.
    Returns the new list of groups."""
    new_name = new_name.strip()
    if not new_name:
        raise ValueError("A group needs a name.")
    groups = load_groups()
    if not any(same_folder(group.path, folder) for group in groups):
        raise ValueError(f"There's no group at {folder} on this PC.")
    if any(group.name.casefold() == new_name.casefold() and not same_folder(group.path, folder) for group in groups):
        raise ValueError(f"You already have a group called \"{new_name}\".")
    groups = [SharedGroup(new_name, group.path) if same_folder(group.path, folder) else group for group in groups]
    save_groups(groups)
    return groups


def move_group_folder(folder, new_folder):
    """Point the group at that folder at new_folder instead (say, after its
    shared folder was renamed), keeping its name and its place in the list.
    Returns the new list of groups."""
    groups = load_groups()
    if not any(same_folder(group.path, folder) for group in groups):
        raise ValueError(f"There's no group at {folder} on this PC.")
    groups = [SharedGroup(group.name, Path(new_folder)) if same_folder(group.path, folder) else group
              for group in groups]
    save_groups(groups)
    return groups


def remove_group(folder):
    """Forget the group at that folder on this PC: it leaves the config's list.
    Its shared folder and its worlds are left as they are, so adding the
    group again later brings everything back.
    Returns the new list of groups."""
    groups = [group for group in load_groups() if not same_folder(group.path, folder)]
    save_groups(groups)
    return groups


def game_save_folder(profile):
    """Where the game (a GameProfile) saves on this PC: the folder set for it
    in the config, or else the profile's usual folder. None if neither
    exists (say, the game hasn't been run on this PC yet, or the folder set
    for it is gone), so the player has to say where it is."""
    saved = (read_config().get("game_save_folders") or {}).get(profile.profile_name)
    if saved and Path(saved).is_dir():
        return Path(saved)
    default = profile.expanded_default_save_folder()
    return default if default.is_absolute() and default.is_dir() else None


def set_game_save_folder(profile_name, folder):
    """Record where the game (by its profile's file name) saves on this PC,
    for every world of that game."""
    folder = Path(folder)
    if not folder.is_absolute():
        raise ValueError(f"{folder} must be a full path.")
    if not folder.is_dir():
        raise FileNotFoundError(f"{folder} doesn't exist. Start the game once so it creates its save folder.")
    folders = dict(read_config().get("game_save_folders") or {})
    folders[profile_name] = str(folder)
    write_config(game_save_folders=folders)


def silent_update():
    """Whether updates install at startup without asking (true, the
    default) or the player is asked first (false). Only an explicit false
    (JSON false, or the text "false", "no", "off" or "0") turns it off."""
    value = read_config().get(SILENT_UPDATE_KEY, True)
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "no", "off", "0")
    return value is not False and value != 0
