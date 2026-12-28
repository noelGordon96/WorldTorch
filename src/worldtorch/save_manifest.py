"""What one version of the world's save is: its number, each file's checksum
and when it was put back.

Each time a player puts the world back, the save's generation goes up by one,
and their claim records the new manifest. The next player can then tell
whether the world files on their PC are the latest ones or are still
downloading. The sync service can deliver a claim before the files it
describes.

The generation is for the app; players are shown when the save was put back
(describe_saved_at) and by whom. Saves put back before those were recorded
have neither.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

_HASH_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class SavedFile:
    name: str  # relative to the save folder, with forward slashes
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class SaveManifest:
    generation: int
    files: tuple[SavedFile, ...]
    saved_at_utc: str = ""  # when it was put back (ISO 8601, UTC); "" if not recorded
    saved_by_player_name: str = ""  # the player who put it back, as named then; "" if not recorded

    def to_json_data(self):
        data = {
            "generation": self.generation,
            "files": [
                {"name": item.name, "size_bytes": item.size_bytes, "sha256": item.sha256}
                for item in self.files
            ],
        }
        if self.saved_at_utc:
            data["saved_at_utc"] = self.saved_at_utc  # optional: older versions of the app ignore it
        if self.saved_by_player_name:
            data["saved_by_player_name"] = self.saved_by_player_name  # optional too
        return data

    @classmethod
    def from_json_data(cls, data):
        return cls(
            generation=int(data["generation"]),
            files=tuple(
                SavedFile(str(item["name"]), int(item["size_bytes"]), str(item["sha256"]))
                for item in data["files"]
            ),
            saved_at_utc=str(data.get("saved_at_utc") or ""),
            saved_by_player_name=str(data.get("saved_by_player_name") or ""),
        )

    def same_files_as(self, other):
        return other is not None and set(self.files) == set(other.files)


def utc_now_text():
    """The current time as saved_at_utc records it."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def describe_saved_at(manifest, now=None):
    """When the save was put back, in this PC's local time: "today at 14:05",
    "yesterday at 21:40", "on 24 Dec at 18:02" (with the year if it isn't
    this year). None if there's no save or its time wasn't recorded (or
    can't be read). now: an aware datetime, for tests."""
    if manifest is None or not manifest.saved_at_utc:
        return None
    try:
        saved = datetime.fromisoformat(manifest.saved_at_utc)
    except ValueError:
        return None
    if saved.tzinfo is None:
        saved = saved.replace(tzinfo=timezone.utc)
    now = (now or datetime.now(timezone.utc)).astimezone()
    saved = saved.astimezone(now.tzinfo)
    clock = saved.strftime("%H:%M")
    days_ago = (now.date() - saved.date()).days
    if days_ago == 0:
        return f"today at {clock}"
    if days_ago == 1:
        return f"yesterday at {clock}"
    day = f"{saved.day} {saved.strftime('%b')}"
    if saved.year != now.year:
        day += f" {saved.year}"
    return f"on {day} at {clock}"


def hash_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def describe_files(folder, file_names):
    """SavedFile entries for the named files in folder. Raises FileNotFoundError
    if one is missing."""
    folder = Path(folder)
    described = []
    for name in file_names:
        path = folder / name
        described.append(SavedFile(name, path.stat().st_size, hash_file(path)))
    return tuple(described)


def files_match(folder, manifest):
    """True if every file in manifest is in folder with the same contents."""
    folder = Path(folder)
    for item in manifest.files:
        path = folder / item.name
        try:
            if path.stat().st_size != item.size_bytes or hash_file(path) != item.sha256:
                return False
        except OSError:
            return False
    return True
