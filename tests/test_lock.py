"""Tests for claims and the claim sequence, using a stand-in storage provider.

Run from the repo folder:  python -m unittest discover tests
"""

import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from worldtorch.activity_log import world_log_path
from worldtorch.app_config import APP_HOME_ENVIRONMENT_VARIABLE
from worldtorch.claims import (
    Claim, ClaimKind, ClaimObserver, ClaimState, STALE_AFTER_SECONDS, write_claim,
)
from worldtorch.identity import Identity
from worldtorch.lock import (
    LockOutcome, LockTimings, acquire_session, clear_maintenance, set_maintenance,
)
from worldtorch.storage import FileSyncState, ProviderStatus
from worldtorch.storage.onedrive import OneDriveProvider
from worldtorch.world import create_world

FAST = LockTimings(upload_timeout_seconds=5, settle_seconds=0, poll_interval_seconds=1)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeProvider(OneDriveProvider):
    """OneDrive's conflicted-copy naming, with sync state under test control."""

    display_name = "FakeDrive"

    def __init__(self):
        self.status = ProviderStatus.READY
        self.never_syncs = False

    def file_sync_state(self, path):
        if not Path(path).exists():
            return FileSyncState.MISSING
        return FileSyncState.NOT_SYNCED if self.never_syncs else FileSyncState.SYNCED

    def provider_status(self, folder):
        return self.status


def make_identity(name):
    return Identity(uuid.uuid4().hex, name)


def other_claim(identity, kind=ClaimKind.SESSION, state=ClaimState.ACTIVE, heartbeat_count=0, note=""):
    return Claim(identity.player_id, identity.player_name, kind, state, note=note, heartbeat_count=heartbeat_count)


class ClaimSequenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary_folder = tempfile.TemporaryDirectory()
        # The app log goes in the app's home folder: keep it in the test folder.
        environment = mock.patch.dict(os.environ, {
            APP_HOME_ENVIRONMENT_VARIABLE: str(Path(self.temporary_folder.name) / "app_home")})
        environment.start()
        self.addCleanup(environment.stop)
        self.world = create_world(Path(self.temporary_folder.name) / "world", "Test World", "valheim")
        self.provider = FakeProvider()
        self.clock = FakeClock()
        self.noel = make_identity("Noel")
        self.chris = make_identity("Chris")

    def tearDown(self):
        self.temporary_folder.cleanup()

    def acquire(self, identity, **options):
        options.setdefault("timings", FAST)
        return acquire_session(
            self.world, identity, self.provider, sleep=self.clock.sleep, clock=self.clock, **options
        )

    def put_claim(self, claim):
        write_claim(self.world.claim_path(claim.player_id, claim.kind), claim)

    # --- Taking the world ---

    def test_empty_world_is_acquired(self):
        result = self.acquire(self.noel)
        self.assertEqual(result.outcome, LockOutcome.ACQUIRED)
        stored = self.world.read_own_claim(self.noel.player_id)
        self.assertTrue(stored.is_active)
        self.assertEqual(stored.player_name, "Noel")

    def test_other_players_session_blocks(self):
        self.put_claim(other_claim(self.chris))
        result = self.acquire(self.noel)
        self.assertEqual(result.outcome, LockOutcome.HELD_BY_OTHER)
        self.assertIn("Chris", result.message)
        self.assertIsNone(self.world.read_own_claim(self.noel.player_id))

    def test_released_claim_does_not_block(self):
        self.put_claim(other_claim(self.chris, state=ClaimState.RELEASED))
        self.assertTrue(self.acquire(self.noel).acquired)

    def test_other_players_maintenance_blocks(self):
        self.put_claim(other_claim(self.chris, kind=ClaimKind.MAINTENANCE, note="testing mods"))
        result = self.acquire(self.noel)
        self.assertEqual(result.outcome, LockOutcome.IN_MAINTENANCE)
        self.assertIn("testing mods", result.message)

    def test_own_maintenance_does_not_block_own_session(self):
        set_maintenance(self.world, self.noel, self.provider, "testing", FAST, self.clock.sleep, self.clock)
        self.assertTrue(self.acquire(self.noel).acquired)
        maintenance = self.world.read_own_claim(self.noel.player_id, ClaimKind.MAINTENANCE)
        self.assertTrue(maintenance.is_active, "starting a session must not clear maintenance")

    def test_own_unclosed_session_needs_resume(self):
        self.put_claim(other_claim(self.noel, heartbeat_count=7))
        self.assertEqual(self.acquire(self.noel).outcome, LockOutcome.OWN_SESSION_UNCLOSED)
        result = self.acquire(self.noel, resume_own=True)
        self.assertTrue(result.acquired)
        self.assertEqual(result.lock.claim.heartbeat_count, 8)

    def test_paused_provider_blocks(self):
        self.provider.status = ProviderStatus.PAUSED
        result = self.acquire(self.noel)
        self.assertEqual(result.outcome, LockOutcome.PROVIDER_NOT_READY)
        self.assertIsNone(self.world.read_own_claim(self.noel.player_id))

    def test_unconfirmed_upload_withdraws_claim(self):
        self.provider.never_syncs = True
        result = self.acquire(self.noel)
        self.assertEqual(result.outcome, LockOutcome.UPLOAD_NOT_CONFIRMED)
        self.assertEqual(self.world.read_own_claim(self.noel.player_id).state, ClaimState.RELEASED)

    def test_competing_claim_during_settle_withdraws_claim(self):
        def chris_claims_meanwhile(seconds):
            self.clock.sleep(seconds)
            if seconds == 15:
                self.put_claim(other_claim(self.chris))

        result = acquire_session(
            self.world, self.noel, self.provider,
            timings=LockTimings(upload_timeout_seconds=5, settle_seconds=15, poll_interval_seconds=1),
            sleep=chris_claims_meanwhile, clock=self.clock,
        )
        self.assertEqual(result.outcome, LockOutcome.CONTESTED)
        self.assertIn("Chris", result.message)
        self.assertEqual(self.world.read_own_claim(self.noel.player_id).state, ClaimState.RELEASED)

    def test_conflicted_copy_blocks(self):
        self.put_claim(other_claim(self.chris, state=ClaimState.RELEASED))
        (self.world.claims_folder / f"{self.chris.player_id}-DESKTOP-ABC123.json").write_text("{}")
        result = self.acquire(self.noel)
        self.assertEqual(result.outcome, LockOutcome.CONFLICTED_COPIES)
        self.assertEqual(len(result.conflicted_copies), 1)

    def test_unreadable_claim_blocks(self):
        self.world.claim_path(self.chris.player_id).write_text('{"player_id": ')
        self.assertEqual(self.acquire(self.noel).outcome, LockOutcome.UNREADABLE_CLAIMS)

    # --- Taking over a stale session ---

    def test_take_over_stale_session(self):
        stale = other_claim(self.chris, heartbeat_count=4)
        self.put_claim(stale)
        result = self.acquire(self.noel, take_over=[stale])
        self.assertTrue(result.acquired)
        self.assertEqual(result.lock.claim.superseded_claims[0].player_id, self.chris.player_id)

        # A third player now sees Noel holding the world, not Chris.
        carter = make_identity("Carter")
        blocked = self.acquire(carter)
        self.assertEqual(blocked.outcome, LockOutcome.HELD_BY_OTHER)
        self.assertEqual([claim.player_name for claim in blocked.blocking_claims], ["Noel"])

        # If Chris's app was alive after all and heartbeats, Noel sees a competitor.
        self.put_claim(other_claim(self.chris, heartbeat_count=5))
        report = result.lock.heartbeat()
        self.assertEqual([claim.player_name for claim in report.competing_claims], ["Chris"])

    def test_take_over_survives_release_and_next_session(self):
        """Found on real OneDrive: a fresh claim dropped the take-over record,
        which brought the crashed claim back to life."""
        stale = other_claim(self.chris, heartbeat_count=2)
        self.put_claim(stale)
        lock = self.acquire(self.noel, take_over=[stale]).lock
        lock.release()

        again = self.acquire(self.noel)  # fresh session, no take_over given
        self.assertTrue(again.acquired)
        self.assertIn(self.chris.player_id, [item.player_id for item in again.lock.claim.superseded_claims])
        again.lock.release()

        carter = make_identity("Carter")
        self.assertTrue(self.acquire(carter).acquired, "the crashed claim must stay dead")

    def test_crashed_player_returns_after_take_over(self):
        stale = other_claim(self.chris, heartbeat_count=2)
        self.put_claim(stale)
        self.acquire(self.noel, take_over=[stale]).lock.release()
        result = self.acquire(self.chris)
        self.assertTrue(result.acquired, "a taken-over session isn't Chris's unclosed session any more")

    # --- Holding and releasing ---

    def test_heartbeat_and_release(self):
        lock = self.acquire(self.noel).lock
        report = lock.heartbeat()
        self.assertTrue(report.all_clear)
        self.assertEqual(self.world.read_own_claim(self.noel.player_id).heartbeat_count, 1)
        self.assertTrue(lock.release())
        stored = self.world.read_own_claim(self.noel.player_id)
        self.assertEqual(stored.state, ClaimState.RELEASED)
        self.assertTrue(self.acquire(self.chris).acquired)

    def test_heartbeat_reports_lagging_upload(self):
        lock = self.acquire(self.noel).lock
        self.provider.never_syncs = True
        self.assertTrue(lock.heartbeat().connection_lagging)

    def test_maintenance_set_mid_session_is_not_a_competitor(self):
        lock = self.acquire(self.noel).lock
        self.put_claim(other_claim(self.chris, kind=ClaimKind.MAINTENANCE))
        self.assertEqual(lock.heartbeat().competing_claims, [])

    def test_clear_maintenance(self):
        set_maintenance(self.world, self.chris, self.provider, "back tonight", FAST, self.clock.sleep, self.clock)
        clear_maintenance(self.world, self.chris, self.provider, FAST, self.clock.sleep, self.clock)
        self.assertTrue(self.acquire(self.noel).acquired)

    def set_maintenance(self, identity, note="testing", timings=FAST, sleep=None):
        return set_maintenance(self.world, identity, self.provider, note, timings, sleep or self.clock.sleep,
                               self.clock)

    def test_maintenance_goes_in_the_world_log(self):
        self.assertTrue(self.set_maintenance(self.chris, "back tonight").uploaded)
        clear_maintenance(self.world, self.chris, self.provider, FAST, self.clock.sleep, self.clock)
        lines = world_log_path(self.world).read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].endswith("  Chris  Put the world in maintenance (\"back tonight\")."))
        self.assertTrue(lines[1].endswith("  Chris  Took the world out of maintenance."))

    def assert_maintenance_blocked(self, result, setter, says):
        self.assertTrue(result.blocked)
        self.assertFalse(result.uploaded)
        self.assertIn(says, result.message)
        maintenance = self.world.read_own_claim(setter.player_id, ClaimKind.MAINTENANCE)
        self.assertTrue(maintenance is None or not maintenance.is_active)
        self.assertFalse(world_log_path(self.world).exists())

    def test_maintenance_cant_be_set_while_someone_holds_the_world(self):
        self.put_claim(other_claim(self.chris))
        result = self.set_maintenance(self.noel)
        self.assert_maintenance_blocked(result, self.noel, "Chris has the world")
        self.assertEqual([claim.player_name for claim in result.active_sessions], ["Chris"])

    def test_maintenance_cant_be_set_over_own_unclosed_session_or_another_players_maintenance(self):
        self.put_claim(other_claim(self.noel))
        self.assert_maintenance_blocked(self.set_maintenance(self.noel), self.noel, "Put it back first")
        self.put_claim(other_claim(self.noel, state=ClaimState.RELEASED))
        self.put_claim(other_claim(self.chris, kind=ClaimKind.MAINTENANCE, note="mods"))
        self.assert_maintenance_blocked(self.set_maintenance(self.noel), self.noel, "Chris (\"mods\") has the world")

    def test_maintenance_backs_off_if_someone_claims_at_the_same_moment(self):
        settling = LockTimings(upload_timeout_seconds=5, settle_seconds=15, poll_interval_seconds=1)

        def chris_claims_during_the_settle(seconds):
            if seconds == settling.settle_seconds:
                self.put_claim(other_claim(self.chris))
            self.clock.sleep(seconds)

        result = self.set_maintenance(self.noel, timings=settling, sleep=chris_claims_during_the_settle)
        self.assert_maintenance_blocked(result, self.noel, "at the same moment")


class ClaimObserverTests(unittest.TestCase):
    def test_stale_only_after_watching_long_enough(self):
        chris = make_identity("Chris")
        observer = ClaimObserver()
        claim = other_claim(chris, heartbeat_count=3)
        observer.observe([claim], now=0)
        self.assertFalse(observer.is_stale(claim, now=STALE_AFTER_SECONDS - 1))
        self.assertTrue(observer.is_stale(claim, now=STALE_AFTER_SECONDS))

    def test_heartbeat_resets_staleness(self):
        chris = make_identity("Chris")
        observer = ClaimObserver()
        observer.observe([other_claim(chris, heartbeat_count=3)], now=0)
        newer = other_claim(chris, heartbeat_count=4)
        observer.observe([newer], now=150)
        self.assertFalse(observer.is_stale(newer, now=STALE_AFTER_SECONDS + 10))

    def test_maintenance_never_stale(self):
        chris = make_identity("Chris")
        observer = ClaimObserver()
        claim = other_claim(chris, kind=ClaimKind.MAINTENANCE)
        observer.observe([claim], now=0)
        self.assertFalse(observer.is_stale(claim, now=10_000))


class ConflictedCopyNamingTests(unittest.TestCase):
    def test_onedrive_conflicted_copy_names(self):
        player_id = uuid.uuid4().hex
        expected = [f"{player_id}.json", f"{player_id}.maintenance.json"]
        names = [
            f"{player_id}.json",                         # the real claim
            f"{player_id}.maintenance.json",             # the real maintenance claim
            f"{player_id}-DESKTOP-ABC123.json",          # conflicted copy
            f"{player_id}.maintenance-GAMING-PC-2.json", # conflicted copy, numbered
            f".{player_id}.json.tmp",                    # our own temp file
        ]
        with tempfile.TemporaryDirectory() as folder:
            for name in names:
                (Path(folder) / name).write_text("{}")
            found = FakeProvider().find_conflicted_copies(Path(folder), expected)
        self.assertEqual(
            sorted(path.name for path in found),
            sorted([f"{player_id}-DESKTOP-ABC123.json", f"{player_id}.maintenance-GAMING-PC-2.json"]),
        )


if __name__ == "__main__":
    unittest.main()
