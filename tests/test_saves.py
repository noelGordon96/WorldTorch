"""Tests for save copying, backups, snapshots and the play session flow,
using a stand-in storage provider and a fake clock.

The worlds here imitate Valheim 1.0's layout (a folder per world, with file
names that change between saves), made up for the tests.

Run from the repo folder:  python -m unittest discover tests
"""

import errno
import os
import stat
import tempfile
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from worldtorch.activity_log import app_log_path, world_log_path
from worldtorch.claims import (
    Claim, ClaimKind, ClaimObserver, ClaimState, SupersededClaim, describe_time_away,
)
from worldtorch.game import wait_for_game_exit
from worldtorch.game_log import WORLD_CLOSED, WORLD_LOADED, GameLogWatcher, WorldEvent
from worldtorch.identity import APP_HOME_ENVIRONMENT_VARIABLE, Identity
from worldtorch.lock import LockOutcome, LockTimings, check_can_start_session
from worldtorch.overrides import read_overrides
from worldtorch.player_world_settings import local_backups_folder, release_request_path
from worldtorch.profiles import load_profile
from worldtorch.save_manifest import SaveManifest, SavedFile, describe_files
from worldtorch.saves import (
    CONFLICT_FILES_FOLDER_NAME, CONFLICT_INFO_FILE_NAME, SaveError, SaveTimings, WorldTakenOverError, copy_in,
    latest_save_manifest, list_backups, move_world_out, put_back, read_snapshot, restore_snapshot,
    save_conflict_backup, take_snapshot,
)
from worldtorch.json_files import read_json
from worldtorch.session import PlaySession, SessionError
from worldtorch.storage import FileSyncState, ProviderStatus
from worldtorch.storage.onedrive import OneDriveProvider
from worldtorch.world import create_world

FAST_LOCK = LockTimings(upload_timeout_seconds=5, settle_seconds=0, poll_interval_seconds=1)
FAST_SAVES = SaveTimings(download_timeout_seconds=10, upload_timeout_seconds=10,
                         still_timeout_seconds=60, poll_interval_seconds=1)
CACHE_FILE = "cacheMinimapBiome"


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeProvider(OneDriveProvider):
    display_name = "FakeDrive"

    def file_sync_state(self, path):
        return FileSyncState.SYNCED if Path(path).exists() else FileSyncState.MISSING

    def provider_status(self, folder):
        return ProviderStatus.READY


def write_world_files(folder, content, save_number=1, chunks=("1e_1e__1_1", "20_20__1_1")):
    """Save the world "Shared" the way the game does: a fresh set of _main
    files numbered save_number, chunk files, and the old set removed."""
    world = folder / "Shared"
    world.mkdir(parents=True, exist_ok=True)
    for old in world.iterdir():
        if old.name != CACHE_FILE:
            old.unlink()
    for chunk in chunks:
        (world / f"{chunk}.chunk").write_bytes(b"chunk " + content)
    (world / f"_main.{save_number}.chunks").write_bytes(b"index " + content)
    (world / f"_main.{save_number}.db2").write_bytes(b"data " + content * 100)
    (world / f"_main.{save_number}.fwl2").write_bytes(b"meta " + content)
    (world / f"_main.{save_number}.ok").write_bytes(b"\x2a\x00\x00\x00")
    (world / CACHE_FILE).write_bytes(b"minimap cache on this PC")


def world_data(folder):
    """The world's main data, and the names of its files."""
    world = folder / "Shared"
    data_files = list(world.glob("_main.*.db2"))
    assert len(data_files) == 1, data_files
    return data_files[0].read_bytes(), sorted(path.name for path in world.iterdir())


class SaveTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_folder = tempfile.TemporaryDirectory()
        root = Path(self.temporary_folder.name)
        self.root = root
        environment = mock.patch.dict(os.environ, {APP_HOME_ENVIRONMENT_VARIABLE: str(root / "app_home")})
        environment.start()
        self.addCleanup(environment.stop)
        cloud = mock.patch("worldtorch.session.find_steam_cloud_worlds", return_value=[])
        self.find_cloud_worlds = cloud.start()
        self.addCleanup(cloud.stop)
        self.world = create_world(root / "world", "Shared World", "valheim", game_world_name="Shared")
        self.profile = load_profile("valheim")
        self.provider = FakeProvider()
        self.clock = FakeClock()
        self.noel_saves = root / "noel_saves"
        self.chris_saves = root / "chris_saves"
        self.noel_saves.mkdir()
        self.chris_saves.mkdir()
        self.noel = Identity(uuid.uuid4().hex, "Noel")
        self.chris = Identity(uuid.uuid4().hex, "Chris")

    def tearDown(self):
        self.temporary_folder.cleanup()

    def put_back(self, save_folder, identity, current):
        return put_back(self.world, self.profile, self.provider, save_folder, identity, current,
                        FAST_SAVES, self.clock.sleep, self.clock)

    def copy_in(self, save_folder, expected):
        return copy_in(self.world, self.profile, self.provider, save_folder, expected,
                       FAST_SAVES, self.clock.sleep, self.clock)


class CopyAndBackupTests(SaveTestCase):
    def test_first_copy_in_with_no_shared_save(self):
        result = self.copy_in(self.noel_saves, None)
        self.assertIsNone(result.manifest)
        self.assertFalse(result.copied)

    def test_manifest_lists_the_whole_world_folder_but_not_the_cache(self):
        write_world_files(self.noel_saves, b"v1")
        first = self.put_back(self.noel_saves, self.noel, None)
        names = sorted(item.name for item in first.manifest.files)
        self.assertEqual(names, ["Shared/1e_1e__1_1.chunk", "Shared/20_20__1_1.chunk", "Shared/_main.1.chunks",
                                 "Shared/_main.1.db2", "Shared/_main.1.fwl2", "Shared/_main.1.ok"])
        self.assertFalse((self.world.save_folder / "Shared" / CACHE_FILE).exists())

    def test_put_back_then_copy_in_on_another_pc(self):
        write_world_files(self.noel_saves, b"v1")
        first = self.put_back(self.noel_saves, self.noel, None)
        self.assertEqual(first.manifest.generation, 1)
        self.assertEqual(first.manifest.saved_by_player_name, self.noel.player_name)
        self.assertTrue(first.changed)
        self.assertIsNone(first.backup_folder)

        write_world_files(self.chris_saves, b"chris's own old copy", save_number=7, chunks=("aa_bb__1_1",))
        result = self.copy_in(self.chris_saves, first.manifest)
        self.assertTrue(result.copied)
        data, names = world_data(self.chris_saves)
        self.assertEqual(data, b"data " + b"v1" * 100)
        # Mirrored: Chris's old save set is gone, his own minimap cache stays.
        self.assertEqual(names, ["1e_1e__1_1.chunk", "20_20__1_1.chunk", "_main.1.chunks", "_main.1.db2",
                                 "_main.1.fwl2", "_main.1.ok", CACHE_FILE])
        backed_up = result.local_backup_folder / "Shared" / "_main.7.db2"
        self.assertEqual(backed_up.read_bytes(), b"data " + b"chris's own old copy" * 100)
        self.assertTrue(str(result.local_backup_folder).startswith(str(local_backups_folder(self.world))))

    def test_second_put_back_keeps_a_backup_and_replaces_renamed_files(self):
        write_world_files(self.noel_saves, b"v1", save_number=1)
        first = self.put_back(self.noel_saves, self.noel, None)
        write_world_files(self.noel_saves, b"v2", save_number=2, chunks=("1e_1e__1_2",))
        second = self.put_back(self.noel_saves, self.noel, first.manifest)
        self.assertEqual(second.manifest.generation, 2)
        self.assertEqual(second.backup_folder.name, "000001")
        self.assertEqual((second.backup_folder / "Shared" / "_main.1.db2").read_bytes(), b"data " + b"v1" * 100)
        data, names = world_data(self.world.save_folder)
        self.assertEqual(data, b"data " + b"v2" * 100)
        self.assertEqual(names, ["1e_1e__1_2.chunk", "_main.2.chunks", "_main.2.db2", "_main.2.fwl2", "_main.2.ok"])
        (_folder, info), = list_backups(self.world)
        self.assertEqual(info["save"]["generation"], 1)
        self.assertEqual(info["replaced_by"], "Noel")

    def test_unchanged_world_is_not_put_back(self):
        write_world_files(self.noel_saves, b"v1")
        first = self.put_back(self.noel_saves, self.noel, None)
        (self.noel_saves / "Shared" / CACHE_FILE).write_bytes(b"cache changed, which doesn't count")
        again = self.put_back(self.noel_saves, self.noel, first.manifest)
        self.assertFalse(again.changed)
        self.assertEqual(again.manifest, first.manifest)
        self.assertEqual(list_backups(self.world), [])

    def test_only_the_last_few_backups_are_kept(self):
        manifest = None
        for version in range(8):
            write_world_files(self.noel_saves, f"v{version}".encode(), save_number=version)
            manifest = self.put_back(self.noel_saves, self.noel, manifest).manifest
        names = [folder.name for folder, _info in list_backups(self.world)]
        self.assertEqual(names, ["000003", "000004", "000005", "000006", "000007"])

    def test_put_back_refuses_a_missing_world(self):
        with self.assertRaises(SaveError) as caught:
            self.put_back(self.noel_saves, self.noel, None)
        self.assertIn("local world", str(caught.exception))
        self.assertFalse(self.world.save_folder.exists())

    def test_put_back_refuses_an_unfinished_save(self):
        write_world_files(self.noel_saves, b"v1", save_number=1)
        # Mid-save: the next set has started but the old one is still there.
        (self.noel_saves / "Shared" / "_main.2.db2").write_bytes(b"half written")
        with self.assertRaises(SaveError) as caught:
            self.put_back(self.noel_saves, self.noel, None)
        self.assertIn("fully saved", str(caught.exception))
        self.assertFalse(self.world.save_folder.exists())

    def test_put_back_rechecks_the_owner_and_saves_aside_as_a_conflict(self):
        write_world_files(self.noel_saves, b"v1")
        first = self.put_back(self.noel_saves, self.noel, None)
        write_world_files(self.noel_saves, b"v2", save_number=2)
        chris = Claim(self.chris.player_id, "Chris", ClaimKind.SESSION, ClaimState.ACTIVE)
        with self.assertRaises(WorldTakenOverError) as caught:
            put_back(self.world, self.profile, self.provider, self.noel_saves, self.noel, first.manifest,
                     FAST_SAVES, self.clock.sleep, self.clock, recheck_owner=lambda: [chris])
        self.assertEqual(caught.exception.owners, [chris])
        self.assertEqual(world_data(self.world.save_folder)[0], b"data " + b"v1" * 100)  # untouched
        self.assertEqual(list_backups(self.world), [])

        folder = save_conflict_backup(self.world, self.profile, self.noel_saves, self.noel, [chris], first.manifest)
        self.assertEqual(folder.parent, self.world.conflicts_folder)
        self.assertIn(self.noel.player_id, folder.name)
        self.assertEqual(world_data(folder / CONFLICT_FILES_FOLDER_NAME)[0], b"data " + b"v2" * 100)
        self.assertFalse((folder / CONFLICT_FILES_FOLDER_NAME / "Shared" / CACHE_FILE).exists())
        info = read_json(folder / CONFLICT_INFO_FILE_NAME)
        self.assertEqual(info["player_name"], "Noel")
        self.assertEqual(info["world_taken_by"], [{"player_id": self.chris.player_id, "player_name": "Chris"}])
        self.assertEqual(info["based_on_save"]["generation"], 1)
        # Still this player's: the recheck finds nobody and the put-back goes ahead.
        result = put_back(self.world, self.profile, self.provider, self.noel_saves, self.noel, first.manifest,
                          FAST_SAVES, self.clock.sleep, self.clock, recheck_owner=lambda: [])
        self.assertEqual(result.manifest.generation, 2)

    def test_put_back_says_when_the_upload_wait_starts(self):
        write_world_files(self.noel_saves, b"v1")
        uploading = []
        result = put_back(self.world, self.profile, self.provider, self.noel_saves, self.noel, None,
                          FAST_SAVES, self.clock.sleep, self.clock, on_uploading=lambda: uploading.append(
                              all((self.world.save_folder / item.name).is_file() for item in describe_files(
                                  self.noel_saves, self.profile.world_file_names(self.noel_saves, "Shared")))))
        self.assertEqual(uploading, [True])  # once, with the files already in the shared folder
        self.assertTrue(result.changed)
        # Nothing changed: nothing to upload, so it isn't called.
        put_back(self.world, self.profile, self.provider, self.noel_saves, self.noel, result.manifest,
                 FAST_SAVES, self.clock.sleep, self.clock, on_uploading=lambda: uploading.append(False))
        self.assertEqual(uploading, [True])

    def test_copy_in_waits_for_files_still_downloading(self):
        write_world_files(self.noel_saves, b"v1")
        first = self.put_back(self.noel_saves, self.noel, None)
        # This PC has the claim saying version 2, but not yet the files.
        newer = SaveManifest(2, first.manifest.files[:-1] + (SavedFile("Shared/_main.2.ok", 4, "0" * 64),))
        with self.assertRaises(SaveError) as caught:
            self.copy_in(self.chris_saves, newer)
        self.assertIn("hasn't finished downloading", str(caught.exception))
        self.assertEqual(list(self.chris_saves.iterdir()), [])
        self.assertTrue(self.copy_in(self.chris_saves, first.manifest).copied)

    def test_copy_in_refuses_files_from_outside_the_world(self):
        for name in ["..\\..\\elsewhere.txt", "Shared/../../elsewhere.txt", "Other/_main.1.db2",
                     "C:/Windows/x.dll", "Shared/" + CACHE_FILE]:
            with self.subTest(name=name), self.assertRaises(SaveError):
                self.copy_in(self.chris_saves, SaveManifest(3, (SavedFile(name, 1, "0" * 64),)))

    def test_copy_in_refuses_conflicted_copies(self):
        write_world_files(self.noel_saves, b"v1")
        first = self.put_back(self.noel_saves, self.noel, None)
        (self.world.save_folder / "Shared" / "_main.1-DESKTOP-1.db2").write_bytes(b"other version")
        with self.assertRaises(SaveError):
            self.copy_in(self.chris_saves, first.manifest)

    def test_read_only_folders_are_removed(self):
        # OneDrive marks the folders it syncs read-only, and Windows won't
        # delete a read-only folder: pruning backups and clearing the
        # snapshot must still work.
        def mark_read_only(folder):
            for path in [folder, *(entry for entry in folder.rglob("*") if entry.is_dir())]:
                os.chmod(path, stat.S_IREAD)
            if not os.stat(folder).st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
                self.skipTest("can't mark a folder read-only here")

        manifest = None
        for version in range(7):
            write_world_files(self.noel_saves, f"v{version}".encode(), save_number=version)
            result = self.put_back(self.noel_saves, self.noel, manifest)
            manifest = result.manifest
            if result.backup_folder is not None:
                mark_read_only(result.backup_folder)
        self.assertEqual(len(list_backups(self.world)), 5)

        write_world_files(self.noel_saves, b"during play", save_number=20)
        self.assertIsNotNone(take_snapshot(self.world, self.profile, self.noel_saves, self.noel, manifest, None,
                                           self.clock.sleep, self.clock))
        mark_read_only(self.world.snapshot_folder(self.noel.player_id))
        mark_read_only(self.world.save_folder)
        write_world_files(self.noel_saves, b"final", save_number=21)
        result = self.put_back(self.noel_saves, self.noel, manifest)
        self.assertEqual(result.manifest.generation, 8)
        self.assertFalse(self.world.snapshot_folder(self.noel.player_id).exists())

    def test_move_world_out_keeps_it_in_local_backups(self):
        write_world_files(self.noel_saves, b"v1")
        folder = move_world_out(self.world, self.profile, self.noel_saves)
        self.assertFalse((self.noel_saves / "Shared").exists())
        self.assertEqual(world_data(folder)[0], b"data " + b"v1" * 100)
        self.assertTrue((folder / "Shared" / CACHE_FILE).is_file())  # nothing is deleted
        self.assertTrue(str(folder).startswith(str(local_backups_folder(self.world))))
        self.assertIsNone(move_world_out(self.world, self.profile, self.noel_saves))

    def test_move_world_out_across_drives_copies_checks_and_deletes(self):
        write_world_files(self.noel_saves, b"v1")
        other_drive = OSError(errno.EXDEV, "not the same device")
        with mock.patch("worldtorch.saves.os.rename", side_effect=other_drive):
            folder = move_world_out(self.world, self.profile, self.noel_saves)
        self.assertFalse((self.noel_saves / "Shared").exists())
        self.assertEqual(world_data(folder)[0], b"data " + b"v1" * 100)

    def test_latest_manifest_is_the_highest_generation(self):
        older = SaveManifest(1, ())
        newer = SaveManifest(4, ())
        claims = [
            Claim(self.noel.player_id, "Noel", ClaimKind.SESSION, ClaimState.RELEASED, save_manifest=newer),
            Claim(self.chris.player_id, "Chris", ClaimKind.SESSION, ClaimState.ACTIVE, save_manifest=older),
            Claim(self.chris.player_id, "Chris", ClaimKind.MAINTENANCE, ClaimState.ACTIVE),
        ]
        self.assertEqual(latest_save_manifest(claims), newer)
        self.assertIsNone(latest_save_manifest([]))


class SnapshotTests(SaveTestCase):
    def test_snapshot_only_when_changed_and_restorable(self):
        write_world_files(self.noel_saves, b"v1", save_number=1)
        base = self.put_back(self.noel_saves, self.noel, None).manifest
        self.assertIsNone(take_snapshot(self.world, self.profile, self.noel_saves, self.noel, base,
                                        None, self.clock.sleep, self.clock))
        write_world_files(self.noel_saves, b"first snapshot", save_number=2, chunks=("old_chunk",))
        first = take_snapshot(self.world, self.profile, self.noel_saves, self.noel, base,
                              None, self.clock.sleep, self.clock)
        write_world_files(self.noel_saves, b"mid-session", save_number=3)
        snapshot = take_snapshot(self.world, self.profile, self.noel_saves, self.noel, base,
                                 first, self.clock.sleep, self.clock)
        self.assertEqual(snapshot.based_on_generation, 1)
        self.assertIsNone(take_snapshot(self.world, self.profile, self.noel_saves, self.noel, base,
                                        snapshot, self.clock.sleep, self.clock))
        # Only the latest snapshot's files are kept.
        self.assertFalse((self.world.snapshot_folder(self.noel.player_id) / "Shared" / "old_chunk.chunk").exists())

        found = read_snapshot(self.world, self.profile, self.noel.player_id)
        self.assertEqual(found.player_name, "Noel")
        self.assertEqual(set(found.files), set(snapshot.files))
        write_world_files(self.chris_saves, b"chris's copy", save_number=9)
        restore_snapshot(self.world, self.profile, self.chris_saves, found, FAST_SAVES, self.clock.sleep, self.clock)
        data, names = world_data(self.chris_saves)
        self.assertEqual(data, b"data " + b"mid-session" * 100)
        self.assertNotIn("_main.9.db2", names)

    def test_put_back_clears_own_snapshot(self):
        write_world_files(self.noel_saves, b"v1")
        base = self.put_back(self.noel_saves, self.noel, None).manifest
        write_world_files(self.noel_saves, b"v2", save_number=2)
        take_snapshot(self.world, self.profile, self.noel_saves, self.noel, base, None, self.clock.sleep, self.clock)
        self.put_back(self.noel_saves, self.noel, base)
        self.assertIsNone(read_snapshot(self.world, self.profile, self.noel.player_id))


CLOSED = None  # in a FakeLogWatcher batch: the game closed the world it had loaded


class FakeLogWatcher:
    """Each batch is what one check reads: world names loaded, or CLOSED."""

    def __init__(self, *batches):
        self.batches = list(batches)

    def world_events(self):
        batch = self.batches.pop(0) if self.batches else []
        return [WorldEvent(WORLD_CLOSED) if item is CLOSED else WorldEvent(WORLD_LOADED, item) for item in batch]


@mock.patch("worldtorch.session.find_game_processes", return_value=[])
class PlaySessionTests(SaveTestCase):
    def session(self, identity, save_folder):
        return PlaySession(self.world, identity, self.provider, self.profile, save_folder, report=lambda text: None,
                           lock_timings=FAST_LOCK, save_timings=FAST_SAVES, sleep=self.clock.sleep, clock=self.clock)

    def test_world_passes_from_player_to_player(self, _find):
        write_world_files(self.noel_saves, b"noel's world")
        noel = self.session(self.noel, self.noel_saves)
        self.assertTrue(noel.start().acquired)
        self.assertEqual(noel.finish().manifest.generation, 1)

        chris = self.session(self.chris, self.chris_saves)
        self.assertTrue(chris.start().acquired)
        self.assertEqual(world_data(self.chris_saves)[0], b"data " + b"noel's world" * 100)
        self.assertEqual(self.world.read_own_claim(self.chris.player_id).save_manifest.generation, 1)
        write_world_files(self.chris_saves, b"chris played", save_number=2)
        self.assertEqual(chris.finish().manifest.generation, 2)

        # Noel's next session must pick up Chris's version, not keep his own.
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        data, names = world_data(self.noel_saves)
        self.assertEqual(data, b"data " + b"chris played" * 100)
        self.assertNotIn("_main.1.db2", names)
        noel.finish()

    def test_world_is_only_in_the_game_folder_while_checked_out(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        noel.finish()
        # Put back, so moved out: the game no longer lists it.
        self.assertFalse((self.noel_saves / "Shared").exists())
        (backup,) = [folder for folder in local_backups_folder(self.world).iterdir()]
        self.assertEqual(world_data(backup)[0], b"data " + b"v1" * 100)
        # The next session always copies it in fresh.
        reports = []
        noel = self.session(self.noel, self.noel_saves)
        noel.report = reports.append
        noel.start()
        self.assertTrue(any(line.startswith("Copied in the world as put back today at ") for line in reports),
                        reports)  # when it was put back, not a version number
        self.assertEqual(world_data(self.noel_saves)[0], b"data " + b"v1" * 100)
        noel.finish()
        self.assertFalse((self.noel_saves / "Shared").exists())

    def test_world_moving_out_fails_without_failing_the_put_back(self, _find):
        write_world_files(self.noel_saves, b"v1")
        reports = []
        noel = self.session(self.noel, self.noel_saves)
        noel.report = reports.append
        noel.start()
        with mock.patch("worldtorch.saves._move_path", side_effect=PermissionError(13, "in use")):
            self.assertEqual(noel.finish().manifest.generation, 1)
        self.assertFalse(self.world.read_own_claim(self.noel.player_id).is_active)
        self.assertTrue(any("couldn't be moved out" in text for text in reports))
        self.assertEqual(world_data(self.noel_saves)[0], b"data " + b"v1" * 100)
        self.assertEqual(list(local_backups_folder(self.world).iterdir()), [])

    def test_failed_put_back_leaves_the_world_in_the_game_folder(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        write_world_files(self.noel_saves, b"v2", save_number=2)
        with mock.patch("worldtorch.session.put_back", side_effect=SaveError("disk full")):
            with self.assertRaises(SaveError):
                noel.finish()
        self.assertEqual(world_data(self.noel_saves)[0], b"data " + b"v2" * 100)

    def test_own_record_of_latest_save_survives_the_next_claim(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        noel.finish()
        # Only Noel's claim knows version 1. A new claim must keep that record.
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        self.assertEqual(self.world.read_own_claim(self.noel.player_id).save_manifest.generation, 1)
        noel.finish()

    def test_resume_keeps_progress_on_this_pc(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        noel.finish()
        crashed = self.session(self.noel, self.noel_saves)
        crashed.start()
        write_world_files(self.noel_saves, b"progress before the crash", save_number=2)
        # The app died here: no finish, the claim stays active.
        resumed = self.session(self.noel, self.noel_saves)
        self.assertTrue(resumed.start(resume_own=True).acquired)
        self.assertEqual(world_data(self.noel_saves)[0], b"data " + b"progress before the crash" * 100)
        self.assertEqual(resumed.finish().manifest.generation, 2)

    def test_upload_problem_says_when_put_back_without_playing_works(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        self.assertIn("nothing to put back", noel.upload_problem())
        noel.start()
        noel.finish()
        crashed = self.session(self.noel, self.noel_saves)
        crashed.start()
        # The app died here: the unclosed session can be put back.
        self.assertIsNone(self.session(self.noel, self.noel_saves).upload_problem())
        # Not once Chris took it over.
        taken_over = SupersededClaim(self.noel.player_id, crashed.lock.claim.heartbeat_count)
        self.world.write_own_claim(Claim(player_id=self.chris.player_id, player_name="Chris",
                                         kind=ClaimKind.SESSION, state=ClaimState.ACTIVE,
                                         superseded_claims=(taken_over,)))
        self.assertIn("took over", self.session(self.noel, self.noel_saves).upload_problem())

    def _chris_takes_over(self, noel_session):
        taken_over = SupersededClaim(self.noel.player_id, noel_session.lock.claim.heartbeat_count)
        self.world.write_own_claim(Claim(player_id=self.chris.player_id, player_name="Chris",
                                         kind=ClaimKind.SESSION, state=ClaimState.ACTIVE,
                                         superseded_claims=(taken_over,)))

    def _assert_saved_aside(self, error, data):
        self.assertIn("Chris took over", str(error))
        self.assertIn("conflict backup", str(error))
        (folder,) = list(self.world.conflicts_folder.iterdir())
        self.assertEqual(world_data(folder / CONFLICT_FILES_FOLDER_NAME)[0], data)
        self.assertEqual(world_data(self.world.save_folder)[0], b"data " + b"v1" * 100)  # the live world stays
        self.assertFalse(self.world.read_own_claim(self.noel.player_id).is_active)
        self.assertEqual(world_data(self.noel_saves)[0], data)  # still on this PC too

    def test_taken_over_session_is_saved_aside_as_a_conflict(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        noel.finish()
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        write_world_files(self.noel_saves, b"noel's late progress", save_number=2)
        self._chris_takes_over(noel)
        with self.assertRaises(SessionError) as caught:
            noel.finish()
        self._assert_saved_aside(caught.exception, b"data " + b"noel's late progress" * 100)

    def test_take_over_while_waiting_to_put_back_is_caught_before_writing(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        noel.finish()
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        write_world_files(self.noel_saves, b"saved slowly", save_number=2)

        def game_still_saving_while_chris_takes_over(*arguments):
            self._chris_takes_over(noel)
            return True, None

        with mock.patch("worldtorch.saves._wait_until_world_still",
                        side_effect=game_still_saving_while_chris_takes_over):
            with self.assertRaises(SessionError) as caught:
                noel.finish()
        self._assert_saved_aside(caught.exception, b"data " + b"saved slowly" * 100)

    def test_only_the_player_holding_the_world_writes_its_world_log(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        self.assertTrue(noel.start().acquired)
        chris = self.session(self.chris, self.chris_saves)
        self.assertFalse(chris.start().acquired)  # Noel has it: Chris's failed take isn't in the world log
        noel.finish()
        lines = world_log_path(self.world).read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].endswith("  Noel  Took the world."))
        self.assertTrue(lines[-1].endswith(" Released the world."))
        self.assertIn("  Noel  Put the world back (today at ", lines[-1])
        self.assertFalse(any("  Chris  " in line for line in lines))
        # A takeover is written by the player taking over, who holds the world from then.
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        stopped = self.world.read_own_claim(self.noel.player_id)
        chris = self.session(self.chris, self.chris_saves)
        self.assertTrue(chris.start(take_over=(stopped,)).acquired)
        lines = world_log_path(self.world).read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[-2].endswith("  Chris  Took the world over from Noel (their session had stopped)."))
        # Noel no longer holds it, so his conflict copy goes in his own logs, not the world log.
        with self.assertRaises(SessionError):
            noel.finish()
        self.assertEqual(world_log_path(self.world).read_text(encoding="utf-8").splitlines(), lines)
        chris.finish()
        # Every line a session reports goes into the app log, tagged with the world.
        app_log = app_log_path().read_text(encoding="utf-8")
        self.assertIn("  [Shared World]  Took the world over from Noel (their session had stopped).", app_log)

    def test_game_running_blocks_start(self, find):
        find.return_value = ["a process"]
        with self.assertRaises(Exception):
            self.session(self.noel, self.noel_saves).start()
        self.assertIsNone(self.world.read_own_claim(self.noel.player_id))

    def test_failed_put_back_is_written_into_the_claim(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        noel.finish()
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        for path in (self.noel_saves / "Shared").iterdir():
            path.unlink()  # e.g. the player picked a cloud world
        with self.assertRaises(SaveError):
            noel.finish()

        claim = self.world.read_own_claim(self.noel.player_id)
        self.assertTrue(claim.is_active)
        self.assertTrue(claim.put_back_failed)
        self.assertIn("local world", claim.put_back_failure)
        # Never stale, so nobody takes over and loses the newest world.
        observer = ClaimObserver()
        observer.observe([claim], now=0)
        self.assertFalse(observer.is_stale(claim, now=10_000))
        # Other players are told why they're blocked.
        problem = check_can_start_session(self.world, self.chris, self.provider)
        self.assertIs(problem.outcome, LockOutcome.PUT_BACK_FAILED)
        self.assertIn("Noel", problem.message)
        # Noel fixes it and uploads (a resumed session): the failure clears.
        write_world_files(self.noel_saves, b"v2", save_number=2)
        uploaded = self.session(self.noel, self.noel_saves)
        self.assertTrue(uploaded.start(resume_own=True).acquired)
        self.assertEqual(uploaded.finish().manifest.generation, 2)
        claim = self.world.read_own_claim(self.noel.player_id)
        self.assertFalse(claim.is_active)
        self.assertEqual(claim.put_back_failure, "")

    def test_a_first_session_whose_world_was_never_created_just_releases_it(self, _find):
        # No save yet, and the game was closed before the world was created.
        noel = self.session(self.noel, self.noel_saves)
        self.assertTrue(noel.start().acquired)
        result = noel.finish()
        self.assertFalse(result.changed)
        self.assertIsNone(result.manifest)
        self.assertIn("never created", result.message)
        claim = self.world.read_own_claim(self.noel.player_id)
        self.assertFalse(claim.is_active)
        self.assertEqual(claim.put_back_failure, "")
        self.assertIsNone(check_can_start_session(self.world, self.chris, self.provider))
        self.assertFalse(any(path.is_file() for path in self.world.save_folder.rglob("*")))

    def test_a_put_back_that_failed_for_a_world_never_created_can_be_cleared(self, _find):
        # From before the fix: the empty first session was recorded as a failed put-back.
        crashed = self.session(self.noel, self.noel_saves)
        crashed.start()
        crashed.lock.record_put_back_failure("There's no world folder Shared. Nothing was put back.")
        uploaded = self.session(self.noel, self.noel_saves)
        self.assertIsNone(uploaded.upload_problem())
        self.assertTrue(uploaded.start(resume_own=True).acquired)
        self.assertIn("never created", uploaded.finish().message)
        claim = self.world.read_own_claim(self.noel.player_id)
        self.assertFalse(claim.is_active)
        self.assertEqual(claim.put_back_failure, "")

    def test_a_first_session_played_as_a_steam_cloud_world_still_fails(self, _find):
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        self.find_cloud_worlds.return_value = ["a cloud world called Shared"]  # created in the game by mistake
        with self.assertRaises(SaveError) as caught:
            noel.finish()
        self.assertIn("Steam cloud world", str(caught.exception))
        self.assertTrue(self.world.read_own_claim(self.noel.player_id).put_back_failed)

    def make_noel_stuck(self):
        """Noel plays, takes a snapshot, and his put-back fails."""
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        noel.finish()
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        write_world_files(self.noel_saves, b"noel's newest", save_number=2)
        take_snapshot(self.world, self.profile, self.noel_saves, self.noel, noel.current_manifest, None,
                      self.clock.sleep, self.clock)
        for path in (self.noel_saves / "Shared").iterdir():
            path.unlink()
        with self.assertRaises(SaveError):
            noel.finish()

    def test_forced_override_needs_the_world_name(self, _find):
        self.make_noel_stuck()
        chris = self.session(self.chris, self.chris_saves)
        self.assertEqual([claim.player_name for claim in chris.failed_put_back_claims()], ["Noel"])
        with self.assertRaises(SessionError):
            chris.force_take_over("shared world")
        self.assertIsNone(self.world.read_own_claim(self.chris.player_id))
        self.assertFalse(self.world.kept_backups_folder.exists())
        self.assertEqual(read_overrides(self.world), [])

    def test_forced_override_keeps_backups_logs_and_takes_the_world(self, _find):
        self.make_noel_stuck()
        chris = self.session(self.chris, self.chris_saves)
        result, kept = chris.force_take_over(" Shared World ")
        self.assertTrue(result.acquired)
        (stuck, folder), = kept
        self.assertEqual(stuck.player_name, "Noel")
        # Noel's last snapshot and the save version his claim recorded are kept.
        self.assertEqual(world_data(folder / "snapshot")[0], b"data " + b"noel's newest" * 100)
        self.assertEqual(world_data(folder / "save")[0], b"data " + b"v1" * 100)
        entry, = read_overrides(self.world)
        self.assertEqual((entry["by_player_name"], entry["stuck_player_name"]), ("Chris", "Noel"))
        self.assertEqual(entry["kept_backup_folder"], folder.name)
        self.assertEqual(world_data(self.chris_saves)[0], b"data " + b"v1" * 100)

        write_world_files(self.chris_saves, b"chris played", save_number=3)
        self.assertEqual(chris.finish().manifest.generation, 2)
        # Kept backups are never pruned with the normal ones.
        for version in range(6):
            chris = self.session(self.chris, self.chris_saves)
            chris.start()
            write_world_files(self.chris_saves, f"more {version}".encode(), save_number=10 + version)
            chris.finish()
        self.assertEqual(len(list_backups(self.world)), 5)
        self.assertTrue((folder / "snapshot").is_dir())
        # Noel can play again; nothing blocks the others now.
        self.assertIsNone(check_can_start_session(self.world, self.chris, self.provider))
        noel = self.session(self.noel, self.noel_saves)
        self.assertTrue(noel.start().acquired)
        noel.finish()

    def test_forced_override_with_nothing_stuck(self, _find):
        with self.assertRaises(SessionError):
            self.session(self.chris, self.chris_saves).force_take_over("Shared World")

    def test_cloud_only_world_is_caught_before_claiming(self, _find):
        self.find_cloud_worlds.return_value = [self.root / "steam" / "remote" / "worlds" / "Shared"]
        with self.assertRaises(SessionError) as caught:
            self.session(self.noel, self.noel_saves).start()
        self.assertIn("cloud", str(caught.exception))
        self.assertIsNone(self.world.read_own_claim(self.noel.player_id))

    def test_cloud_world_beside_a_local_one_only_warns(self, _find):
        self.find_cloud_worlds.return_value = [self.root / "steam" / "remote" / "worlds" / "Shared"]
        write_world_files(self.noel_saves, b"v1")
        notes = []
        noel = self.session(self.noel, self.noel_saves)
        noel.report = notes.append
        self.assertTrue(noel.start().acquired)
        self.assertTrue(any("pick the local one" in note for note in notes))
        noel.finish()

    def test_first_session_is_told_to_create_a_local_world(self, _find):
        notes = self.session(self.noel, self.noel_saves).check_world_location()
        self.assertTrue(any("local world" in note and "first session" in note for note in notes))

    def test_different_world_loading_releases_the_shared_world(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        watcher = FakeLogWatcher(["Shared"], [], ["My Own World"])
        self.assertFalse(noel.check_during_play(watcher))
        write_world_files(self.noel_saves, b"played", save_number=2)
        self.assertFalse(noel.check_during_play(watcher))
        self.assertTrue(noel.check_during_play(watcher))
        self.assertEqual(noel.released_during_play.manifest.generation, 1)
        self.assertEqual(noel.released_during_play_reason, f"{noel.profile.display_name} loaded a different world.")
        self.assertFalse(self.world.read_own_claim(self.noel.player_id).is_active)
        self.assertEqual(world_data(self.world.save_folder)[0], b"data " + b"played" * 100)
        self.assertIs(noel.finish(), noel.released_during_play)

    def test_leaving_the_shared_world_keeps_it_and_stamps_the_claim(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        # A close before the shared world loaded (e.g. the game's own menu) is ignored.
        watcher = FakeLogWatcher([CLOSED], ["Shared"], [CLOSED])
        self.assertFalse(noel.check_during_play(watcher))
        self.assertFalse(self.world.read_own_claim(self.noel.player_id).left_world)
        self.assertFalse(noel.check_during_play(watcher))
        self.assertFalse(noel.check_during_play(watcher))
        claim = self.world.read_own_claim(self.noel.player_id)
        self.assertTrue(claim.is_active)
        self.assertTrue(claim.left_world)
        # Heartbeats go on, so the claim never looks stale.
        noel.tick()
        self.assertTrue(self.world.read_own_claim(self.noel.player_id).left_world)

        # Others are told, with how long ago (from Noel's own clock).
        stored = self.world.read_own_claim(self.noel.player_id)
        twenty_minutes_later = replace(stored, written_at_local_clock=(
            datetime.fromisoformat(stored.left_world_at_local_clock) + timedelta(minutes=20)).isoformat())
        self.assertEqual(describe_time_away(twenty_minutes_later),
                         "left the world in the game about 20 minutes ago")
        problem = check_can_start_session(self.world, self.chris, self.provider)
        self.assertIs(problem.outcome, LockOutcome.HELD_BY_OTHER)
        self.assertIn("Noel has the world, but left the world in the game", problem.message)

        # Rejoining clears it; a second close stamps again; putting back clears it.
        self.assertFalse(noel.check_during_play(FakeLogWatcher(["Shared"])))
        self.assertFalse(self.world.read_own_claim(self.noel.player_id).left_world)
        self.assertIn("already has the world", check_can_start_session(self.world, self.chris, self.provider).message)
        self.assertFalse(noel.check_during_play(FakeLogWatcher([CLOSED])))
        self.assertTrue(self.world.read_own_claim(self.noel.player_id).left_world)
        noel.finish()
        claim = self.world.read_own_claim(self.noel.player_id)
        self.assertFalse(claim.is_active)
        self.assertFalse(claim.left_world)
        self.assertEqual(claim.left_world_at_local_clock, "")

    def test_closing_then_loading_another_world_still_releases(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        self.assertTrue(noel.check_during_play(FakeLogWatcher(["Shared", CLOSED, "My Own World"])))
        self.assertFalse(self.world.read_own_claim(self.noel.player_id).is_active)

    def test_release_request_releases_the_shared_world(self, _find):
        write_world_files(self.noel_saves, b"v1")
        noel = self.session(self.noel, self.noel_saves)
        noel.start()
        self.assertFalse(noel.check_during_play(None))
        request = release_request_path(self.world)
        request.parent.mkdir(parents=True, exist_ok=True)
        request.write_text("release")
        self.assertTrue(noel.check_during_play(None))
        self.assertFalse(request.exists())
        self.assertFalse(self.world.read_own_claim(self.noel.player_id).is_active)

    def test_import_an_existing_world(self, _find):
        write_world_files(self.noel_saves, b"noel's old world")
        result = self.session(self.noel, self.noel_saves).import_local_world()
        self.assertEqual(result.manifest.generation, 1)
        self.assertEqual(world_data(self.world.save_folder)[0], b"data " + b"noel's old world" * 100)
        self.assertFalse(self.world.read_own_claim(self.noel.player_id).is_active)
        self.assertFalse((self.noel_saves / "Shared").exists())  # moved out of the game's folder
        write_world_files(self.chris_saves, b"chris's world")
        with self.assertRaises(SessionError):
            self.session(self.chris, self.chris_saves).import_local_world()

    def test_import_names_the_local_worlds_when_the_name_is_wrong(self, _find):
        write_world_files(self.noel_saves, b"x")
        (self.noel_saves / "Shared").rename(self.noel_saves / "Home Base")
        with self.assertRaises(SessionError) as caught:
            self.session(self.noel, self.noel_saves).import_local_world()
        self.assertIn("Home Base", str(caught.exception))
        self.assertIsNone(self.world.read_own_claim(self.noel.player_id))


class GameLogWatcherTests(unittest.TestCase):
    PATTERN = load_profile("valheim").world_loaded_pattern

    def setUp(self):
        self.temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_folder.cleanup)
        root = Path(self.temporary_folder.name)
        self.log = root / "Player.log"
        self.previous = root / "Player-prev.log"
        self.log.write_text("12/24/2026 08:00:00: ZNet.LoadWorld: Old (Old), save number 4\n")
        self.watcher = GameLogWatcher(self.log, self.previous, self.PATTERN)
        self.watcher.start()

    def append(self, text):
        with open(self.log, "a", encoding="utf-8") as file:
            file.write(text)

    def test_skips_the_old_log_and_reads_new_lines(self):
        self.assertEqual(self.watcher.loaded_worlds(), [])
        self.append("09:00:00: Loading main scene\n09:00:06: ZNet.LoadWorld: Big (World) (Big (World)), "
                    "save number 0\n")
        self.assertEqual(self.watcher.loaded_worlds(), ["Big (World)"])
        self.assertEqual(self.watcher.loaded_worlds(), [])

    def test_waits_for_a_whole_line(self):
        self.append("09:00:06: ZNet.LoadWorld: Sha")
        self.assertEqual(self.watcher.loaded_worlds(), [])
        self.append("red (Shared), save number 2\r\n")
        self.assertEqual(self.watcher.loaded_worlds(), ["Shared"])

    def test_starts_over_when_the_game_replaces_the_log(self):
        self.log.replace(self.previous)
        self.log.write_text("ZNet.LoadWorld: New (New), save number 1\n" + "x" * 500 + "\n")
        self.assertEqual(self.watcher.loaded_worlds(), ["New"])

    def test_starts_over_when_the_log_shrinks(self):
        self.log.write_text("ZNet.LoadWorld: A (A), save number 1\n")
        self.assertEqual(self.watcher.loaded_worlds(), ["A"])

    def test_world_events_include_the_world_closing(self):
        profile = load_profile("valheim")
        watcher = GameLogWatcher.for_profile(profile)
        watcher.log_file, watcher.previous_log_file = self.log, self.previous
        watcher.start()
        # The lines Valheim 1.0 wrote when a player logged out to the main menu.
        self.append("12/24/2026 13:02:04: ZNet.LoadWorld: Shared (Shared), save number 3\n"
                    "12/24/2026 13:05:18: Shutting down\n"
                    "12/24/2026 13:05:19: ZNet Shutdown\r\n"
                    "12/24/2026 13:05:19: World save (5/5) done. Total time [313ms]\n"
                    "12/24/2026 13:05:20: ZNet OnDestroy\n")
        self.assertEqual(watcher.world_events(), [WorldEvent(WORLD_LOADED, "Shared"), WorldEvent(WORLD_CLOSED)])
        # Without a world_closed pattern, closing isn't reported.
        self.append("12/24/2026 13:06:00: ZNet Shutdown\n")
        self.assertEqual(self.watcher.world_events(), [WorldEvent(WORLD_LOADED, "Shared")])


class WaitForGameExitTests(unittest.TestCase):
    def test_while_running_can_stop_the_wait(self):
        calls = []

        def while_running():
            calls.append(1)
            return len(calls) == 2

        with mock.patch("worldtorch.game.find_game_processes", return_value=["game"]), \
                mock.patch("worldtorch.game.psutil.wait_procs", return_value=([], ["game"])):
            self.assertFalse(wait_for_game_exit(load_profile("valheim"), while_running, 1, sleep=lambda s: None))
        self.assertEqual(len(calls), 2)

    def test_returns_true_when_the_game_exits(self):
        with mock.patch("worldtorch.game.find_game_processes", return_value=[]):
            self.assertTrue(wait_for_game_exit(load_profile("valheim"), lambda: None, 1, sleep=lambda s: None))


class SaveTimeTests(unittest.TestCase):
    """Players are shown when a save was put back, not its version number."""

    def test_the_save_time_reads_as_a_day_and_a_clock_time(self):
        from worldtorch.save_manifest import describe_saved_at
        now = datetime(2026, 12, 28, 21, 0).astimezone()

        def saved(local_time):
            return SaveManifest(3, (), saved_at_utc=local_time.astimezone().isoformat())

        self.assertEqual(describe_saved_at(saved(datetime(2026, 12, 28, 14, 5)), now), "today at 14:05")
        self.assertEqual(describe_saved_at(saved(datetime(2026, 12, 27, 21, 40)), now), "yesterday at 21:40")
        self.assertEqual(describe_saved_at(saved(datetime(2026, 12, 24, 18, 2)), now), "on 24 Dec at 18:02")
        self.assertEqual(describe_saved_at(saved(datetime(2025, 11, 3, 9, 30)), now), "on 3 Nov 2025 at 09:30")
        self.assertIsNone(describe_saved_at(SaveManifest(3, ()), now))  # put back before times were recorded
        self.assertIsNone(describe_saved_at(None, now))
        self.assertIsNone(describe_saved_at(SaveManifest(3, (), saved_at_utc="not a time"), now))

    def test_the_save_time_is_optional_in_a_claim(self):
        files = (SavedFile("Shared/_main.2.db2", 10, "0" * 64),)
        timed = SaveManifest(4, files, saved_at_utc="2026-12-28T20:40:00+00:00", saved_by_player_name="Noel")
        self.assertEqual(SaveManifest.from_json_data(timed.to_json_data()), timed)
        older = SaveManifest(4, files)  # written by a version before save times and names
        self.assertNotIn("saved_at_utc", older.to_json_data())
        self.assertNotIn("saved_by_player_name", older.to_json_data())
        self.assertEqual(SaveManifest.from_json_data({"generation": 4, "files": [
            {"name": "Shared/_main.2.db2", "size_bytes": 10, "sha256": "0" * 64}]}), older)


if __name__ == "__main__":
    unittest.main()
