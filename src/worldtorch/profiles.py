"""Game profiles: plain TOML data files in the repo's profiles folder.

A profile says where a game keeps its saves, which files make up one world,
and how to launch and watch the game. Profiles are contributed by pull
request, so loading validates them strictly: a bad profile must not be able
to point the app at the wrong files.

Profile format (format_version 1):

    format_version = 1
    name = "Valheim"

    [save]
    default_folder = "%USERPROFILE%\\AppData\\..."   # usual save folder; the player confirms it
    settle_seconds = 10                               # how long files must stay unchanged before copying

    # A world is either a fixed list of files...
    files = ["{world}.fwl", "{world}.db"]             # one world's files, relative to that folder
    # ...or a whole folder, whose file names may change from save to save:
    world_folder = "{world}"                          # relative to default_folder
    ignore = ["cacheMinimap*"]                        # optional: files in it that aren't copied
    finished_save = ["_main.*.ok"]                    # optional: each must match exactly one
                                                      # file before a save counts as finished
    steam_cloud_folder = "worlds/{world}"             # optional: where the game keeps the world
                                                      # if it's a Steam cloud world, relative to
                                                      # Steam\\userdata\\<account>\\<app ID>\\remote

    [launch]
    process_name = "valheim.exe"   # the game's process, watched to know when it exits
    steam_app_id = 892970          # optional: launch through Steam
    play_reminders = ["Load {world}..."]   # optional: shown to the host as the game starts;
                                   # {world} is the world's name in the game
    join_reminders = ["Join {host}..."]    # optional: shown to a player joining the host;
                                   # {host} is the host's player name, {world} as above

    [log]                         # optional: the game's log, watched during play
    file = "%USERPROFILE%\\AppData\\...\\Player.log"
    previous_file = "%USERPROFILE%\\AppData\\...\\Player-prev.log"   # optional: where the
                                   # game moves the last log when it starts
    world_loaded = 'LoadWorld: (?P<world>.+)'   # a line meaning a world was loaded; the
                                   # named group "world" is its name
    world_closed = 'ZNet Shutdown'  # optional: a line meaning the loaded world was closed
                                   # (e.g. back to the main menu); it needn't name the world

ignore and finished_save entries are file-name patterns (* and ?), matched
against names inside the world folder, ignoring case.
"""

import fnmatch
import os
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

PROFILE_FORMAT_VERSION = 1
WORLD_PLACEHOLDER = "{world}"
HOST_PLACEHOLDER = "{host}"
WORLD_GROUP_NAME = "world"
DEFAULT_SETTLE_SECONDS = 10
# The app's own temporary files, made while copying; never part of a world.
TEMPORARY_FILE_SUFFIX = ".ogs-tmp"

# Characters Windows doesn't allow in file names, plus anything that would
# let a world name reach outside the save folder.
_INVALID_WORLD_NAME_CHARACTERS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

_ALLOWED_KEYS = {
    "": {"format_version", "name", "save", "launch", "log"},
    "save": {"default_folder", "files", "world_folder", "ignore", "finished_save", "steam_cloud_folder",
             "settle_seconds"},
    "launch": {"process_name", "steam_app_id", "play_reminders", "join_reminders"},
    "log": {"file", "previous_file", "world_loaded", "world_closed"},
}


class ProfileError(ValueError):
    """A profile file that doesn't follow the format."""


def profiles_folder():
    # In a packaged exe, bundled data files live under sys._MEIPASS.
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        return Path(bundle_root) / "profiles"
    # Running from source: profiles/ sits at the repo root, beside src/.
    return Path(__file__).resolve().parents[2] / "profiles"


def available_profiles():
    return sorted(path.stem for path in profiles_folder().glob("*.toml"))


def profile_exists(profile_name):
    return profile_name in available_profiles()


@dataclass(frozen=True)
class GameProfile:
    profile_name: str  # the file's name without .toml
    display_name: str
    default_save_folder: str  # as written, with %VARIABLES% unexpanded
    save_file_patterns: tuple[str, ...]
    settle_seconds: float
    process_name: str
    steam_app_id: int | None = None
    # A world kept as a whole folder (save_file_patterns is then empty).
    world_folder_pattern: str | None = None
    ignored_file_patterns: tuple[str, ...] = ()
    finished_save_patterns: tuple[str, ...] = ()
    steam_cloud_folder_pattern: str | None = None
    # The game's log, watched during play (all None if the profile has no [log]).
    log_file: str | None = None  # as written, with %VARIABLES% unexpanded
    previous_log_file: str | None = None
    world_loaded_pattern: str | None = None
    world_closed_pattern: str | None = None
    # Steps shown to the player as the game starts (empty if the profile has none).
    play_reminder_lines: tuple[str, ...] = ()
    join_reminder_lines: tuple[str, ...] = ()

    def play_reminders(self, game_world_name):
        """The host's reminders, with the world's name filled in."""
        return [line.replace(WORLD_PLACEHOLDER, game_world_name) for line in self.play_reminder_lines]

    def join_reminders(self, game_world_name, host_name):
        """A joining player's reminders, with the world and host filled in."""
        return [line.replace(WORLD_PLACEHOLDER, game_world_name).replace(HOST_PLACEHOLDER, host_name)
                for line in self.join_reminder_lines]

    @property
    def world_is_folder(self):
        return self.world_folder_pattern is not None

    def expanded_default_save_folder(self):
        return Path(os.path.expandvars(self.default_save_folder))

    def expanded_log_file(self):
        return Path(os.path.expandvars(self.log_file)) if self.log_file else None

    def expanded_previous_log_file(self):
        return Path(os.path.expandvars(self.previous_log_file)) if self.previous_log_file else None

    def save_file_names(self, game_world_name):
        """The world's file names, relative to the save folder, for a profile
        whose world is a fixed list of files. For a folder world, whose file
        names change between saves, use world_file_names instead."""
        check_game_world_name(game_world_name)
        if self.world_is_folder:
            raise ProfileError(f"{self.display_name} keeps each world as a folder, not a fixed list of files.")
        return [pattern.replace(WORLD_PLACEHOLDER, game_world_name) for pattern in self.save_file_patterns]

    def world_folder_name(self, game_world_name):
        """The world's folder, relative to the save folder (with forward
        slashes), or None if the world is a fixed list of files."""
        check_game_world_name(game_world_name)
        if not self.world_is_folder:
            return None
        return self.world_folder_pattern.replace(WORLD_PLACEHOLDER, game_world_name).replace("\\", "/")

    def steam_cloud_folder_name(self, game_world_name):
        """Where the world would be if it were a Steam cloud world, relative
        to Steam's remote folder for the game, or None if the profile doesn't say."""
        check_game_world_name(game_world_name)
        if self.steam_cloud_folder_pattern is None:
            return None
        return self.steam_cloud_folder_pattern.replace(WORLD_PLACEHOLDER, game_world_name).replace("\\", "/")

    def is_ignored_file(self, file_name):
        """True for files inside a world folder that aren't part of the world:
        the profile's ignore list and the app's own temporary files."""
        lowered = file_name.lower()
        if lowered.endswith(TEMPORARY_FILE_SUFFIX):
            return True
        return any(fnmatch.fnmatchcase(lowered, pattern.lower()) for pattern in self.ignored_file_patterns)

    def world_file_names(self, folder, game_world_name):
        """The world's file names, relative to folder, with forward slashes.

        For a fixed list of files: every name on the list, whether or not it
        exists yet. For a folder world: the files in the world's folder now
        (without ignored ones), sorted; empty if the folder isn't there.
        """
        if not self.world_is_folder:
            return [name.replace("\\", "/") for name in self.save_file_names(game_world_name)]
        relative_root = self.world_folder_name(game_world_name)
        root = Path(folder) / relative_root
        if not root.is_dir():
            return []
        names = []
        for path in root.rglob("*"):
            if path.is_file() and not self.is_ignored_file(path.name):
                names.append(f"{relative_root}/{path.relative_to(root).as_posix()}")
        return sorted(names)

    def is_world_file_name(self, name, game_world_name):
        """True if a file name (from another player's claim or snapshot) is
        one of this world's files. Nothing else may be copied, so a manifest
        can't point outside the world."""
        if not isinstance(name, str) or not name or "\\" in name or ":" in name:
            return False
        path = PurePosixPath(name)
        if path.is_absolute() or any(part in ("", ".", "..") for part in name.split("/")):
            return False
        if not self.world_is_folder:
            return name in self.world_file_names(None, game_world_name)
        relative_root = self.world_folder_name(game_world_name)
        return name.startswith(relative_root + "/") and not self.is_ignored_file(path.name)

    def unfinished_save_reason(self, folder, game_world_name):
        """Why the world's files in folder don't look like a finished save, or
        None if they do (or the profile has no finished_save check)."""
        if not self.world_is_folder or not self.finished_save_patterns:
            return None
        root = Path(folder) / self.world_folder_name(game_world_name)
        names = [path.name.lower() for path in root.iterdir() if path.is_file()] if root.is_dir() else []
        for pattern in self.finished_save_patterns:
            matches = [name for name in names if fnmatch.fnmatchcase(name, pattern.lower())]
            if len(matches) != 1:
                return (f"expected one file matching {pattern} in {root}, found {len(matches)}; "
                        "the game may still be saving")
        return None

    def find_local_worlds(self, folder):
        """Names of the worlds in a save folder (folder worlds only): each
        subfolder holding a finished save. Sorted; empty if none."""
        if not self.world_is_folder or self.world_folder_pattern != WORLD_PLACEHOLDER:
            return []
        folder = Path(folder)
        if not folder.is_dir():
            return []
        found = []
        for entry in folder.iterdir():
            try:
                check_game_world_name(entry.name)
            except ValueError:
                continue
            if entry.is_dir() and self.world_file_names(folder, entry.name) \
                    and self.unfinished_save_reason(folder, entry.name) is None:
                found.append(entry.name)
        return sorted(found, key=str.lower)


def check_game_world_name(game_world_name):
    if (
        not game_world_name
        or game_world_name != game_world_name.strip(" .")
        or _INVALID_WORLD_NAME_CHARACTERS.search(game_world_name)
    ):
        raise ValueError(f"{game_world_name!r} can't be used as a world's file name.")


def load_profile(profile_name):
    path = profiles_folder() / f"{profile_name}.toml"
    if not path.is_file():
        raise ProfileError(f"No game profile called {profile_name!r}.")
    try:
        with open(path, "rb") as file:
            data = tomllib.load(file)
    except tomllib.TOMLDecodeError as error:
        raise ProfileError(f"{path.name}: {error}") from error
    try:
        return _profile_from_data(profile_name, data)
    except ProfileError as error:
        raise ProfileError(f"{path.name}: {error}") from error


def _require(condition, message):
    if not condition:
        raise ProfileError(message)


def _check_keys(data):
    for section, allowed in _ALLOWED_KEYS.items():
        table = data if section == "" else data.get(section, {})
        _require(isinstance(table, dict), f"[{section}] must be a table")
        unknown = set(table) - allowed
        _require(not unknown, f"unknown setting(s) in [{section or 'top level'}]: {', '.join(sorted(unknown))}")


def _check_save_file_pattern(pattern):
    _require(isinstance(pattern, str) and pattern, "save.files entries must be non-empty strings")
    _require(WORLD_PLACEHOLDER in pattern, f"save.files entry {pattern!r} must contain {WORLD_PLACEHOLDER}")
    _require(not re.search(r"[*?]", pattern), f"save.files entry {pattern!r} can't use wildcards")
    leftover = pattern.replace(WORLD_PLACEHOLDER, "")
    _require("{" not in leftover and "}" not in leftover, f"save.files entry {pattern!r} has an unknown placeholder")
    windows_path = PureWindowsPath(pattern)
    _require(
        not windows_path.is_absolute() and not windows_path.drive and not windows_path.root,
        f"save.files entry {pattern!r} must be relative to the save folder",
    )
    _require(".." not in windows_path.parts, f"save.files entry {pattern!r} can't leave the save folder")


def _check_world_folder_pattern(key, pattern):
    _require(isinstance(pattern, str) and pattern, f"save.{key} must be a non-empty string")
    _require(WORLD_PLACEHOLDER in pattern, f"save.{key} {pattern!r} must contain {WORLD_PLACEHOLDER}")
    _require(not re.search(r"[*?]", pattern), f"save.{key} {pattern!r} can't use wildcards")
    leftover = pattern.replace(WORLD_PLACEHOLDER, "")
    _require("{" not in leftover and "}" not in leftover, f"save.{key} {pattern!r} has an unknown placeholder")
    windows_path = PureWindowsPath(pattern)
    _require(
        not windows_path.is_absolute() and not windows_path.drive and not windows_path.root,
        f"save.{key} {pattern!r} must be a relative path",
    )
    _require(not any(part in (".", "..") for part in windows_path.parts), f"save.{key} {pattern!r} can't leave its folder")


def _check_file_name_patterns(key, patterns):
    _require(isinstance(patterns, list), f"save.{key} must be a list")
    for pattern in patterns:
        _require(isinstance(pattern, str) and pattern.strip(), f"save.{key} entries must be non-empty strings")
        _require(not re.search(r"[\\/:]", pattern),
                 f"save.{key} entry {pattern!r} must be a file-name pattern, not a path")
    _require(len({pattern.lower() for pattern in patterns}) == len(patterns), f"save.{key} lists a pattern twice")


def _check_full_path(key, value):
    _require(isinstance(value, str) and value, f"{key} must be a non-empty string")
    expanded = PureWindowsPath(os.path.expandvars(value))
    _require(expanded.is_absolute() and len(expanded.parts) >= 3,
             f"{key} must be a full path below a drive's top level")


def _check_reminders(key, lines, placeholders):
    if lines is None:
        return ()
    _require(isinstance(lines, list), f"launch.{key} must be a list")
    for line in lines:
        _require(isinstance(line, str) and line.strip(), f"launch.{key} entries must be non-empty strings")
        leftover = line
        for placeholder in placeholders:
            leftover = leftover.replace(placeholder, "")
        _require("{" not in leftover and "}" not in leftover,
                 f"launch.{key} entry {line!r} has an unknown placeholder")
    return tuple(line.strip() for line in lines)


def _check_log(log):
    if not log:
        return None, None, None, None
    _check_full_path("log.file", log.get("file"))
    previous_file = log.get("previous_file")
    if previous_file is not None:
        _check_full_path("log.previous_file", previous_file)
    world_loaded = log.get("world_loaded")
    _require(isinstance(world_loaded, str) and world_loaded, "log.world_loaded is required with [log]")
    try:
        compiled = re.compile(world_loaded)
    except re.error as error:
        raise ProfileError(f"log.world_loaded isn't a valid pattern: {error}") from error
    _require(WORLD_GROUP_NAME in compiled.groupindex,
             f"log.world_loaded must name the world with (?P<{WORLD_GROUP_NAME}>...)")
    world_closed = log.get("world_closed")
    if world_closed is not None:
        _require(isinstance(world_closed, str) and world_closed, "log.world_closed must be a non-empty pattern")
        try:
            re.compile(world_closed)
        except re.error as error:
            raise ProfileError(f"log.world_closed isn't a valid pattern: {error}") from error
    return log["file"], previous_file, world_loaded, world_closed


def _profile_from_data(profile_name, data):
    _check_keys(data)
    _require(data.get("format_version") == PROFILE_FORMAT_VERSION,
             f"format_version must be {PROFILE_FORMAT_VERSION}")
    display_name = data.get("name")
    _require(isinstance(display_name, str) and display_name.strip(), "name must be a non-empty string")

    save = data.get("save", {})
    default_folder = save.get("default_folder")
    _require(isinstance(default_folder, str) and default_folder, "save.default_folder is required")
    _check_full_path("save.default_folder", default_folder)

    world_folder = save.get("world_folder")
    _require((world_folder is None) != (save.get("files") is None),
             "give either save.files or save.world_folder, not both")
    folder_only = [key for key in ("ignore", "finished_save") if key in save]
    _require(world_folder is not None or not folder_only,
             f"save.{', save.'.join(folder_only)} only go with save.world_folder")
    patterns = []
    if world_folder is None:
        patterns = save.get("files")
        _require(isinstance(patterns, list) and patterns, "save.files must be a non-empty list")
        for pattern in patterns:
            _check_save_file_pattern(pattern)
        _require(len(set(patterns)) == len(patterns), "save.files lists a file twice")
    else:
        _check_world_folder_pattern("world_folder", world_folder)
    ignore = save.get("ignore", [])
    _check_file_name_patterns("ignore", ignore)
    finished_save = save.get("finished_save", [])
    _check_file_name_patterns("finished_save", finished_save)
    steam_cloud_folder = save.get("steam_cloud_folder")
    if steam_cloud_folder is not None:
        _check_world_folder_pattern("steam_cloud_folder", steam_cloud_folder)

    settle_seconds = save.get("settle_seconds", DEFAULT_SETTLE_SECONDS)
    _require(isinstance(settle_seconds, (int, float)) and not isinstance(settle_seconds, bool)
             and 1 <= settle_seconds <= 120, "save.settle_seconds must be between 1 and 120")

    launch = data.get("launch", {})
    process_name = launch.get("process_name")
    _require(isinstance(process_name, str) and process_name.lower().endswith(".exe")
             and not re.search(r"[\\/]", process_name),
             "launch.process_name must be an exe's file name, such as game.exe")
    steam_app_id = launch.get("steam_app_id")
    _require(steam_app_id is None or (isinstance(steam_app_id, int) and not isinstance(steam_app_id, bool)
                                      and steam_app_id > 0),
             "launch.steam_app_id must be a positive whole number")
    _require(steam_cloud_folder is None or steam_app_id is not None,
             "save.steam_cloud_folder needs launch.steam_app_id")
    play_reminders = _check_reminders("play_reminders", launch.get("play_reminders"), (WORLD_PLACEHOLDER,))
    join_reminders = _check_reminders("join_reminders", launch.get("join_reminders"),
                                      (WORLD_PLACEHOLDER, HOST_PLACEHOLDER))

    log_file, previous_log_file, world_loaded, world_closed = _check_log(data.get("log", {}))

    return GameProfile(
        profile_name=profile_name,
        display_name=display_name.strip(),
        default_save_folder=default_folder,
        save_file_patterns=tuple(patterns),
        settle_seconds=float(settle_seconds),
        process_name=process_name,
        steam_app_id=steam_app_id,
        world_folder_pattern=world_folder,
        ignored_file_patterns=tuple(ignore),
        finished_save_patterns=tuple(finished_save),
        steam_cloud_folder_pattern=steam_cloud_folder,
        log_file=log_file,
        previous_log_file=previous_log_file,
        world_loaded_pattern=world_loaded,
        world_closed_pattern=world_closed,
        play_reminder_lines=play_reminders,
        join_reminder_lines=join_reminders,
    )
