"""Read and write the app's own JSON files."""

import json
import os
import time
from pathlib import Path

# The sync client (or antivirus) can hold a file open for a moment right after
# it changes, and Windows then refuses to replace it. Seen on OneDrive when a
# claim was written twice within a few seconds.
_REPLACE_ATTEMPTS = 20
_REPLACE_RETRY_SECONDS = 0.5


def replace_file(source, target):
    """os.replace, retrying for a few seconds while the target is locked."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_RETRY_SECONDS)


def write_json_atomically(path, data):
    """Write data as JSON so readers never see a half-written file.

    Writes a temporary file next to the target, then swaps it into place.
    """
    path = Path(path)
    temporary_path = path.with_name(f".{path.name}.tmp")
    with open(temporary_path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
    replace_file(temporary_path, path)


def read_json(path):
    with open(path, encoding="utf-8") as file:
        return json.load(file)
