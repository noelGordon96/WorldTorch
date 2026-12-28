"""The claim sequence: taking, holding and releasing the world.

Taking the world (acquire_session):
  1. The sync client must be running and not paused.
  2. No conflicted copies, no unreadable claims, nobody else holding the world,
     and no maintenance claim from another player.
  3. Write this player's session claim.
  4. Wait until the claim reads SYNCED. That proves this PC is online and the
     claim reached the cloud (the client's own status can't prove that).
  5. Wait a settle period so claims other players wrote at the same moment
     can arrive, then check step 2 again. Anyone who sees a competing claim
     backs off: both players may back off and retry, but two can't both hold.

Holding it (SessionLock.heartbeat, about once a minute):
  bump this claim's heartbeat count and look for competing claims, conflicted
  copies, a lost connection, or someone having taken over this claim. Leaving
  the world in the game without closing it keeps the claim, stamped with when
  (SessionLock.record_left_world), so others see how long ago that was.

Releasing it (SessionLock.release): mark the claim released and wait for that
to upload, so the next player sees the world is free.
"""

import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from .activity_log import log_line, log_world_event
from .claims import (
    Claim, ClaimKind, ClaimState, SupersededClaim, describe_time_away, is_superseded,
)
from .storage import FileSyncState, ProviderStatus


@dataclass(frozen=True)
class LockTimings:
    upload_timeout_seconds: float = 120.0
    settle_seconds: float = 15.0
    poll_interval_seconds: float = 1.0


class LockOutcome(Enum):
    ACQUIRED = "acquired"
    NOT_IN_PROVIDER = "world folder isn't in the storage provider's folder"
    PROVIDER_NOT_READY = "sync client is paused or not running"
    CONFLICTED_COPIES = "conflicted copies found"
    UNREADABLE_CLAIMS = "some claim files can't be read yet"
    HELD_BY_OTHER = "another player has the world"
    PUT_BACK_FAILED = "another player's put-back failed"
    IN_MAINTENANCE = "world is in maintenance"
    OWN_SESSION_UNCLOSED = "this player's last session never closed"
    UPLOAD_NOT_CONFIRMED = "claim didn't reach the cloud in time"
    CONTESTED = "another player claimed at the same time"


@dataclass
class LockResult:
    outcome: LockOutcome
    message: str
    blocking_claims: list[Claim] = field(default_factory=list)
    conflicted_copies: list[Path] = field(default_factory=list)
    unreadable_files: list[str] = field(default_factory=list)
    lock: "SessionLock | None" = None

    @property
    def acquired(self):
        return self.outcome is LockOutcome.ACQUIRED


@dataclass
class HeartbeatReport:
    connection_lagging: bool = False  # the previous heartbeat hasn't uploaded
    competing_claims: list[Claim] = field(default_factory=list)
    conflicted_copies: list[Path] = field(default_factory=list)
    unreadable_files: list[str] = field(default_factory=list)
    taken_over_by: list[Claim] = field(default_factory=list)

    @property
    def all_clear(self):
        return not (
            self.connection_lagging or self.competing_claims or self.conflicted_copies
            or self.unreadable_files or self.taken_over_by
        )


# --- Checks --------------------------------------------------------------------


def find_conflicted_copies(world, provider):
    conflicted = provider.find_conflicted_copies(world.claims_folder, world.expected_claim_file_names())
    conflicted += provider.find_conflicted_copies(world.folder, [world.settings_path.name])
    return conflicted


def _check_provider(world, provider):
    status = provider.provider_status(world.folder)
    if status is ProviderStatus.OUTSIDE_PROVIDER:
        return LockResult(
            LockOutcome.NOT_IN_PROVIDER,
            f"{world.folder} isn't inside a {provider.display_name} folder.",
        )
    if status in (ProviderStatus.PAUSED, ProviderStatus.NOT_RUNNING):
        return LockResult(
            LockOutcome.PROVIDER_NOT_READY,
            f"{provider.display_name} is {status.value}. Resume it, then try again.",
        )
    return None


def _live_claims(claims, superseding):
    """Active claims nobody has taken over (including the ones in superseding)."""
    taken_over = {(item.player_id, item.heartbeat_count) for item in superseding}
    return [
        claim for claim in claims
        if claim.is_active
        and not is_superseded(claim, claims)
        and (claim.player_id, claim.heartbeat_count) not in taken_over
    ]


def _blocking_claims(claims, identity, superseding, allow_own_unclosed):
    """Return (outcome, claims) for whatever stops this player starting a session."""
    active = _live_claims(claims, superseding)
    others_maintenance = [
        claim for claim in active
        if claim.kind is ClaimKind.MAINTENANCE and claim.player_id != identity.player_id
    ]
    if others_maintenance:
        return LockOutcome.IN_MAINTENANCE, others_maintenance
    others_sessions = [
        claim for claim in active
        if claim.kind is ClaimKind.SESSION and claim.player_id != identity.player_id
    ]
    failed = [claim for claim in others_sessions if claim.put_back_failed]
    if failed:
        return LockOutcome.PUT_BACK_FAILED, failed
    if others_sessions:
        return LockOutcome.HELD_BY_OTHER, others_sessions
    own_session = [
        claim for claim in active
        if claim.kind is ClaimKind.SESSION and claim.player_id == identity.player_id
    ]
    if own_session and not allow_own_unclosed:
        return LockOutcome.OWN_SESSION_UNCLOSED, own_session
    return None, []


def _describe_claims(claims):
    parts = []
    for claim in claims:
        text = claim.player_name
        if claim.note:
            text += f' ("{claim.note}")'
        parts.append(text)
    return ", ".join(parts)


def check_can_start_session(world, identity, provider, superseding=(), allow_own_unclosed=False):
    """Return a LockResult saying why a session can't start, or None if it can."""
    problem = _check_provider(world, provider)
    if problem:
        return problem
    conflicted = find_conflicted_copies(world, provider)
    if conflicted:
        return LockResult(
            LockOutcome.CONFLICTED_COPIES,
            "The cloud service made conflicting copies. Nobody's world uploads "
            "until the players decide which copy to keep.",
            conflicted_copies=conflicted,
        )
    snapshot = world.read_claims()
    if snapshot.unreadable_files:
        return LockResult(
            LockOutcome.UNREADABLE_CLAIMS,
            "Some claim files can't be read yet (possibly still downloading). Try again shortly.",
            unreadable_files=snapshot.unreadable_files,
        )
    outcome, claims = _blocking_claims(snapshot.claims, identity, superseding, allow_own_unclosed)
    if outcome is LockOutcome.IN_MAINTENANCE:
        return LockResult(outcome, f"The world is in maintenance: {_describe_claims(claims)}.", blocking_claims=claims)
    if outcome is LockOutcome.HELD_BY_OTHER:
        if any(claim.left_world for claim in claims):
            details = " ".join(
                f"{claim.player_name} has the world, but {describe_time_away(claim)}." if claim.left_world
                else f"{_describe_claims([claim])} has the world."
                for claim in claims
            )
            message = (f"{details} They keep it in case they're coming back. Ask them to rejoin it so you can join "
                       "their session, or to close the game so the world is put back.")
        else:
            message = f"{_describe_claims(claims)} already has the world. Contact them to join their session."
        return LockResult(outcome, message, blocking_claims=claims)
    if outcome is LockOutcome.PUT_BACK_FAILED:
        names = _describe_claims(claims)
        reasons = " ".join(f"{claim.player_name}: {claim.put_back_failure}" for claim in claims)
        return LockResult(
            outcome,
            f"Putting the world back failed on {names}'s PC, so the newest world is still there. "
            f"{names} needs to fix the problem and run upload. ({reasons})",
            blocking_claims=claims,
        )
    if outcome is LockOutcome.OWN_SESSION_UNCLOSED:
        failed = [claim for claim in claims if claim.put_back_failed]
        if failed:
            message = (f"Putting the world back failed last time: {failed[0].put_back_failure} "
                       "Fix that, then run upload to put the world back.")
        else:
            message = ("Your last session never closed (crash, Alt+F4 or power cut). "
                       "Resume it to continue from where it stopped.")
        return LockResult(outcome, message, blocking_claims=claims)
    return None


# --- Sequence ----------------------------------------------------------------------


def _wait_until_synced(provider, path, timings, sleep, clock):
    deadline = clock() + timings.upload_timeout_seconds
    while True:
        if provider.file_sync_state(path) is FileSyncState.SYNCED:
            return True
        if clock() >= deadline:
            return False
        sleep(timings.poll_interval_seconds)


def _read_previous_own_claim(world, player_id, kind):
    try:
        return world.read_own_claim(player_id, kind)
    except ValueError:
        return None


def _next_heartbeat_count(world, player_id, kind):
    """Continue the previous count so watchers always see the claim change."""
    previous = _read_previous_own_claim(world, player_id, kind)
    return previous.heartbeat_count + 1 if previous else 0


def _take_overs_still_in_force(previous_own_claim, claims):
    """Take-overs recorded in this player's previous claim that still apply.

    A taken-over claim stays dead only while some claim lists it, so a new
    claim must carry the entry forward, or the crashed claim comes back to
    life. Entries are dropped once that player returns (their claim changes)
    or their claim is gone.
    """
    if previous_own_claim is None:
        return ()
    current = {(claim.player_id, claim.heartbeat_count) for claim in claims if claim.is_active}
    return tuple(
        item for item in previous_own_claim.superseded_claims
        if (item.player_id, item.heartbeat_count) in current
    )


def acquire_session(world, identity, provider, take_over=(), resume_own=False,
                    timings=LockTimings(), sleep=time.sleep, clock=time.monotonic):
    """Run the claim sequence. Returns a LockResult; on success .lock holds it.

    take_over: stale session claims (as seen by a ClaimObserver), or claims
        whose put-back failed (a forced override), to take over.
        Each is recorded in this claim as superseded at its current heartbeat.
    resume_own: continue this player's own unclosed session.
    """
    superseding = tuple(SupersededClaim(claim.player_id, claim.heartbeat_count) for claim in take_over)
    problem = check_can_start_session(world, identity, provider, superseding, allow_own_unclosed=resume_own)
    if problem:
        return problem

    previous_own_claim = _read_previous_own_claim(world, identity.player_id, ClaimKind.SESSION)
    carried_forward = _take_overs_still_in_force(previous_own_claim, world.read_claims().claims)
    claim = Claim(
        player_id=identity.player_id,
        player_name=identity.player_name,
        kind=ClaimKind.SESSION,
        state=ClaimState.ACTIVE,
        heartbeat_count=previous_own_claim.heartbeat_count + 1 if previous_own_claim else 0,
        superseded_claims=tuple(dict.fromkeys(carried_forward + superseding)),
        # Keep the record of the last save this player put back: their claim may
        # be the only one that knows the latest generation.
        save_manifest=previous_own_claim.save_manifest if previous_own_claim else None,
    )
    superseding = claim.superseded_claims
    world.write_own_claim(claim)
    lock = SessionLock(world, identity, provider, claim, timings, sleep, clock)
    claim_path = world.claim_path(identity.player_id)

    if not _wait_until_synced(provider, claim_path, timings, sleep, clock):
        lock.release(wait_for_upload=False)
        return LockResult(
            LockOutcome.UPLOAD_NOT_CONFIRMED,
            f"Your claim didn't reach {provider.display_name} within "
            f"{timings.upload_timeout_seconds:.0f} seconds. Check this PC is online, then try again.",
        )

    sleep(timings.settle_seconds)

    problem = check_can_start_session(world, identity, provider, superseding, allow_own_unclosed=True)
    if problem:
        lock.release(wait_for_upload=True)
        if problem.outcome in (LockOutcome.HELD_BY_OTHER, LockOutcome.IN_MAINTENANCE):
            problem.outcome = LockOutcome.CONTESTED
            problem.message = (
                f"{_describe_claims(problem.blocking_claims)} claimed the world at the same "
                "moment. Your claim was withdrawn; check with them, then try again."
            )
        return problem
    stored = world.read_own_claim(identity.player_id)
    if stored is None or (stored.state, stored.heartbeat_count) != (claim.state, claim.heartbeat_count):
        lock.release(wait_for_upload=True)
        return LockResult(LockOutcome.CONTESTED, "Your claim file changed unexpectedly. Try again.")

    return LockResult(LockOutcome.ACQUIRED, "You have the world.", lock=lock)


class SessionLock:
    """A held session claim."""

    def __init__(self, world, identity, provider, claim, timings, sleep, clock):
        self.world = world
        self.identity = identity
        self.provider = provider
        self.claim = claim
        self.timings = timings
        self._sleep = sleep
        self._clock = clock

    @property
    def claim_path(self):
        return self.world.claim_path(self.identity.player_id)

    def heartbeat(self):
        report = HeartbeatReport()
        report.connection_lagging = (
            self.provider.file_sync_state(self.claim_path) is not FileSyncState.SYNCED
        )
        self.claim = self.claim.with_next_heartbeat()
        self.world.write_own_claim(self.claim)

        snapshot = self.world.read_claims()
        report.unreadable_files = snapshot.unreadable_files
        report.conflicted_copies = find_conflicted_copies(self.world, self.provider)
        report.taken_over_by = [
            claim for claim in snapshot.claims
            if claim.player_id != self.identity.player_id
            and any(item.player_id == self.identity.player_id for item in claim.superseded_claims)
            and claim.is_active
        ]
        # A maintenance claim set mid-session isn't a competitor: it only stops
        # new sessions. Another live session is.
        report.competing_claims = [
            claim for claim in _live_claims(snapshot.claims, self.claim.superseded_claims)
            if claim.kind is ClaimKind.SESSION and claim.player_id != self.identity.player_id
        ]
        return report

    def record_save_manifest(self, manifest):
        """Record in the claim which world save this session has (copied in or
        put back), so other players can tell when their copy is the latest."""
        self.claim = replace(self.claim.with_next_heartbeat(), save_manifest=manifest)
        self.world.write_own_claim(self.claim)

    def record_put_back_failure(self, message):
        """Write into the claim, straight away, that putting the world back
        failed and why. The claim stays active, so other players are told the
        newest world is still on this PC instead of seeing a crashed session."""
        self.claim = replace(self.claim.with_next_heartbeat(), put_back_failure=str(message) or "unknown error")
        self.world.write_own_claim(self.claim)

    def record_left_world(self):
        """Write into the claim that this player left the shared world in the
        game (the game's log said so) at this PC's current time. The claim
        stays active and keeps heartbeating, so the world stays theirs: a
        short break, such as logging out to change world settings, doesn't
        release it. Other players are told how long ago they left."""
        stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        self.claim = replace(self.claim.with_next_heartbeat(), left_world_at_local_clock=stamp)
        self.world.write_own_claim(self.claim)

    def record_back_in_world(self):
        """Clear the left-the-world time: the player loaded the shared world again."""
        self.claim = replace(self.claim.with_next_heartbeat(), left_world_at_local_clock="")
        self.world.write_own_claim(self.claim)

    def release(self, wait_for_upload=True):
        """Mark the claim released. Returns True once the release has uploaded
        (or immediately if wait_for_upload is False)."""
        self.claim = self.claim.released()
        self.world.write_own_claim(self.claim)
        if not wait_for_upload:
            return True
        return _wait_until_synced(self.provider, self.claim_path, self.timings, self._sleep, self._clock)


# --- Maintenance ---------------------------------------------------------------------


@dataclass
class MaintenanceResult:
    uploaded: bool
    message: str
    active_sessions: list[Claim] = field(default_factory=list)  # sessions holding the world, if that blocked it
    blocked: bool = False  # someone holds the world, so maintenance wasn't set


def _maintenance_blockers(world, identity):
    """Whoever holds the world, so maintenance can't be set now: every live
    session claim (this player's own unclosed one too) and other players'
    maintenance. Returns (claims, message), or ([], None) if it's free."""
    snapshot = world.read_claims()
    if snapshot.unreadable_files:
        return [], "Some claim files can't be read yet (possibly still downloading). Try again shortly."
    claims = [claim for claim in _live_claims(snapshot.claims, ())
              if claim.kind is ClaimKind.SESSION or claim.player_id != identity.player_id]
    if not claims:
        return [], None
    names = _describe_claims(claims)
    if all(claim.player_id == identity.player_id for claim in claims):
        return claims, ("Your last session never closed, so you still have the world. Put it back first, then "
                        "put it in maintenance.")
    return claims, (f"{names} has the world, so it can't be put in maintenance now. Try again once it's put "
                    "back.")


def set_maintenance(world, identity, provider, note, timings=LockTimings(),
                    sleep=time.sleep, clock=time.monotonic):
    """Put the world in maintenance with a note. Any player can do this,
    but only while nobody holds the world: whoever sets it holds the world
    for that moment, so there's one writer to its world log at a time
    (activity_log.py), where it's noted.

    Like taking the world, it checks again after timings.settle_seconds, in
    case someone claimed it at the same moment; then it backs off (the
    other player backs off too, as with two sessions).
    """
    problem = _check_provider(world, provider)
    if problem:
        return MaintenanceResult(False, problem.message)
    blockers, message = _maintenance_blockers(world, identity)
    if message:
        return MaintenanceResult(False, message, [claim for claim in blockers if claim.kind is ClaimKind.SESSION],
                                 blocked=True)
    claim = Claim(
        player_id=identity.player_id,
        player_name=identity.player_name,
        kind=ClaimKind.MAINTENANCE,
        state=ClaimState.ACTIVE,
        note=note.strip(),
        heartbeat_count=_next_heartbeat_count(world, identity.player_id, ClaimKind.MAINTENANCE),
    )
    world.write_own_claim(claim)
    uploaded = _wait_until_synced(
        provider, world.claim_path(identity.player_id, ClaimKind.MAINTENANCE), timings, sleep, clock
    )
    if not uploaded:
        # Others can't see it yet, so it doesn't hold the world: noted in this player's own logs only.
        message = "Maintenance is set on this PC but hasn't reached the cloud yet. Check this PC is online."
        log_line(f"Put the world in maintenance (\"{claim.note}\"), but it hasn't reached the cloud yet.", world,
                 identity)
        return MaintenanceResult(False, message)
    sleep(timings.settle_seconds)  # let claims written at the same moment arrive
    blockers, message = _maintenance_blockers(world, identity)
    if message:
        world.write_own_claim(claim.released())
        return MaintenanceResult(False, f"Someone claimed the world at the same moment. {message}",
                                 [item for item in blockers if item.kind is ClaimKind.SESSION], blocked=True)
    log_world_event(world, identity, f"Put the world in maintenance (\"{claim.note}\").")
    return MaintenanceResult(True, "The world is in maintenance.")


def clear_maintenance(world, identity, provider, timings=LockTimings(),
                      sleep=time.sleep, clock=time.monotonic):
    """Take the world out of maintenance. Noted in the world log first,
    while this player still holds the world (activity_log.py)."""
    claim = world.read_own_claim(identity.player_id, ClaimKind.MAINTENANCE)
    if claim is None or not claim.is_active:
        return MaintenanceResult(True, "You don't have the world in maintenance.")
    log_world_event(world, identity, "Took the world out of maintenance.")
    world.write_own_claim(claim.released())
    uploaded = _wait_until_synced(
        provider, world.claim_path(identity.player_id, ClaimKind.MAINTENANCE), timings, sleep, clock
    )
    message = "Maintenance cleared." if uploaded else (
        "Maintenance is cleared on this PC but that hasn't reached the cloud yet."
    )
    return MaintenanceResult(uploaded, message)
