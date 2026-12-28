"""Copying the world between the shared folder and the game's save folder.

Copy in (before playing): wait until the shared save matches the latest
manifest any claim records (the files may still be downloading), back up
this PC's own copy of the world, then copy the shared save into the game's
save folder.

Put back (after the game exits): wait until the game's files stop changing,
move the current shared save into backups/ (keeping the last few), copy the
new files into save/, and wait for them to upload. The new manifest then goes
into the player's claim as they release it. Right before save/ is touched,
the lock is checked again (put_back's recheck_owner): if another player has
taken the world meanwhile, save/ is left alone and WorldTakenOverError is
raised, and the caller saves this player's copy aside with
save_conflict_backup, in the world's conflicts/ folder.

Move out (after a put-back): move the world out of the game's save folder
into this PC's local backups, so the game only lists the shared world while
this player has it checked out, and every session copies it in fresh.

Snapshots (during play): whenever the game's files change and stay still,
copy them to snapshots/<player ID>/, so the next player can recover the
session if this one crashes.

OneDrive marks the folders it syncs read-only, and Windows won't delete a
read-only folder, so folders are removed with _remove_tree and
_remove_empty_folder, which clear that mark first.

Files are only copied after they've stayed unchanged for the profile's
settle time, never mid-write, and every copy is checked against its checksum.

A world is either a fixed list of files or a whole folder whose file names
change from save to save (see profiles.py). For a folder world, every copy
mirrors the folder: files the new version doesn't have are removed, so old
and new saves never mix.
"""

import errno
import os
import shutil
import stat
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .json_files import read_json, replace_file, write_json_atomically
from .player_world_settings import local_backups_folder
from .save_manifest import SaveManifest, SavedFile, describe_files, describe_saved_at, files_match, utc_now_text
from .storage import FileSyncState

BACKUP_INFO_FILE_NAME = "backup.json"
SNAPSHOT_INFO_FILE_NAME = "snapshot.json"
CONFLICT_INFO_FILE_NAME = "conflict.json"
CONFLICT_FILES_FOLDER_NAME = "files"
LOCAL_BACKUPS_TO_KEEP = 5


class SaveError(Exception):
    """A problem copying the world, explained for the player."""


class WorldTakenOverError(SaveError):
    """Another player took the world before it was put back, so the shared
    save wasn't touched. owners: their claims."""

    def __init__(self, owners):
        self.owners = list(owners)
        names = ", ".join(claim.player_name for claim in self.owners) or "Another player"
        super().__init__(f"{names} took over the world before it was put back, so the shared save wasn't touched.")


@dataclass(frozen=True)
class SaveTimings:
    download_timeout_seconds: float = 600.0
    upload_timeout_seconds: float = 600.0
    still_timeout_seconds: float = 300.0
    poll_interval_seconds: float = 2.0


@dataclass
class CopyInResult:
    manifest: SaveManifest | None  # None: no save in the shared folder yet
    copied: bool
    local_backup_folder: Path | None
    message: str


@dataclass
class PutBackResult:
    manifest: SaveManifest
    changed: bool
    backup_folder: Path | None
    upload_confirmed: bool
    message: str


@dataclass(frozen=True)
class SnapshotInfo:
    player_id: str
    player_name: str
    based_on_generation: int  # the save generation the session started from
    files: tuple[SavedFile, ...]
    taken_at_local_clock: str = ""


def _local_clock_text():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def latest_save_manifest(claims):
    """The highest-generation manifest any claim records, or None."""
    manifests = [claim.save_manifest for claim in claims if claim.save_manifest is not None]
    return max(manifests, key=lambda manifest: manifest.generation, default=None)


def _check_names_belong_to_world(names, profile, world, source):
    """Names in a manifest come from other players' files: only accept the
    world's own file names, so nothing can point outside the save folder."""
    unexpected = [name for name in names if not profile.is_world_file_name(name, world.game_world_name)]
    if unexpected:
        raise SaveError(f"{source} lists files that aren't part of this world: {', '.join(sorted(map(str, unexpected)))}")


def _missing_world_message(world, profile, folder):
    if profile.world_is_folder:
        return (f"There's no world folder {profile.world_folder_name(world.game_world_name)} in {folder}. "
                f"Check the world is called \"{world.game_world_name}\" in {profile.display_name} "
                "and is a local world, not a cloud one.")
    return f"The world files aren't in {folder}."


def _present_world_names(profile, world, folder):
    """The world's files that exist in folder now."""
    names = profile.world_file_names(folder, world.game_world_name)
    return [name for name in names if (Path(folder) / name).is_file()]


def _world_fingerprint(profile, world, folder):
    """Names, sizes and times of the world's files, or None if a fixed-list
    file is missing or a folder world has no files."""
    names = profile.world_file_names(folder, world.game_world_name)
    if not names:
        return None
    measured = _fingerprint(folder, names)
    return None if measured is None else (tuple(names), measured)


def _wait_until_world_still(profile, world, folder, timeout_seconds, sleep, clock):
    """Wait until the world's files exist, stay unchanged for the profile's
    settle time and look like a finished save. Returns (True, None), or
    (False, reason) if that doesn't happen within timeout_seconds."""
    settle_seconds = profile.settle_seconds
    deadline = clock() + timeout_seconds
    last = _world_fingerprint(profile, world, folder)
    still_since = clock()
    while True:
        if last is not None and clock() - still_since >= settle_seconds:
            reason = profile.unfinished_save_reason(folder, world.game_world_name)
            if reason is None:
                return True, None
        else:
            reason = "the files kept changing"
        if clock() >= deadline:
            return False, reason
        sleep(min(1.0, settle_seconds))
        current = _world_fingerprint(profile, world, folder)
        if current != last:
            last = current
            still_since = clock()


def _find_conflicted_copies(provider, folder, names):
    """Conflicted copies of the named files, which may sit in subfolders."""
    by_parent = {}
    for name in names:
        relative = Path(name)
        by_parent.setdefault(relative.parent, []).append(relative.name)
    conflicted = []
    for parent, file_names in by_parent.items():
        conflicted += provider.find_conflicted_copies(Path(folder) / parent, file_names)
    return conflicted


def _remove_files_not_in(profile, world, folder, keep_names):
    """For a folder world: delete files in the world's folder that aren't in
    keep_names (ignored files are left alone). Fixed-list worlds: nothing."""
    if not profile.world_is_folder:
        return []
    keep = {name.lower() for name in keep_names}
    removed = []
    for name in profile.world_file_names(folder, world.game_world_name):
        if name.lower() not in keep:
            (Path(folder) / name).unlink()
            removed.append(name)
    return removed


def _all_files(folder, skip_names=()):
    """Every file under folder, relative with forward slashes."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*")
                  if path.is_file() and path.name not in skip_names)


def _clear_read_only_and_retry(function, path, error):
    """shutil.rmtree's error handler: OneDrive marks synced folders
    read-only, which makes Windows refuse to delete them. Clear the mark
    and try once more."""
    if not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE)
    function(path)


def _remove_tree(folder):
    """Delete a folder and everything in it, read-only folders included."""
    shutil.rmtree(folder, onexc=_clear_read_only_and_retry)


def _remove_empty_folder(path):
    """Delete a folder if it's empty (even if marked read-only); leave it otherwise."""
    try:
        path.rmdir()
        return
    except OSError:
        pass
    try:
        if any(path.iterdir()):
            return  # not empty
        os.chmod(path, stat.S_IWRITE)
        path.rmdir()
    except OSError:
        pass


def _remove_empty_folders(folder):
    folder = Path(folder)
    if not folder.is_dir():
        return
    for path in sorted((entry for entry in folder.rglob("*") if entry.is_dir()), key=lambda entry: len(entry.parts),
                       reverse=True):
        _remove_empty_folder(path)


def _fingerprint(folder, names):
    result = []
    for name in names:
        try:
            status = (Path(folder) / name).stat()
        except OSError:
            return None
        result.append((status.st_size, status.st_mtime_ns))
    return tuple(result)


def wait_until_still(folder, names, settle_seconds, timeout_seconds, sleep=time.sleep, clock=time.monotonic):
    """Wait until all the files exist and stay unchanged for settle_seconds.
    Returns False if that doesn't happen within timeout_seconds."""
    deadline = clock() + timeout_seconds
    last = _fingerprint(folder, names)
    still_since = clock()
    while True:
        if last is not None and clock() - still_since >= settle_seconds:
            return True
        if clock() >= deadline:
            return False
        sleep(min(1.0, settle_seconds))
        current = _fingerprint(folder, names)
        if current != last:
            last = current
            still_since = clock()


def _copy_files(source_folder, target_folder, names):
    """Copy each file to a temporary name beside its target, then swap it in,
    so the target is never half-written."""
    for name in names:
        target = Path(target_folder) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.ogs-tmp")
        shutil.copyfile(Path(source_folder) / name, temporary)
        replace_file(temporary, target)


def _prune_folders(parent, keep):
    if not parent.is_dir():
        return
    folders = sorted(entry for entry in parent.iterdir() if entry.is_dir())
    for folder in folders[:-keep] if len(folders) > keep else []:
        _remove_tree(folder)


def _new_unique_folder(parent, name):
    folder = parent / name
    suffix = 2
    while folder.exists():
        folder = parent / f"{name}-{suffix}"
        suffix += 1
    folder.mkdir(parents=True)
    return folder


def back_up_local_files(world, save_folder, names, keep=LOCAL_BACKUPS_TO_KEEP):
    """Copy this PC's current world files to local backups before they're
    overwritten. Returns the backup folder, or None if there was nothing."""
    existing = [name for name in names if (Path(save_folder) / name).is_file()]
    if not existing:
        return None
    parent = local_backups_folder(world)
    folder = _new_unique_folder(parent, datetime.now().strftime("%Y%m%d-%H%M%S"))
    _copy_files(save_folder, folder, existing)
    _prune_folders(parent, keep)
    return folder


# --- Copy in ----------------------------------------------------------------


def _wait_for_shared_save(world, manifest, timings, sleep, clock):
    deadline = clock() + timings.download_timeout_seconds
    while not files_match(world.save_folder, manifest):
        if clock() >= deadline:
            return False
        sleep(timings.poll_interval_seconds)
    return True


def copy_in(world, profile, provider, save_folder, expected_manifest,
            timings=SaveTimings(), sleep=time.sleep, clock=time.monotonic):
    """Bring the latest shared save into the game's save folder.

    expected_manifest: the latest manifest any claim records (see
    latest_save_manifest), or None if no player has put the world back yet.
    """
    if expected_manifest is not None:
        _check_names_belong_to_world([item.name for item in expected_manifest.files], profile, world,
                                     "The latest claim's save record")
        shared_names = [item.name for item in expected_manifest.files]
    else:
        shared_names = profile.world_file_names(world.save_folder, world.game_world_name)
    conflicted = _find_conflicted_copies(provider, world.save_folder, shared_names)
    if conflicted:
        raise SaveError(
            "The shared save has conflicting copies: "
            + ", ".join(path.name for path in conflicted)
            + ". The players need to decide which copy to keep."
        )

    if expected_manifest is None:
        present = _present_world_names(profile, world, world.save_folder)
        if not present:
            return CopyInResult(None, False, None,
                                "There's no save in the shared folder yet. The world you play "
                                f"as \"{world.game_world_name}\" is put back when you finish.")
        if len(present) != len(shared_names):
            raise SaveError("The shared save is incomplete: " + ", ".join(sorted(set(shared_names) - set(present)))
                            + " missing. It may still be downloading.")
        still, _reason = _wait_until_world_still(profile, world, world.save_folder,
                                                 timings.download_timeout_seconds, sleep, clock)
        if not still:
            raise SaveError("The shared save kept changing or is incomplete. It may still be downloading. "
                            "Try again shortly.")
        expected_manifest = SaveManifest(
            0, describe_files(world.save_folder, profile.world_file_names(world.save_folder, world.game_world_name)))
    elif not _wait_for_shared_save(world, expected_manifest, timings, sleep, clock):
        saved_at = describe_saved_at(expected_manifest)
        raise SaveError(
            "The latest world save" + (f" (put back {saved_at})" if saved_at else "") + " hasn't finished "
            f"downloading to this PC after {timings.download_timeout_seconds:.0f} seconds. "
            "If the player who put it back went offline straight away, it arrives when they're back online."
        )

    expected_names = [item.name for item in expected_manifest.files]
    local_names = _present_world_names(profile, world, save_folder)
    if files_match(save_folder, expected_manifest) and set(local_names) == set(expected_names):
        return CopyInResult(expected_manifest, False, None, "Your copy of the world is already the latest.")

    local_backup = back_up_local_files(world, save_folder, local_names)
    _copy_files(world.save_folder, save_folder, expected_names)
    _remove_files_not_in(profile, world, save_folder, expected_names)
    if not files_match(save_folder, expected_manifest):
        raise SaveError("The copied world files don't match the shared save. Nothing was played; try again.")
    saved_at = describe_saved_at(expected_manifest)
    return CopyInResult(expected_manifest, True, local_backup,
                        f"Copied in the world as put back {saved_at}." if saved_at
                        else "Copied in the latest world save.")


# --- Put back -----------------------------------------------------------------


def _move_to_backup(world, manifest, player_name):
    """Move everything in the shared save folder into backups/<generation>/.
    Moving is cheap: the sync service doesn't upload the files again.
    manifest may be None for a save no claim recorded (generation 0)."""
    present = _all_files(world.save_folder)
    if not present:
        return None
    generation = manifest.generation if manifest is not None else 0
    folder = _new_unique_folder(world.backups_folder, f"{generation:06d}")
    for name in present:
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        replace_file(world.save_folder / name, target)
    _remove_empty_folders(world.save_folder)
    write_json_atomically(folder / BACKUP_INFO_FILE_NAME, {
        "save": manifest.to_json_data() if manifest is not None else None,
        "replaced_by": player_name,
        "backed_up_at_local_clock": _local_clock_text(),
    })
    _prune_folders(world.backups_folder, world.backups_to_keep)
    return folder


def _wait_until_uploaded(provider, paths, timeout_seconds, poll_interval_seconds, sleep, clock):
    deadline = clock() + timeout_seconds
    while True:
        if all(provider.file_sync_state(path) is FileSyncState.SYNCED for path in paths):
            return True
        if clock() >= deadline:
            return False
        sleep(poll_interval_seconds)


def put_back(world, profile, provider, save_folder, identity, current_manifest,
             timings=SaveTimings(), sleep=time.sleep, clock=time.monotonic, *, recheck_owner=None,
             on_uploading=None):
    """Copy the game's world files back into the shared folder.

    current_manifest: the save this session started from (None if the shared
    folder had none). Returns a PutBackResult whose manifest goes into the
    player's claim.
    recheck_owner: called right before the shared save is touched; returns the
    claims of other players who hold the world now (empty if it's still this
    player's). If any do, nothing is written and WorldTakenOverError is raised.
    on_uploading: called once the files are copied, as the wait for the sync
    service to upload them starts.
    """
    names = profile.world_file_names(save_folder, world.game_world_name)
    missing = [name for name in names if not (Path(save_folder) / name).is_file()]
    if not names:
        raise SaveError(_missing_world_message(world, profile, save_folder) + " Nothing was put back.")
    if missing:
        raise SaveError(f"The world files aren't in {save_folder}: {', '.join(missing)} missing. "
                        "Nothing was put back.")
    still, reason = _wait_until_world_still(profile, world, save_folder, timings.still_timeout_seconds, sleep, clock)
    if not still:
        raise SaveError(f"The world doesn't look fully saved ({reason}), so the game may still be saving. "
                        "Nothing was put back yet.")

    names = profile.world_file_names(save_folder, world.game_world_name)
    files = describe_files(save_folder, names)
    shared_names = _all_files(world.save_folder)
    if current_manifest is not None and set(files) == set(current_manifest.files) \
            and files_match(world.save_folder, current_manifest) and set(shared_names) == set(names):
        return PutBackResult(current_manifest, False, None, True, "The world didn't change, so nothing was put back.")

    if recheck_owner is not None:
        owners = recheck_owner()
        if owners:
            raise WorldTakenOverError(owners)
    world.save_folder.mkdir(parents=True, exist_ok=True)
    backup_folder = _move_to_backup(world, current_manifest, identity.player_name)
    new_manifest = SaveManifest((current_manifest.generation if current_manifest else 0) + 1, files,
                                saved_at_utc=utc_now_text(), saved_by_player_name=identity.player_name)
    _copy_files(save_folder, world.save_folder, names)
    if not files_match(world.save_folder, new_manifest):
        raise SaveError("The world files changed while they were being copied. Run the put-back again.")

    if on_uploading is not None:
        on_uploading()
    uploaded = _wait_until_uploaded(provider, [world.save_folder / name for name in names],
                                    timings.upload_timeout_seconds, timings.poll_interval_seconds, sleep, clock)
    message = f"Put the world back ({describe_saved_at(new_manifest)})."
    try:
        clear_own_snapshot(world, identity)
    except OSError as error:
        # The world is already in save/, so this doesn't fail the put-back.
        # A leftover snapshot is never used: it's older than the latest save.
        message += f" (Your old snapshot couldn't be cleared: {error})"
    if not uploaded:
        message += (" It hasn't finished uploading yet: keep this PC on and online until "
                    f"{provider.display_name} shows it synced.")
    return PutBackResult(new_manifest, True, backup_folder, uploaded, message)


def save_conflict_backup(world, profile, save_folder, identity, owners, based_on_manifest=None):
    """Save this player's copy of the world aside, because another player took
    the world before it could be put back. The copy goes into the world's
    conflicts/<time>-<player ID>/ folder (never pruned), so the group can
    decide whether to use it; the shared save isn't touched.
    owners: the claims of the players who hold the world now.
    Returns the folder, or None if the world's files aren't in save_folder."""
    names = [name for name in profile.world_file_names(save_folder, world.game_world_name)
             if (Path(save_folder) / name).is_file()]
    if not names:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = _new_unique_folder(world.conflicts_folder, f"{stamp}-{identity.player_id}")
    _copy_files(save_folder, folder / CONFLICT_FILES_FOLDER_NAME, names)
    write_json_atomically(folder / CONFLICT_INFO_FILE_NAME, {
        "player_id": identity.player_id,
        "player_name": identity.player_name,
        "based_on_save": based_on_manifest.to_json_data() if based_on_manifest is not None else None,
        "world_taken_by": [{"player_id": claim.player_id, "player_name": claim.player_name} for claim in owners],
        "files": SaveManifest(0, describe_files(folder / CONFLICT_FILES_FOLDER_NAME, names)).to_json_data()["files"],
        "saved_at_local_clock": _local_clock_text(),
    })
    return folder


# --- Move out -------------------------------------------------------------------


def _is_other_drive_error(error):
    return error.errno == errno.EXDEV or getattr(error, "winerror", None) == 17  # ERROR_NOT_SAME_DEVICE


def _move_path(source, target):
    """Move a file or folder. On the same drive it's a rename: instant, and
    all or nothing (if the game has a file open, nothing moves). Across
    drives: copy, check every file, then delete the original."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(source, target)
        return
    except OSError as error:
        if not _is_other_drive_error(error):
            raise
    if source.is_dir():
        source_folder, target_folder, names = source, target, _all_files(source)
        shutil.copytree(source, target)
    else:
        source_folder, target_folder, names = source.parent, target.parent, [source.name]
        shutil.copyfile(source, target)
    if not files_match(target_folder, SaveManifest(0, describe_files(source_folder, names))):
        raise SaveError(f"The copy of {source} in {target} doesn't match, so the world was left where it was.")
    if source.is_dir():
        _remove_tree(source)
    else:
        source.unlink()


def move_world_out(world, profile, save_folder, keep=LOCAL_BACKUPS_TO_KEEP):
    """Move the world out of the game's save folder into this PC's local
    backups, once it's been put back: a shared world only sits in the game's
    save folder while this player has it checked out. For a folder world
    the whole folder moves, ignored files (like map caches) too.
    Returns the local backup folder, or None if the world wasn't there."""
    save_folder = Path(save_folder)
    if profile.world_is_folder:
        relative_paths = [profile.world_folder_name(world.game_world_name)]
        if not (save_folder / relative_paths[0]).is_dir():
            return None
    else:
        relative_paths = _present_world_names(profile, world, save_folder)
        if not relative_paths:
            return None
    parent = local_backups_folder(world)
    folder = _new_unique_folder(parent, datetime.now().strftime("%Y%m%d-%H%M%S"))
    try:
        for relative_path in relative_paths:
            _move_path(save_folder / relative_path, folder / relative_path)
    except Exception:
        _remove_empty_folders(folder)
        _remove_empty_folder(folder)
        raise
    _prune_folders(parent, keep)
    return folder


# --- Snapshots -----------------------------------------------------------------


def take_snapshot(world, profile, save_folder, identity, based_on_manifest, previous_snapshot=None,
                  sleep=time.sleep, clock=time.monotonic):
    """Copy the game's current world files to this player's snapshot folder
    if they've changed and are still. Returns the new SnapshotInfo, or None
    if there was nothing new or the files were mid-save (try again later)."""
    still, _reason = _wait_until_world_still(profile, world, save_folder, profile.settle_seconds * 3, sleep, clock)
    if not still:
        return None
    names = profile.world_file_names(save_folder, world.game_world_name)
    files = describe_files(save_folder, names)
    if previous_snapshot is not None and set(files) == set(previous_snapshot.files):
        return None
    if previous_snapshot is None and based_on_manifest is not None and set(files) == set(based_on_manifest.files):
        return None
    folder = world.snapshot_folder(identity.player_id)
    _copy_files(save_folder, folder, names)
    # The snapshot folder holds only the latest snapshot: drop the last one's leftovers.
    for name in set(_all_files(folder, skip_names=(SNAPSHOT_INFO_FILE_NAME,))) - set(names):
        (folder / name).unlink()
    _remove_empty_folders(folder)
    if not files_match(folder, SaveManifest(0, files)):
        return None  # the game saved during the copy; the next try picks it up
    snapshot = SnapshotInfo(
        player_id=identity.player_id,
        player_name=identity.player_name,
        based_on_generation=based_on_manifest.generation if based_on_manifest else 0,
        files=files,
        taken_at_local_clock=_local_clock_text(),
    )
    write_json_atomically(folder / SNAPSHOT_INFO_FILE_NAME, {
        "player_id": snapshot.player_id,
        "player_name": snapshot.player_name,
        "based_on_generation": snapshot.based_on_generation,
        "files": SaveManifest(0, files).to_json_data()["files"],
        "taken_at_local_clock": snapshot.taken_at_local_clock,
    })
    return snapshot


def read_snapshot(world, profile, player_id):
    """A player's latest snapshot, or None if they have none (or it's unreadable)."""
    info_path = world.snapshot_folder(player_id) / SNAPSHOT_INFO_FILE_NAME
    if not info_path.is_file():
        return None
    try:
        data = read_json(info_path)
        files = SaveManifest.from_json_data({"generation": 0, "files": data["files"]}).files
        snapshot = SnapshotInfo(
            player_id=player_id,
            player_name=str(data["player_name"]),
            based_on_generation=int(data["based_on_generation"]),
            files=files,
            taken_at_local_clock=str(data.get("taken_at_local_clock", "")),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None
    _check_names_belong_to_world([item.name for item in files], profile, world, "A snapshot")
    return snapshot


def restore_snapshot(world, profile, save_folder, snapshot, timings=SaveTimings(),
                     sleep=time.sleep, clock=time.monotonic):
    """Copy a snapshot into the game's save folder (after a crashed session),
    backing up this PC's own copy first."""
    folder = world.snapshot_folder(snapshot.player_id)
    manifest = SaveManifest(0, snapshot.files)
    deadline = clock() + timings.download_timeout_seconds
    while not files_match(folder, manifest):
        if clock() >= deadline:
            raise SaveError(f"{snapshot.player_name}'s snapshot hasn't finished downloading. Try again shortly.")
        sleep(timings.poll_interval_seconds)
    names = [item.name for item in snapshot.files]
    local_backup = back_up_local_files(world, save_folder, _present_world_names(profile, world, save_folder))
    _copy_files(folder, save_folder, names)
    _remove_files_not_in(profile, world, save_folder, names)
    if not files_match(save_folder, manifest):
        raise SaveError("The restored files don't match the snapshot. Try again.")
    return local_backup


def clear_own_snapshot(world, identity):
    folder = world.snapshot_folder(identity.player_id)
    if folder.is_dir():
        _remove_tree(folder)


def list_backups(world):
    """(folder, info) for each backup, oldest first. info is None if unreadable."""
    if not world.backups_folder.is_dir():
        return []
    result = []
    for folder in sorted(entry for entry in world.backups_folder.iterdir() if entry.is_dir()):
        try:
            info = read_json(folder / BACKUP_INFO_FILE_NAME)
        except (OSError, ValueError):
            info = None
        result.append((folder, info))
    return result
