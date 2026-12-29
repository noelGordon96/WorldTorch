"""This install's small config in AppData: the player's identity, the
groups they belong to, and where each game saves on this PC.

A player can belong to several groups (sets of friends), each with its own
shared folder (see shared_root.py). The config lists them as
    "groups": [{"name": "Weekend Crew", "path": "<the group's shared folder>",
                "nickname": "", "player_name": ""}, ...]
with each path as the folder is on this PC. The name is the group's name for
everyone (the one in its shared folder's marker file, as this PC last set or
saw it). The nickname, if any, is what the group is called on this PC only,
shown instead of its name (SharedGroup.display_name). The player name, if
any, is the name the player goes by in that group's worlds, instead of the
config's own player_name, the default (identity.identity_for_group). A
group saved by a build before nicknames, whose name differs from the one in
its folder's marker file, was renamed on this PC only: that name becomes its
nickname, and the marker's name its name (load_groups).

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

    "game_start_timeout_minutes": 2
how long the window waits for the game to start before offering to put the
world back (game_start_timeout_minutes; 2 when it's missing or not a
whole number from 1 to 30). Both are set in the window's App settings.

It never goes in the shared folder: a synced config would make every player
the same player. Earlier builds kept the identity alone in identity.json;
that file is still read when there's no config.json yet, and its values are
carried into config.json the first time the config is written. Builds with
a single group kept its folder as "shared_root"; that's read as one group
until the groups are first saved.
"""

import os
from dataclasses import dataclass, replace
from pathlib import Path

from .json_files import read_json, write_json_atomically

CONFIG_FORMAT_VERSION = 1
CONFIG_FILE_NAME = "config.json"
LEGACY_IDENTITY_FILE_NAME = "identity.json"
SILENT_UPDATE_KEY = "silent_update"
GAME_START_TIMEOUT_MINUTES_KEY = "game_start_timeout_minutes"
# How long the window waits for the game to start before offering to put the world back (Steam hanging,
# a failed launch). Launch times differ between PCs; this is a safe pick, changed in App settings.
DEFAULT_GAME_START_TIMEOUT_MINUTES = 2
MINIMUM_GAME_START_TIMEOUT_MINUTES = 1
MAXIMUM_GAME_START_TIMEOUT_MINUTES = 30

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
    """A group of friends this player belongs to: its name (for everyone),
    where its shared folder is on this PC, its nickname on this PC (if any)
    and the player's name in it (if any; otherwise their default name)."""
    name: str
    path: Path
    nickname: str = ""
    player_name: str = ""

    @property
    def display_name(self):
        """What the group is called on this PC: its nickname, or else its name."""
        return self.nickname or self.name


def same_folder(first, second):
    """Whether two paths name the same folder (ignoring case and a trailing slash)."""
    return str(Path(first)).lower().rstrip("\\/") == str(Path(second)).lower().rstrip("\\/")


def load_groups():
    """The player's groups, in the order they were added. A config from a
    single-group build gives that one group, named from its marker file or
    its folder. A group saved before nicknames, renamed on this PC only (its
    name isn't the one in its folder's marker file), gets that name as its
    nickname and the marker's name as its name."""
    data = read_config()
    from .shared_root import group_name_from_folder, read_group_name  # imported here: shared_root needs this module
    if "groups" not in data:
        legacy = data.get("shared_root")
        if not legacy:
            return []
        return [SharedGroup(read_group_name(legacy) or group_name_from_folder(legacy), Path(legacy))]
    groups = []
    for entry in data.get("groups") or []:
        try:
            name, path = str(entry["name"]).strip(), Path(entry["path"])
            nickname = str(entry.get("nickname") or "").strip()
            player_name = str(entry.get("player_name") or "").strip()
        except (AttributeError, KeyError, TypeError):
            continue  # a damaged entry; the rest still load
        if not name:
            continue
        if "nickname" not in entry:  # saved before nicknames: a name only this PC used becomes the nickname
            named = read_group_name(path)
            if named and named != name:
                name, nickname = named, name
        groups.append(SharedGroup(name, path, nickname, player_name))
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
    write_config(groups=[{"name": group.name.strip(), "path": str(group.path), "nickname": group.nickname.strip(),
                          "player_name": group.player_name.strip()} for group in groups])


def _check_display_name_free(display_name, groups, folder=None):
    """Raise ValueError if another group (not the one at folder) is already
    called display_name on this PC: a world's card tells groups apart by it."""
    if any(group.display_name.casefold() == display_name.casefold()
           and (folder is None or not same_folder(group.path, folder)) for group in groups):
        raise ValueError(f"You already have a group called \"{display_name}\".")


def add_group(name, folder, nickname=""):
    """Add a group, or rename the one already at that folder (keeping its
    player name, and its nickname unless one is given). Two groups can't be
    called the same on this PC (display_name). Returns the new list of groups."""
    name, folder, nickname = name.strip(), Path(folder), nickname.strip()
    if not name:
        raise ValueError("A group needs a name.")
    existing = next((group for group in load_groups() if same_folder(group.path, folder)), None)
    groups = [group for group in load_groups() if not same_folder(group.path, folder)]
    group = SharedGroup(name, folder, nickname or (existing.nickname if existing else ""),
                        existing.player_name if existing else "")
    _check_display_name_free(group.display_name, groups)
    groups.append(group)
    save_groups(groups)
    return groups


def _change_group(folder, **changes):
    """Change some of the group at that folder's fields (SharedGroup's),
    keeping its place in the list. Returns the new list of groups."""
    groups = load_groups()
    if not any(same_folder(group.path, folder) for group in groups):
        raise ValueError(f"There's no group at {folder} on this PC.")
    groups = [replace(group, **changes) if same_folder(group.path, folder) else group for group in groups]
    save_groups(groups)
    return groups


def rename_group(folder, new_name):
    """Record the group at that folder's new name (for everyone: the shared
    folder's marker is renamed separately, shared_root.rename_shared_root),
    keeping its place in the list, its folder and its nickname. Two groups
    can't be called the same on this PC. Returns the new list of groups."""
    new_name = new_name.strip()
    if not new_name:
        raise ValueError("A group needs a name.")
    groups = load_groups()
    group = next((group for group in groups if same_folder(group.path, folder)), None)
    if group is not None:
        _check_display_name_free(replace(group, name=new_name).display_name, groups, folder)
    return _change_group(folder, name=new_name)


def set_group_nickname(folder, nickname):
    """Call the group at that folder nickname on this PC only (empty: no
    nickname, so it's called by its name). Two groups can't be called the
    same on this PC. Returns the new list of groups."""
    nickname = nickname.strip()
    groups = load_groups()
    group = next((group for group in groups if same_folder(group.path, folder)), None)
    if group is not None:
        _check_display_name_free(replace(group, nickname=nickname).display_name, groups, folder)
    return _change_group(folder, nickname=nickname)


def set_group_player_name(folder, player_name):
    """The player's name in the group at that folder (empty: their default
    name). Returns the new list of groups."""
    return _change_group(folder, player_name=player_name.strip())


def move_group_folder(folder, new_folder):
    """Point the group at that folder at new_folder instead (say, after its
    shared folder was renamed), keeping its name, nickname, player name and
    its place in the list. Returns the new list of groups."""
    return _change_group(folder, path=Path(new_folder))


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


def set_silent_update(silent):
    """Install updates at startup without asking (True), or ask first (False)."""
    write_config(**{SILENT_UPDATE_KEY: bool(silent)})


def game_start_timeout_minutes():
    """How long the window waits for the game to start, in minutes: the
    config's setting if it's a whole number from 1 to 30, else the default."""
    value = read_config().get(GAME_START_TIMEOUT_MINUTES_KEY, DEFAULT_GAME_START_TIMEOUT_MINUTES)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        return DEFAULT_GAME_START_TIMEOUT_MINUTES
    if not MINIMUM_GAME_START_TIMEOUT_MINUTES <= value <= MAXIMUM_GAME_START_TIMEOUT_MINUTES:
        return DEFAULT_GAME_START_TIMEOUT_MINUTES
    return int(value)


def set_game_start_timeout_minutes(minutes):
    """Set how long the window waits for the game to start (whole minutes, 1 to 30)."""
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not (
            MINIMUM_GAME_START_TIMEOUT_MINUTES <= minutes <= MAXIMUM_GAME_START_TIMEOUT_MINUTES):
        raise ValueError(f"The game launch timeout must be {MINIMUM_GAME_START_TIMEOUT_MINUTES} to "
                         f"{MAXIMUM_GAME_START_TIMEOUT_MINUTES} minutes.")
    write_config(**{GAME_START_TIMEOUT_MINUTES_KEY: minutes})
