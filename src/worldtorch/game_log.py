"""Watching the game's log during play, to see which world it loads.

If a player leaves the shared world without closing the game (say, to play
a personal world), the game process keeps running, so watching the process
alone would keep the shared world claimed. The log says when another world
loads; the session then puts the shared world back and releases it. If the
profile says how, the log also shows when a world closes (back to the main
menu); the session then notes the time on the claim but keeps the world.

Games usually start a fresh log each run. Valheim moves the last one to
Player-prev.log first. The watcher starts at the end of the old log and
starts over from the top when the log is replaced: it shrinks, or the
previous-log file changes.
"""

import re
from dataclasses import dataclass
from pathlib import Path

_MAX_PARTIAL_LINE_BYTES = 64 * 1024

WORLD_LOADED = "loaded"
WORLD_CLOSED = "closed"


@dataclass(frozen=True)
class WorldEvent:
    kind: str  # WORLD_LOADED or WORLD_CLOSED
    world_name: str = ""  # for WORLD_LOADED; a closing line doesn't name the world


def _file_signature(path):
    try:
        status = Path(path).stat()
    except OSError:
        return None
    return status.st_size, status.st_mtime_ns


class GameLogWatcher:
    def __init__(self, log_file, previous_log_file, world_loaded_pattern, world_closed_pattern=None):
        self.log_file = Path(log_file)
        self.previous_log_file = Path(previous_log_file) if previous_log_file else None
        self._world_loaded = re.compile(world_loaded_pattern)
        self._world_closed = re.compile(world_closed_pattern) if world_closed_pattern else None
        self._position = 0
        self._partial_line = b""
        self._previous_log_signature = None

    @classmethod
    def for_profile(cls, profile):
        """A watcher for the profile's log, or None if the profile has none."""
        if not profile.log_file or not profile.world_loaded_pattern:
            return None
        return cls(profile.expanded_log_file(), profile.expanded_previous_log_file(), profile.world_loaded_pattern,
                   profile.world_closed_pattern)

    def start(self):
        """Skip whatever the log holds now (it's from before this session)."""
        signature = _file_signature(self.log_file)
        self._position = signature[0] if signature else 0
        self._partial_line = b""
        if self.previous_log_file is not None:
            self._previous_log_signature = _file_signature(self.previous_log_file)

    def _log_was_replaced(self, size):
        if size < self._position:
            return True
        if self.previous_log_file is not None:
            signature = _file_signature(self.previous_log_file)
            if signature != self._previous_log_signature:
                self._previous_log_signature = signature
                return True
        return False

    def read_new_lines(self):
        """Whole lines written since the last call (decoded, without line ends)."""
        signature = _file_signature(self.log_file)
        if signature is None:
            return []
        if self._log_was_replaced(signature[0]):
            self._position = 0
            self._partial_line = b""
        try:
            with open(self.log_file, "rb") as file:
                file.seek(self._position)
                data = file.read()
        except OSError:
            return []
        self._position += len(data)
        data = self._partial_line + data
        lines = data.split(b"\n")
        self._partial_line = lines.pop()[-_MAX_PARTIAL_LINE_BYTES:]
        return [line.rstrip(b"\r").decode("utf-8", errors="replace") for line in lines]

    def world_events(self):
        """Worlds loaded and closed since the last call, in order, as WorldEvents."""
        events = []
        for line in self.read_new_lines():
            match = self._world_loaded.search(line)
            if match:
                events.append(WorldEvent(WORLD_LOADED, match.group("world").strip()))
            elif self._world_closed is not None and self._world_closed.search(line):
                events.append(WorldEvent(WORLD_CLOSED))
        return events

    def loaded_worlds(self):
        """Names of worlds loaded since the last call, in order."""
        return [event.world_name for event in self.world_events() if event.kind == WORLD_LOADED]
