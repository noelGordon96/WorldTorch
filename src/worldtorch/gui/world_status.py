"""What the window shows for each shared world: who has it and what this
player can do about it. Plain Python, no Qt, so it can be tested alone.

The status is read from the claims and the sync client, the same checks the
claim sequence makes (check_can_start_session). A stopped session is only
recognised after watching the other player's claim not change for the
stale time (a ClaimObserver per world, fed on every refresh), as in
'play --take-over'.
"""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from ..claims import STALE_AFTER_SECONDS, ClaimKind, ClaimObserver, describe_time_away, is_superseded
from ..game_install import find_game_executable, find_steam_artwork
from ..lock import LockOutcome, check_can_start_session
from ..profiles import ProfileError, load_profile
from ..save_manifest import describe_saved_at
from ..saves import latest_save_manifest
from ..storage import get_provider
from ..world import open_world


class WorldState(Enum):
    FREE = "free"                      # nobody has it: Play
    HELD_BY_OTHER = "held"             # another player is hosting: Join host
    STOPPED = "stopped"                # another player's session stopped heartbeating: Take over
    OWN_SESSION_UNCLOSED = "unclosed"  # this player's last session never closed: Resume or Put back
    OWN_PUT_BACK_FAILED = "own failed" # this player's put-back failed: Put back once fixed
    PUT_BACK_FAILED = "failed"         # another player's put-back failed: they must fix it
    IN_MAINTENANCE = "maintenance"     # another player put it in maintenance
    PROBLEM = "problem"                # sync client, conflicted copies, unreadable claims...
    UNAVAILABLE = "unavailable"        # the folder can't be opened


# Actions the window can offer.
PLAY = "play"
JOIN_HOST = "join host"
TAKE_OVER = "take over"
RESUME = "resume"
PUT_BACK = "put back"
CLEAR_MAINTENANCE = "clear maintenance"
SET_MAINTENANCE = "set maintenance"


@dataclass
class WorldStatus:
    folder: Path
    state: WorldState
    title: str                 # the world's name (or the folder's, if it can't be opened)
    summary: str               # one line for the list
    details: str = ""          # a longer explanation for the details panel
    actions: tuple = ()
    world: object = None       # the World, when it opened
    profile: object = None     # its GameProfile
    host_names: tuple = ()     # players hosting it now (for joining)
    stopped_claims: list = field(default_factory=list)  # stale claims to take over
    own_maintenance: bool = False
    save_version: int | None = None  # the latest save's generation (for the app; players see saved_at)
    saved_at: str | None = None  # when the latest save was put back, as describe_saved_at says it, if recorded
    saved_by: str = ""  # the player who put the latest save back, if recorded
    game_executable: Path | None = None  # the game's exe on this PC, for its icon
    game_artwork: object = None  # Steam's cached pictures of the game on this PC (SteamArtwork), or None
    duplicate_folders: tuple = ()  # every folder holding a copy of this world, if there's more than one


def combine_duplicate_copies(statuses):
    """One status per world: copies of the same world (the same world ID in
    more than one folder, say a copied folder or a move that didn't finish)
    are shown once, as a problem with no actions, listing every copy.
    Playing one copy wouldn't stop someone else playing another, so neither
    can be played until only one is left. The statuses keep their order; the
    world takes the place of its first copy."""
    copies = {}
    for status in statuses:
        if status.world is not None:
            copies.setdefault(status.world.world_id, []).append(status)
    combined, done = [], set()
    for status in statuses:
        world_id = status.world.world_id if status.world is not None else None
        same = copies.get(world_id, [status])
        if len(same) == 1:
            combined.append(status)
        elif world_id not in done:
            done.add(world_id)
            combined.append(_duplicate_status(same))
    return combined


def _duplicate_status(copies):
    first = copies[0]
    lines = []
    for copy in copies:
        if copy.save_version is None:
            saved = "no save recorded on this PC"
        else:
            saved = f"saved {copy.saved_at}" if copy.saved_at else "save time not recorded"
        lines.append(f"  {copy.folder} ({saved})")
    return WorldStatus(
        first.folder, WorldState.PROBLEM, first.title, f"There are {len(copies)} copies of this world.",
        details=("The same world is in more than one folder:\n" + "\n".join(lines) + "\nPlaying one copy wouldn't "
                 "stop someone else playing another, so it can't be played until only one is left. Keep the copy "
                 "with the newest save, and move the others out of the groups' shared folders (or delete them)."),
        world=first.world, profile=first.profile,
        game_executable=first.game_executable, game_artwork=first.game_artwork,
        duplicate_folders=tuple(copy.folder for copy in copies))


class WorldStatusReader:
    """Reads worlds' statuses, remembering each world's claims between reads
    to tell when another player's session has stopped. Each game's exe and
    Steam artwork are looked up once (find_executable, find_artwork) and
    remembered."""

    def __init__(self, stale_after_seconds=STALE_AFTER_SECONDS, find_executable=find_game_executable,
                 find_artwork=find_steam_artwork):
        self.stale_after_seconds = stale_after_seconds
        self._observers = {}  # folder (lowercase) -> ClaimObserver
        self._find_executable = find_executable
        self._executables = {}  # profile name -> exe path or None
        self._find_artwork = find_artwork
        self._artwork = {}  # profile name -> SteamArtwork or None

    @staticmethod
    def _look_up_once(cache, find, profile):
        if profile.profile_name not in cache:
            try:
                cache[profile.profile_name] = find(profile)
            except OSError:
                cache[profile.profile_name] = None
        return cache[profile.profile_name]

    def _game_executable(self, profile):
        return self._look_up_once(self._executables, self._find_executable, profile)

    def _game_artwork(self, profile):
        return self._look_up_once(self._artwork, self._find_artwork, profile)

    def read(self, folder, identity, now, provider_for=get_provider):
        folder = Path(folder)
        try:
            world = open_world(folder)
            profile = load_profile(world.game_profile)
            provider = provider_for(world.storage_provider)
        except (OSError, ValueError, ProfileError) as error:
            return WorldStatus(folder, WorldState.UNAVAILABLE, folder.name, "Can't open this world folder.",
                               details=str(error))
        try:
            return self._read_open_world(world, profile, provider, identity, now)
        except OSError as error:
            return WorldStatus(folder, WorldState.UNAVAILABLE, world.world_name, "Can't read this world folder.",
                               details=str(error), world=world, profile=profile)

    def _read_open_world(self, world, profile, provider, identity, now):
        status = WorldStatus(world.folder, WorldState.FREE, world.world_name, "", world=world, profile=profile,
                             game_executable=self._game_executable(profile),
                             game_artwork=self._game_artwork(profile))
        snapshot = world.read_claims()
        session_claims = [claim for claim in snapshot.claims if claim.kind is ClaimKind.SESSION]
        observer = self._observers.setdefault(str(world.folder).lower(), ClaimObserver())
        observer.observe(session_claims, now)
        latest = latest_save_manifest(snapshot.claims)
        status.save_version = latest.generation if latest is not None else None
        status.saved_at = describe_saved_at(latest)
        status.saved_by = latest.saved_by_player_name if latest is not None else ""
        own_maintenance = next((claim for claim in snapshot.claims
                                if claim.kind is ClaimKind.MAINTENANCE and claim.player_id == identity.player_id
                                and claim.is_active), None)
        status.own_maintenance = own_maintenance is not None
        maintenance_action = CLEAR_MAINTENANCE if status.own_maintenance else SET_MAINTENANCE
        # While someone holds the world, maintenance can't be set (lock.set_maintenance), only cleared.
        held_maintenance_actions = (CLEAR_MAINTENANCE,) if status.own_maintenance else ()

        problem = check_can_start_session(world, identity, provider)
        if problem is None:
            status.state = WorldState.FREE
            status.summary = "Free to play." + _saved_text(status)
            if status.own_maintenance:
                status.summary = f"You put it in maintenance (\"{own_maintenance.note}\")." + _saved_text(status)
            status.details = ("Nobody has the world. Play takes it, copies the latest save into "
                              f"{profile.display_name} and starts the game.")
            if status.save_version is None:
                status.details += " It has no save yet: the first player creates the world in the game."
            status.actions = (PLAY, maintenance_action)
            return status

        status.details = problem.message
        outcome = problem.outcome
        if outcome is LockOutcome.HELD_BY_OTHER:
            hosts = problem.blocking_claims
            stopped = [claim for claim in hosts
                       if observer.is_stale(claim, now, stale_after=self.stale_after_seconds)
                       and not is_superseded(claim, snapshot.claims)]
            status.host_names = tuple(claim.player_name for claim in hosts)
            if stopped:
                status.state = WorldState.STOPPED
                status.stopped_claims = stopped
                names = ", ".join(claim.player_name for claim in stopped)
                minutes = round(self.stale_after_seconds / 60)
                status.summary = f"{names}'s session seems to have stopped."
                status.details = (f"{names}'s claim hasn't changed for over {minutes} minutes, so their game or "
                                  "PC probably crashed. You can take over: you get the latest save (or their last "
                                  "snapshot), and they're told when they come back.")
                status.actions = (TAKE_OVER,) + held_maintenance_actions
                return status
            status.state = WorldState.HELD_BY_OTHER
            away = [claim for claim in hosts if claim.left_world]
            if away:
                status.summary = f"{away[0].player_name} has it, but {describe_time_away(away[0])}."
            else:
                status.summary = f"{', '.join(status.host_names)} is playing."
            status.details += (" Join host starts the game without taking the world, so you can join their "
                               "session. They need to have started the world as a server.")
            status.actions = (JOIN_HOST,) + held_maintenance_actions
            return status
        if outcome is LockOutcome.OWN_SESSION_UNCLOSED:
            failed = any(claim.put_back_failed for claim in problem.blocking_claims)
            if failed:
                status.state = WorldState.OWN_PUT_BACK_FAILED
                status.summary = "Putting the world back failed on this PC."
                status.details = problem.message.replace("run upload", "use Put back")
                status.actions = (PUT_BACK,)
            else:
                status.state = WorldState.OWN_SESSION_UNCLOSED
                status.summary = "Your last session never closed."
                status.details = ("Your last session never closed (crash, Alt+F4 or power cut), so the world is "
                                  "still yours. Resume plays on from the files on this PC. Put back uploads them "
                                  "without starting the game.")
                status.actions = (RESUME, PUT_BACK)
            return status
        if outcome is LockOutcome.PUT_BACK_FAILED:
            status.state = WorldState.PUT_BACK_FAILED
            names = ", ".join(claim.player_name for claim in problem.blocking_claims)
            status.summary = f"Putting the world back failed on {names}'s PC."
            status.host_names = tuple(claim.player_name for claim in problem.blocking_claims)
            status.details = problem.message.replace("run upload", "use Put back in their launcher")
            return status
        if outcome is LockOutcome.IN_MAINTENANCE:
            status.state = WorldState.IN_MAINTENANCE
            status.summary = "In maintenance."
            status.actions = (maintenance_action,) if status.own_maintenance else ()
            return status
        status.state = WorldState.PROBLEM
        status.summary = problem.message.split(". ")[0].rstrip(".") + "."
        return status


def _saved_text(status):
    """When the latest save was put back, and by whom, for the summary: " Saved today at 12:19 by Noel."
    (nothing if the time wasn't recorded; without the name if that wasn't)."""
    if status.save_version is None:
        return " No save yet."
    if not status.saved_at:
        return ""
    return f" Saved {status.saved_at}" + (f" by {status.saved_by}." if status.saved_by else ".")
