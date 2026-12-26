"""Claim files: who has the world.

Each player writes only their own claim file, named by player ID, in the
world's claims folder. Nobody ever edits another player's file, so the sync
service never has to merge two versions of one file.

Claims carry no times that other PCs compare against their own clocks (PC
clocks can be minutes apart). Liveness is judged by whether a claim's
heartbeat count keeps changing, measured on the reader's own clock; see
ClaimObserver. How long ago a player left the world in the game is worked
out from two times on that player's own clock (see seconds_since_leaving_world).

Every claim written records the app version that wrote it (app_version), so
the updater can hold an update back while a friend on an older version is
playing (see updater.find_older_version_sessions).
"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum

from . import __version__
from .identity import PLAYER_ID_PATTERN
from .json_files import read_json, write_json_atomically
from .save_manifest import SaveManifest

CLAIM_FORMAT_VERSION = 1

# A session claim's heartbeat is touched about this often during play.
HEARTBEAT_INTERVAL_SECONDS = 60
# A session claim that hasn't changed for this long, as watched by the reader,
# is treated as stale (crash, Alt+F4, power cut). Allows for sync delays.
STALE_AFTER_SECONDS = HEARTBEAT_INTERVAL_SECONDS * 3


class ClaimKind(str, Enum):
    SESSION = "session"          # someone is playing; heartbeats while active
    MAINTENANCE = "maintenance"  # world is closed with a note; no heartbeat


class ClaimState(str, Enum):
    ACTIVE = "active"
    RELEASED = "released"


@dataclass(frozen=True)
class SupersededClaim:
    """A stale claim another player took over: which one, at which heartbeat.

    The stale claim counts as superseded only while it still shows this
    heartbeat count. If its owner comes back and it changes, it's live again.
    """

    player_id: str
    heartbeat_count: int


@dataclass(frozen=True)
class Claim:
    player_id: str
    player_name: str
    kind: ClaimKind
    state: ClaimState
    note: str = ""
    heartbeat_count: int = 0
    superseded_claims: tuple[SupersededClaim, ...] = field(default_factory=tuple)
    # The newest world save this player knows of: the one they copied in or
    # put back. The highest generation across all claims is the latest save.
    save_manifest: SaveManifest | None = None
    # For people reading the file. Never compared across PCs.
    written_at_local_clock: str = ""
    # Set when putting the world back failed: why, for the other players. The
    # claim stays active (the newest files are still on this player's PC),
    # and it's never judged stale, so nobody takes over and loses them.
    put_back_failure: str = ""
    # Set when the game's log showed this player leaving the shared world
    # (say, logging out to the main menu) with the game still open: when, on
    # this player's clock. They keep the world (they may be back in a minute);
    # it's cleared when they load it again.
    left_world_at_local_clock: str = ""
    # The app version that last wrote this claim, as read from the file ("" for
    # a claim written before versions were recorded). Writing always stamps
    # this app's own version.
    app_version: str = ""

    @property
    def is_active(self):
        return self.state is ClaimState.ACTIVE

    @property
    def put_back_failed(self):
        return self.is_active and bool(self.put_back_failure)

    @property
    def left_world(self):
        return self.is_active and bool(self.left_world_at_local_clock)

    def seconds_since_leaving_world(self):
        """How long before this claim was last written its player left the
        world, or None. Both times are from the player's own clock, so other
        PCs' clocks don't matter; the claim itself is up to about a heartbeat
        old, so this can run a minute or so behind."""
        if not self.left_world:
            return None
        try:
            left = datetime.fromisoformat(self.left_world_at_local_clock)
            written = datetime.fromisoformat(self.written_at_local_clock)
            return max(0.0, (written - left).total_seconds())
        except (TypeError, ValueError):
            return None

    def with_next_heartbeat(self):
        return replace(self, heartbeat_count=self.heartbeat_count + 1)

    def released(self):
        return replace(self, state=ClaimState.RELEASED, heartbeat_count=self.heartbeat_count + 1,
                       put_back_failure="", left_world_at_local_clock="")

    def to_json_data(self):
        return {
            "format_version": CLAIM_FORMAT_VERSION,
            "player_id": self.player_id,
            "player_name": self.player_name,
            "kind": self.kind.value,
            "state": self.state.value,
            "note": self.note,
            "heartbeat_count": self.heartbeat_count,
            "superseded_claims": [
                {"player_id": item.player_id, "heartbeat_count": item.heartbeat_count}
                for item in self.superseded_claims
            ],
            "save_manifest": self.save_manifest.to_json_data() if self.save_manifest else None,
            "written_at_local_clock": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "put_back_failure": self.put_back_failure,
            "left_world_at_local_clock": self.left_world_at_local_clock,
            "app_version": __version__,
        }

    @classmethod
    def from_json_data(cls, data):
        player_id = data["player_id"]
        if not PLAYER_ID_PATTERN.match(player_id):
            raise ValueError(f"invalid player ID {player_id!r}")
        return cls(
            player_id=player_id,
            player_name=str(data["player_name"]),
            kind=ClaimKind(data["kind"]),
            state=ClaimState(data["state"]),
            note=str(data.get("note", "")),
            heartbeat_count=int(data.get("heartbeat_count", 0)),
            superseded_claims=tuple(
                SupersededClaim(item["player_id"], int(item["heartbeat_count"]))
                for item in data.get("superseded_claims", [])
            ),
            save_manifest=(
                SaveManifest.from_json_data(data["save_manifest"]) if data.get("save_manifest") else None
            ),
            written_at_local_clock=str(data.get("written_at_local_clock", "")),
            put_back_failure=str(data.get("put_back_failure") or ""),
            left_world_at_local_clock=str(data.get("left_world_at_local_clock") or ""),
            app_version=str(data.get("app_version") or ""),
        )


def describe_time_away(claim):
    """Words like 'left the world in the game about 20 minutes ago', or an
    empty string if the claim's player hasn't left it."""
    seconds = claim.seconds_since_leaving_world()
    if seconds is None:
        return ""
    minutes = round(seconds / 60)
    if minutes < 1:
        return "left the world in the game less than a minute ago"
    if minutes < 90:
        return f"left the world in the game about {minutes} minute{'s' if minutes != 1 else ''} ago"
    return f"left the world in the game about {round(minutes / 60)} hours ago"


# Each player has up to two claim files: a session claim and a maintenance
# claim. They're separate so a player can put the world in maintenance and
# still start a test session without overwriting the maintenance note.
_FILE_SUFFIX_BY_KIND = {
    ClaimKind.SESSION: ".json",
    ClaimKind.MAINTENANCE: ".maintenance.json",
}


def claim_file_name(player_id, kind=ClaimKind.SESSION):
    return player_id + _FILE_SUFFIX_BY_KIND[kind]


def is_claim_file_name(file_name):
    for suffix in _FILE_SUFFIX_BY_KIND.values():
        if file_name.endswith(suffix) and PLAYER_ID_PATTERN.match(file_name[: -len(suffix)]):
            return True
    return False


def write_claim(path, claim):
    write_json_atomically(path, claim.to_json_data())


def read_claim(path):
    """Read one claim file. Raises ValueError if it's unreadable or invalid,
    which can happen briefly while the sync service is still downloading it."""
    try:
        data = read_json(path)
        claim = Claim.from_json_data(data)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"{path.name}: {error}") from error
    if claim_file_name(claim.player_id, claim.kind) != path.name:
        raise ValueError(f"{path.name}: holds a {claim.kind.value} claim for {claim.player_id}, which doesn't match its name")
    return claim


def superseded_claim_keys(claims):
    """Every (player_id, heartbeat_count) some claim says it took over."""
    return {
        (item.player_id, item.heartbeat_count)
        for claim in claims
        for item in claim.superseded_claims
    }


def is_superseded(claim, all_claims):
    return (claim.player_id, claim.heartbeat_count) in superseded_claim_keys(all_claims)


class ClaimObserver:
    """Tracks how long each claim has gone unchanged, on this PC's clock."""

    def __init__(self):
        self._last_seen = {}  # player_id -> (state, heartbeat_count, first_seen_at)

    def observe(self, claims, now):
        for claim in claims:
            fingerprint = (claim.state, claim.heartbeat_count)
            previous = self._last_seen.get(claim.player_id)
            if previous is None or previous[:2] != fingerprint:
                self._last_seen[claim.player_id] = (*fingerprint, now)

    def unchanged_for(self, player_id, now):
        """Seconds the claim has gone unchanged since first observed, or None."""
        previous = self._last_seen.get(player_id)
        if previous is None:
            return None
        return now - previous[2]

    def is_stale(self, claim, now, stale_after=STALE_AFTER_SECONDS):
        """True if an active session claim has stopped heartbeating.

        Needs to have watched the claim for at least stale_after seconds; a
        claim first seen recently can't be judged yet and isn't stale.
        A claim whose put-back failed is never stale: it stopped on purpose,
        and the newest world is still on that player's PC.
        """
        if not claim.is_active or claim.kind is not ClaimKind.SESSION or claim.put_back_failed:
            return False
        unchanged = self.unchanged_for(claim.player_id, now)
        return unchanged is not None and unchanged >= stale_after
