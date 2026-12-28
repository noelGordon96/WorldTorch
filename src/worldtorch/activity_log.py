"""Log files that are kept after the app closes, so a player who hits a
problem can send them in for debugging.

    %APPDATA%\\WorldTorch\\worldtorch.log
        The app log: every line of the window's activity log and of a
        session (from the window or the command line), and every world
        event (see below). Lines about a world are tagged with its name, as in
            2026-12-28 19:20:05+01:00  [Shared World]  Put the world back (today at 19:20).
    <world folder>\\world.log
        The world log: what happened to the world, player by player, as in
            2026-12-28 19:20:05+01:00  Noel  Put the world back (today at 19:20).
        Only the player holding the world writes it (the lock means one
        holder at a time, so two PCs never edit it at once). A takeover is
        written by the player taking over, since they hold it from then.
        Setting and clearing maintenance is written by whoever does it: it
        can only be set while nobody holds the world (lock.set_maintenance),
        so they count as the holder.
    <group folder>\\player_logs\\<player ID>.log
        Each player's log for the group: a copy of their app log's lines for
        the group's worlds, so the others can see what they did when they're
        not around. Only that player writes their own file.

Events of a player who isn't holding the world (a failed take, or
maintenance refused because someone has the world, say) go only
in their app log and player log. Writing a log never stops what's being
logged: a log that can't be written is skipped (a world log that can't be
written is noted in the app log, which also has the event). A log over
MAXIMUM_LOG_BYTES is moved aside to <name>.old.log (replacing the one
before), and a new one started.
"""

import threading
from datetime import datetime
from pathlib import Path

from .app_config import app_home_folder
from .shared_root import is_shared_root

APP_LOG_FILE_NAME = "worldtorch.log"
WORLD_LOG_FILE_NAME = "world.log"
PLAYER_LOGS_FOLDER_NAME = "player_logs"
LOG_FILE_SUFFIX = ".log"
OLD_LOG_FILE_SUFFIX = ".old.log"
MAXIMUM_LOG_BYTES = 1_000_000  # about 10,000 lines; the one before is kept as .old.log
LINE_SEPARATOR = "  "

_writing = threading.Lock()  # the window and a session's thread both write


def app_log_path():
    return app_home_folder() / APP_LOG_FILE_NAME


def world_log_path(world):
    return Path(world.folder) / WORLD_LOG_FILE_NAME


def group_folder_of(world):
    """The group's shared folder holding the world (<group>/<Game>/<World>), or None if it isn't in one."""
    root = Path(world.folder).parent.parent
    return root if is_shared_root(root) else None


def player_log_path(group_folder, player_id):
    return Path(group_folder) / PLAYER_LOGS_FOLDER_NAME / f"{player_id}{LOG_FILE_SUFFIX}"


def time_stamp(now=None):
    """This PC's local time with its UTC offset, so lines from PCs in different time zones still line up."""
    return (now or datetime.now()).astimezone().isoformat(sep=" ", timespec="seconds")


def _single_line(text):
    return " ".join(str(text).split())


def append_line(path, line):
    """Add one line to a log file, starting a new file if it's grown too big. Raises OSError."""
    path = Path(path)
    with _writing:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            too_big = path.stat().st_size > MAXIMUM_LOG_BYTES
        except FileNotFoundError:
            too_big = False
        if too_big:
            path.replace(path.with_name(path.name[:-len(LOG_FILE_SUFFIX)] + OLD_LOG_FILE_SUFFIX))
        with open(path, "a", encoding="utf-8", newline="\r\n") as file:
            file.write(line + "\n")


def _append_quietly(path, line):
    try:
        append_line(path, line)
        return True
    except OSError:
        return False


def log_line(text, world=None, identity=None):
    """A line for the app log, tagged with the world's name if it's about a
    world. A world's line is also copied into this player's log in the
    world's group folder (identity: the player, needed for that)."""
    text = _single_line(text)
    stamp = time_stamp()
    tag = f"[{world.world_name}]{LINE_SEPARATOR}" if world is not None else ""
    _append_quietly(app_log_path(), f"{stamp}{LINE_SEPARATOR}{tag}{text}")
    if world is None or identity is None:
        return
    group_folder = group_folder_of(world)
    if group_folder is not None:
        _append_quietly(player_log_path(group_folder, identity.player_id),
                        f"{stamp}{LINE_SEPARATOR}{identity.player_name}{LINE_SEPARATOR}{tag}{text}")


def log_world_event(world, identity, text):
    """Something that happened to the world. Only call this as the player
    holding it: it goes into the world log, and (as log_line) the app log
    and this player's log."""
    text = _single_line(text)
    if not _append_quietly(world_log_path(world),
                           f"{time_stamp()}{LINE_SEPARATOR}{identity.player_name}{LINE_SEPARATOR}{text}"):
        log_line(f"Couldn't write this to the world log: {text}", world, identity)
        return
    log_line(text, world, identity)


class WorldReport:
    """A report(text) callable for a session on one world: each line goes
    into the app log (tagged with the world) and this player's log, then on
    to report (the window, or print)."""

    def __init__(self, world, identity, report):
        self.world = world
        self.identity = identity
        self._report = report

    def __call__(self, text):
        log_line(text, self.world, self.identity)
        self._report(text)
