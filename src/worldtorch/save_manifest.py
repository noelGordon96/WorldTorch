"""What one version of the world's save is: its number and each file's checksum.

Each time a player puts the world back, the save's generation goes up by one,
and their claim records the new manifest. The next player can then tell
whether the world files on their PC are the latest ones or are still
downloading. The sync service can deliver a claim before the files it
describes.
"""

import hashlib
from dataclasses import dataclass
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

    def to_json_data(self):
        return {
            "generation": self.generation,
            "files": [
                {"name": item.name, "size_bytes": item.size_bytes, "sha256": item.sha256}
                for item in self.files
            ],
        }

    @classmethod
    def from_json_data(cls, data):
        return cls(
            generation=int(data["generation"]),
            files=tuple(
                SavedFile(str(item["name"]), int(item["size_bytes"]), str(item["sha256"]))
                for item in data["files"]
            ),
        )

    def same_files_as(self, other):
        return other is not None and set(self.files) == set(other.files)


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
