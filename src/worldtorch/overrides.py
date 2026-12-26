"""Forced overrides of a claim whose put-back failed.

A claim whose put-back failed is never judged stale, so the normal
take-over can't touch it: the newest world is still on that player's PC.
If that player can't fix it (their PC died, they're away for weeks), any
player can override it with a hidden command. There's no admin role and no
waiting period. Instead:

- the player must type the world's name to confirm;
- the stuck player's last copies in the shared folder are kept, never
  pruned: their latest snapshot (if any) and the save version their claim
  recorded, in kept_backups/<time>-<player ID>/;
- the override is logged in overrides/<overriding player ID>.json, which
  'status' shows. Each player writes only their own log file, like claims.

The overriding player then plays as usual. The stuck player's newest files
stay on their PC, and are backed up locally the next time they copy the
world in.
"""

import shutil
from datetime import datetime, timezone

from .json_files import read_json, write_json_atomically

OVERRIDE_LOG_FORMAT_VERSION = 1
KEPT_INFO_FILE_NAME = "kept.json"
KEPT_SNAPSHOT_FOLDER_NAME = "snapshot"
KEPT_SAVE_FOLDER_NAME = "save"


def _local_clock_text():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def override_log_path(world, player_id):
    return world.overrides_folder / f"{player_id}.json"


def keep_stuck_players_backup(world, stuck_claim, overriding_identity):
    """Copy the stuck player's latest snapshot and the shared save their
    claim recorded into a kept_backups folder that's never pruned.
    Returns the folder."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = world.kept_backups_folder / f"{stamp}-{stuck_claim.player_id}"
    suffix = 2
    while folder.exists():
        folder = world.kept_backups_folder / f"{stamp}-{stuck_claim.player_id}-{suffix}"
        suffix += 1
    folder.mkdir(parents=True)
    snapshot = world.snapshot_folder(stuck_claim.player_id)
    kept_snapshot = snapshot.is_dir() and any(path.is_file() for path in snapshot.rglob("*"))
    if kept_snapshot:
        shutil.copytree(snapshot, folder / KEPT_SNAPSHOT_FOLDER_NAME)
    kept_save = world.save_folder.is_dir() and any(path.is_file() for path in world.save_folder.rglob("*"))
    if kept_save:
        shutil.copytree(world.save_folder, folder / KEPT_SAVE_FOLDER_NAME)
    write_json_atomically(folder / KEPT_INFO_FILE_NAME, {
        "stuck_player_id": stuck_claim.player_id,
        "stuck_player_name": stuck_claim.player_name,
        "put_back_failure": stuck_claim.put_back_failure,
        "save": stuck_claim.save_manifest.to_json_data() if stuck_claim.save_manifest else None,
        "snapshot_kept": kept_snapshot,
        "save_kept": kept_save,
        "kept_by_player_id": overriding_identity.player_id,
        "kept_by_player_name": overriding_identity.player_name,
        "kept_at_local_clock": _local_clock_text(),
    })
    return folder


def record_override(world, identity, stuck_claim, kept_folder):
    """Add an entry to this player's override log in the shared folder."""
    path = override_log_path(world, identity.player_id)
    entries = []
    if path.is_file():
        try:
            entries = list(read_json(path).get("overrides", []))
        except (OSError, ValueError, AttributeError):
            entries = []
    entry = {
        "overridden_at_local_clock": _local_clock_text(),
        "by_player_id": identity.player_id,
        "by_player_name": identity.player_name,
        "stuck_player_id": stuck_claim.player_id,
        "stuck_player_name": stuck_claim.player_name,
        "stuck_heartbeat_count": stuck_claim.heartbeat_count,
        "put_back_failure": stuck_claim.put_back_failure,
        "stuck_save_generation": stuck_claim.save_manifest.generation if stuck_claim.save_manifest else None,
        "kept_backup_folder": kept_folder.name if kept_folder else None,
    }
    entries.append(entry)
    world.overrides_folder.mkdir(parents=True, exist_ok=True)
    write_json_atomically(path, {"format_version": OVERRIDE_LOG_FORMAT_VERSION, "overrides": entries})
    return entry


def read_overrides(world):
    """Every player's override log entries, oldest first (by their own
    clocks, so the order across PCs is approximate)."""
    if not world.overrides_folder.is_dir():
        return []
    entries = []
    for path in sorted(world.overrides_folder.glob("*.json")):
        try:
            entries += [entry for entry in read_json(path).get("overrides", []) if isinstance(entry, dict)]
        except (OSError, ValueError, AttributeError):
            continue
    return sorted(entries, key=lambda entry: str(entry.get("overridden_at_local_clock", "")))
