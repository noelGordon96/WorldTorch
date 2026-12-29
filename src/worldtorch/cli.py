"""Command-line tool for the core, for testing before the window exists.

Run (after pip install -e . in the repo folder):  python -m worldtorch --help
"""

import argparse
import sys
import time
from pathlib import Path

from . import __version__
from .app_config import game_save_folder, set_game_save_folder
from .claims import (
    HEARTBEAT_INTERVAL_SECONDS, STALE_AFTER_SECONDS, ClaimKind, ClaimObserver, describe_time_away, is_superseded,
)
from .identity import (
    APP_HOME_ENVIRONMENT_VARIABLE, create_identity, identity_for_world, identity_path, load_identity, rename_player,
)
from .lock import LockOutcome, clear_maintenance, find_conflicted_copies, set_maintenance
from .overrides import read_overrides
from .player_world_settings import release_request_path
from .profiles import available_profiles, load_profile
from .save_manifest import describe_saved_at
from .saves import SaveError, latest_save_manifest, list_backups, read_snapshot
from .session import PlaySession, SessionError, SessionTimings
from .storage import ProviderStatus, get_provider
from .world import create_world, open_world


class CommandError(Exception):
    """A problem to show the user, without a traceback."""


def _require_identity():
    identity = load_identity()
    if identity is None:
        raise CommandError('No player identity yet. Run:  identity create "Your Name"')
    return identity


def _open(folder):
    world = open_world(folder)
    return world, get_provider(world.storage_provider)


def _print_claims_table(world, provider, snapshot, observer=None, now=None):
    if not snapshot.claims:
        print("  No claims.")
    for claim in snapshot.claims:
        path = world.claim_path(claim.player_id, claim.kind)
        line = (
            f"  {claim.player_name:<20} {claim.kind.value:<11} {claim.state.value:<8} "
            f"heartbeat {claim.heartbeat_count:<5} file {provider.file_sync_state(path).value}"
        )
        if claim.put_back_failed and is_superseded(claim, snapshot.claims):
            line += "  PUT-BACK FAILED, OVERRIDDEN by another player (see OVERRIDE below)"
        elif claim.put_back_failed:
            line += f"  PUT-BACK FAILED (the newest world is still on their PC): {claim.put_back_failure}"
        elif claim.is_active and is_superseded(claim, snapshot.claims):
            line += "  TAKEN OVER (session crashed; another player took the world)"
        elif observer is not None:
            unchanged = observer.unchanged_for(claim.player_id, now)
            if claim.is_active and claim.kind is ClaimKind.SESSION and unchanged is not None:
                line += f", unchanged {unchanged:.0f}s"
                if observer.is_stale(claim, now):
                    line += "  STALE"
        if claim.left_world and not claim.put_back_failed and not is_superseded(claim, snapshot.claims):
            line += f"  (still holds it, but {describe_time_away(claim)})"
        if claim.note:
            line += f'  note: "{claim.note}"'
        print(line)
    for problem in snapshot.unreadable_files:
        print(f"  UNREADABLE: {problem}")


# --- Commands --------------------------------------------------------------------------


def command_identity(arguments):
    if arguments.action == "create":
        identity = create_identity(arguments.name)
        print(f"Created player {identity.player_name} ({identity.player_id}).")
    elif arguments.action == "rename":
        identity = rename_player(arguments.name)
        print(f"Renamed to {identity.player_name}.")
    else:
        identity = load_identity()
        if identity is None:
            print(f"No identity yet ({identity_path()}).")
            return 1
        print(f"{identity.player_name} ({identity.player_id})")
        print(f"Stored in {identity_path()}")
    return 0


def command_world_create(arguments):
    profile = load_profile(arguments.game)  # refuse a profile that doesn't validate
    if arguments.save_folder and not arguments.import_world:
        raise CommandError("--save-folder only goes with --import.")
    if arguments.import_world:
        _require_identity()
        save_folder = Path(arguments.save_folder) if arguments.save_folder else game_save_folder(profile)
        if save_folder is None or not save_folder.is_dir():
            shown = save_folder or profile.expanded_default_save_folder()
            raise CommandError(f"{shown} doesn't exist. Give the game's save folder with --save-folder PATH.")
    world = create_world(arguments.folder, arguments.name, arguments.game, arguments.provider,
                         game_world_name=arguments.game_world_name)
    print(f"Created world {world.world_name!r} ({world.game_profile}, in-game name "
          f"{world.game_world_name!r}) in {world.folder}.")
    if not arguments.import_world:
        return 0
    set_game_save_folder(profile.profile_name, save_folder)
    print(f"This PC's save folder for {profile.display_name}: {save_folder}")
    try:
        return _import_world(world.folder)
    except (SaveError, SessionError, CommandError) as error:
        raise CommandError(f"{error}\nThe shared world was created, but nothing was imported. Once that's "
                           f"fixed, run:  world import \"{world.folder}\"") from error


def _import_world(folder):
    identity, world, provider, session = _prepare_session(argparse.Namespace(folder=folder))
    print(f"Importing \"{world.game_world_name}\" from {session.save_folder} "
          "(claiming the world takes about 20 seconds)...")
    result = session.import_local_world()
    print(result.message)
    print("Other players can now play it with 'play'.")
    return 0


def command_world_import(arguments):
    """Put this PC's existing world into a shared world that has no save yet."""
    return _import_world(arguments.folder)


def command_game_save_folder(arguments):
    """Show or set where a game saves on this PC, for every world of that game."""
    profile = load_profile(arguments.game)
    if arguments.use_default:
        set_game_save_folder(profile.profile_name, profile.expanded_default_save_folder())
    elif arguments.set:
        set_game_save_folder(profile.profile_name, arguments.set)
    folder = game_save_folder(profile)
    if folder is None:
        print(f"This PC doesn't know where {profile.display_name} saves yet.")
        print(f"It usually saves in: {profile.expanded_default_save_folder()} (not there on this PC)")
        print("Start the game once so it creates that folder, or give another with --set PATH.")
        return 1
    print(f"{profile.display_name} saves in {folder} on this PC (for every {profile.display_name} world).")
    return 0


def command_status(arguments):
    world, provider = _open(arguments.folder)
    print(f"World: {world.world_name} ({world.game_profile}) at {world.folder}")
    status = provider.provider_status(world.folder)
    status_text = status.value
    if status is ProviderStatus.UNKNOWN and hasattr(provider, "raw_provider_status"):
        status_text += f" (client reports {provider.raw_provider_status(world.folder)})"
    print(f"{provider.display_name}: {status_text}")
    conflicted = find_conflicted_copies(world, provider)
    for path in conflicted:
        print(f"CONFLICTED COPY: {path.name}")

    if not arguments.watch:
        snapshot = world.read_claims()
        _print_claims_table(world, provider, snapshot)
        _print_save_summary(world, snapshot)
        return 0

    observer = ClaimObserver()
    print(f"Watching for {arguments.watch:.0f}s. A session claim unchanged for "
          f"{STALE_AFTER_SECONDS}s is STALE. Ctrl+C to stop.")
    started = time.monotonic()
    try:
        while True:
            now = time.monotonic()
            snapshot = world.read_claims()
            observer.observe(snapshot.claims, now)
            print(time.strftime("%H:%M:%S"))
            _print_claims_table(world, provider, snapshot, observer, now)
            if now - started >= arguments.watch:
                return 0
            time.sleep(min(15, arguments.watch))
    except KeyboardInterrupt:
        return 0


def _find_stale_claims(world, identity, seconds):
    """Watch other players' active session claims for `seconds`; return the stale ones."""
    observer = ClaimObserver()
    deadline = time.monotonic() + seconds
    print(f"Watching other players' claims for {seconds:.0f}s to see which have stopped...")
    while True:
        now = time.monotonic()
        claims = [
            claim for claim in world.read_claims().claims
            if claim.player_id != identity.player_id
        ]
        observer.observe(claims, now)
        if now >= deadline:
            return [claim for claim in claims if observer.is_stale(claim, now, stale_after=seconds)]
        time.sleep(5)


def _print_save_summary(world, snapshot):
    latest = latest_save_manifest(snapshot.claims)
    if latest is None:
        print("Save: none put back yet.")
    else:
        holders = [claim.player_name for claim in snapshot.claims
                   if claim.save_manifest is not None and claim.save_manifest.generation == latest.generation]
        # The version stays as a detail: the backup folders listed below are named by it.
        saved_at = describe_saved_at(latest)
        print(f"Save: put back {saved_at or 'at a time not recorded'} (version {latest.generation}, recorded by "
              f"{', '.join(holders)})")
    backups = list_backups(world)
    if backups:
        print(f"Backups: {len(backups)} (" + ", ".join(folder.name for folder, _info in backups) + ")")
    for entry in read_overrides(world)[-3:]:
        print(f"OVERRIDE: {entry.get('by_player_name')} overrode {entry.get('stuck_player_name')}'s failed "
              f"put-back ({entry.get('overridden_at_local_clock')}); kept: {entry.get('kept_backup_folder')}")


def _print_heartbeat_report(lock, report):
    status = "all clear" if report.all_clear else "PROBLEMS"
    print(f"{time.strftime('%H:%M:%S')} heartbeat {lock.claim.heartbeat_count}: {status}")
    if report.connection_lagging:
        print("  The last heartbeat hasn't uploaded yet. This PC may be offline.")
    for claim in report.competing_claims:
        print(f"  COMPETING SESSION: {claim.player_name}")
    for claim in report.taken_over_by:
        print(f"  TAKEN OVER BY: {claim.player_name} (they judged this session stale)")
    for path in report.conflicted_copies:
        print(f"  CONFLICTED COPY: {path.name}")
    for problem in report.unreadable_files:
        print(f"  unreadable: {problem}")


def _prepare_session(arguments):
    world, provider = _open(arguments.folder)
    identity = identity_for_world(_require_identity(), world.folder)  # the group's own name for the player, if set
    profile = load_profile(world.game_profile)
    save_folder = game_save_folder(profile)
    if save_folder is None:
        raise CommandError(f"Set where {profile.display_name} saves on this PC first:  game save-folder "
                           f"{profile.profile_name} --set PATH")
    timings = SessionTimings(
        heartbeat_seconds=getattr(arguments, "heartbeat_seconds", HEARTBEAT_INTERVAL_SECONDS),
        snapshot_interval_seconds=getattr(arguments, "snapshot_seconds", SessionTimings.snapshot_interval_seconds),
    )
    return identity, world, provider, PlaySession(world, identity, provider, profile, save_folder,
                                                  report=print, session_timings=timings)


def _start_session(session, identity, world, start=None, **options):
    """Run session.start (or start, if given), withdrawing a half-made claim
    on Ctrl+C. Returns True if the world is held."""
    print("Claiming the world (this takes about 20 seconds)...")
    previous_claim = world.read_own_claim(identity.player_id)
    try:
        result = start() if start is not None else session.start(**options)
    except KeyboardInterrupt:
        current = world.read_own_claim(identity.player_id)
        if current and current.is_active and current != previous_claim:
            world.write_own_claim(current.released())
            print("\nInterrupted; claim withdrawn.")
        raise
    print(result.message)
    for claim in result.blocking_claims:
        print(f"  {claim.player_name} ({claim.kind.value})")
    for path in result.conflicted_copies:
        print(f"  conflicted copy: {path.name}")
    for problem in result.unreadable_files:
        print(f"  unreadable: {problem}")
    if not result.acquired:
        if result.outcome is LockOutcome.OWN_SESSION_UNCLOSED:
            print("  Run again with --resume to continue it, or use 'upload' to put the world back.")
        if result.outcome is LockOutcome.HELD_BY_OTHER:
            print("  If their session crashed, run again with --take-over.")
    return result.acquired


def _finish_session(session):
    print("Putting the world back...")
    result = session.finish()
    print(result.message)
    if result.backup_folder:
        print(f"The previous version is kept in {result.backup_folder}")


def command_play(arguments):
    """Take the world, copy it in, run the game, put the world back."""
    identity, world, provider, session = _prepare_session(arguments)

    take_over, restore_from = [], None
    if arguments.take_over:
        take_over = _find_stale_claims(world, identity, STALE_AFTER_SECONDS)
        if take_over:
            print("Taking over: " + ", ".join(claim.player_name for claim in take_over))
        else:
            print("No stale claims found.")
        snapshots = [read_snapshot(world, session.profile, claim.player_id) for claim in take_over]
        snapshots = [item for item in snapshots if item is not None]
        for item in snapshots:
            print(f"{item.player_name} left a snapshot from {item.taken_at_local_clock}.")
        if arguments.restore_snapshot:
            if not snapshots:
                raise CommandError("There's no snapshot to restore.")
            restore_from = snapshots[0]
        elif snapshots:
            print("  Run again with --take-over --restore-snapshot to continue from it.")
    elif arguments.restore_snapshot:
        raise CommandError("--restore-snapshot only goes with --take-over.")

    try:
        if not _start_session(session, identity, world, take_over=take_over, resume_own=arguments.resume,
                              restore_snapshot_from=restore_from):
            return 2
    except KeyboardInterrupt:
        return 130
    return _play_and_finish(arguments, session)


def _play_and_finish(arguments, session):
    """Run the game (or hold the world with --no-game), then put the world back."""
    try:
        if arguments.no_game:
            print(f"Holding the world without the game. Heartbeat every {arguments.heartbeat_seconds:.0f}s. "
                  "Ctrl+C to put it back.")
            try:
                while True:
                    time.sleep(arguments.heartbeat_seconds)
                    _print_heartbeat_report(session.lock, session.tick())
            except KeyboardInterrupt:
                print()
        else:
            if not session.play(on_tick=lambda report: _print_heartbeat_report(session.lock, report)):
                return 0  # released during play; the game is still running
    except KeyboardInterrupt:
        print("\nStopped watching. The world is still yours. Once the game is closed, run 'upload' to put it back.")
        return 130
    _finish_session(session)
    return 0


def command_release(arguments):
    """Hidden backup for the log watch: ask the running 'play' on this PC to
    put the world back and release it now, while the game keeps running."""
    identity = _require_identity()
    world, _provider = _open(arguments.folder)
    own = world.read_own_claim(identity.player_id)
    if own is None or not own.is_active:
        raise CommandError("You don't hold the world, so there's nothing to release.")
    request = release_request_path(world)
    request.parent.mkdir(parents=True, exist_ok=True)
    request.write_text("release\n", encoding="utf-8")
    print("Asked the running session to put the world back and release it...")
    deadline = time.monotonic() + arguments.wait_seconds
    while time.monotonic() < deadline:
        time.sleep(2)
        if request.exists():
            continue
        # The session took the request; wait for its put-back and release.
        current = world.read_own_claim(identity.player_id)
        if current is not None and not current.is_active:
            print("Released. The world is free for other players.")
            return 0
        if current is not None and current.put_back_failed:
            print(f"Putting the world back failed: {current.put_back_failure}")
            return 1
    if request.exists():
        request.unlink(missing_ok=True)
        print("No running session on this PC answered. If the launcher was closed, close the game, then run 'upload'.")
    else:
        print("The session took the request but hasn't finished yet. Check its window, or run 'status'.")
    return 2


def command_force_take_over(arguments):
    """Hidden: override other players' failed put-backs and play. Documented
    only in docs/setup.md; the window must never offer it."""
    identity, world, provider, session = _prepare_session(arguments)
    stuck = session.failed_put_back_claims()
    if not stuck:
        raise CommandError("No player has a failed put-back to override.")
    print("FORCED OVERRIDE. These players' put-backs failed, so their newest progress is still on their PCs:")
    for claim in stuck:
        print(f"  {claim.player_name}: {claim.put_back_failure}")
    print("If you take the world now, that progress won't be in the shared world. Their last snapshot and "
          "save version in the shared folder are kept in kept_backups, and the override is logged under "
          f"your name ({identity.player_name}) for everyone to see.")
    try:
        typed = input(f"Type the world's name ({world.world_name}) to confirm: ")
    except (EOFError, KeyboardInterrupt):
        print()
        raise CommandError("Not confirmed, so nothing was changed.")
    if typed.strip() != world.world_name:
        raise CommandError("That isn't the world's name, so nothing was changed.")
    kept = []

    def start():
        result, kept_folders = session.force_take_over(typed)
        kept.extend(kept_folders)
        return result

    try:
        acquired = _start_session(session, identity, world, start=start)
    except KeyboardInterrupt:
        return 130
    for claim, folder in kept:
        print(f"{claim.player_name}'s last copies are kept in {folder}")
    if not acquired:
        return 2
    print("Override logged.")
    return _play_and_finish(arguments, session)


def command_upload(arguments):
    """Put the world back from an unclosed session (after a crash) without playing."""
    identity, world, provider, session = _prepare_session(arguments)
    own = world.read_own_claim(identity.player_id)
    snapshot = world.read_claims()
    if own is None or not own.is_active:
        raise CommandError("You don't have an unclosed session, so there's nothing to put back.")
    if is_superseded(own, snapshot.claims):
        raise CommandError("Another player took over your session, so it wasn't put back. Your files are still "
                           "on this PC; they're backed up locally the next time you play and copy the world in.")
    latest = latest_save_manifest(snapshot.claims)
    if latest is not None and (own.save_manifest is None or own.save_manifest.generation != latest.generation):
        raise CommandError("Your unclosed session never finished copying in the latest save, so the files on "
                           "this PC aren't based on it. Nothing was put back.")
    try:
        if not _start_session(session, identity, world, resume_own=True):
            return 2
    except KeyboardInterrupt:
        return 130
    _finish_session(session)
    return 0


def command_maintenance(arguments):
    world, provider = _open(arguments.folder)
    identity = identity_for_world(_require_identity(), world.folder)
    if arguments.action == "on":
        result = set_maintenance(world, identity, provider, arguments.note)
        print(result.message)
        for claim in result.active_sessions:
            print(f"  Note: {claim.player_name} is playing right now.")
    else:
        result = clear_maintenance(world, identity, provider)
        print(result.message)
    return 0 if result.uploaded else 2


# --- Argument parsing ---------------------------------------------------------------------


def build_parser():
    parser = argparse.ArgumentParser(
        prog="worldtorch",
        description="WorldTorch core, command-line test tool.",
        epilog=f"Set {APP_HOME_ENVIRONMENT_VARIABLE} to use a separate identity "
               "(e.g. to act as a second player on one PC).",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    identity_parser = commands.add_parser("identity", help="show, create or rename this install's player")
    identity_actions = identity_parser.add_subparsers(dest="action")
    identity_actions.add_parser("show")
    create_parser = identity_actions.add_parser("create")
    create_parser.add_argument("name")
    rename_parser = identity_actions.add_parser("rename")
    rename_parser.add_argument("name")
    identity_parser.set_defaults(handler=command_identity)

    world_parser = commands.add_parser("world", help="set up a shared world folder")
    world_actions = world_parser.add_subparsers(dest="action", required=True)
    world_create_parser = world_actions.add_parser("create")
    world_create_parser.add_argument("folder", type=Path)
    world_create_parser.add_argument("--name", required=True, help="world name shown to players")
    world_create_parser.add_argument("--game", required=True, choices=available_profiles())
    world_create_parser.add_argument("--provider", default="onedrive")
    world_create_parser.add_argument("--game-world-name",
                                     help="the world's name inside the game, if different from --name")
    world_create_parser.add_argument("--import", dest="import_world", action="store_true",
                                     help="start from the world you already have on this PC")
    world_create_parser.add_argument("--save-folder", metavar="PATH",
                                     help="with --import: where the game saves on this PC, if not its usual folder")
    world_create_parser.set_defaults(handler=command_world_create)
    world_import_parser = world_actions.add_parser(
        "import", help="put the world you already have on this PC into a shared world with no save yet")
    world_import_parser.add_argument("folder", type=Path)
    world_import_parser.set_defaults(handler=command_world_import)

    game_parser = commands.add_parser("game", help="this PC's settings for a game")
    game_actions = game_parser.add_subparsers(dest="action", required=True)
    save_folder_parser = game_actions.add_parser(
        "save-folder", help="show or set where the game saves on this PC (for every world of that game)")
    save_folder_parser.add_argument("game", choices=available_profiles())
    save_folder_choice = save_folder_parser.add_mutually_exclusive_group()
    save_folder_choice.add_argument("--use-default", action="store_true",
                                    help="use the game profile's usual save folder")
    save_folder_choice.add_argument("--set", type=Path, metavar="PATH")
    save_folder_parser.set_defaults(handler=command_game_save_folder)

    status_parser = commands.add_parser("status", help="show who has the world")
    status_parser.add_argument("folder", type=Path)
    status_parser.add_argument("--watch", type=float, metavar="SECONDS",
                               help="keep watching to spot stale (stopped) sessions")
    status_parser.set_defaults(handler=command_status)

    play_parser = commands.add_parser("play", help="take the world, run the game, put the world back")
    play_parser.add_argument("folder", type=Path)
    play_parser.add_argument("--resume", action="store_true", help="continue your own unclosed session")
    play_parser.add_argument("--take-over", action="store_true",
                             help=f"first watch {STALE_AFTER_SECONDS}s, then take over stale sessions")
    play_parser.add_argument("--restore-snapshot", action="store_true",
                             help="with --take-over: continue from the crashed session's last snapshot")
    play_parser.add_argument("--no-game", action="store_true",
                             help="don't launch the game; hold the world until Ctrl+C (for testing)")
    play_parser.add_argument("--heartbeat-seconds", type=float, default=HEARTBEAT_INTERVAL_SECONDS)
    play_parser.add_argument("--snapshot-seconds", type=float, default=SessionTimings.snapshot_interval_seconds,
                             help="how often to snapshot the world during play")
    play_parser.set_defaults(handler=command_play)

    upload_parser = commands.add_parser("upload", help="put the world back from your unclosed session")
    upload_parser.add_argument("folder", type=Path)
    upload_parser.set_defaults(handler=command_upload)

    # Hidden: a backup for the log watch, in case the game's log format changes.
    release_parser = commands.add_parser("release")
    release_parser.add_argument("folder", type=Path)
    release_parser.add_argument("--wait-seconds", type=float, default=120)
    release_parser.set_defaults(handler=command_release)

    # Hidden: override a failed put-back. Documented only in docs/setup.md.
    force_parser = commands.add_parser("force-take-over")
    force_parser.add_argument("folder", type=Path)
    force_parser.add_argument("--no-game", action="store_true")
    force_parser.add_argument("--heartbeat-seconds", type=float, default=HEARTBEAT_INTERVAL_SECONDS)
    force_parser.add_argument("--snapshot-seconds", type=float, default=SessionTimings.snapshot_interval_seconds)
    force_parser.set_defaults(handler=command_force_take_over)

    maintenance_parser = commands.add_parser("maintenance", help="put the world in maintenance, or clear it")
    maintenance_actions = maintenance_parser.add_subparsers(dest="action", required=True)
    maintenance_on_parser = maintenance_actions.add_parser("on")
    maintenance_on_parser.add_argument("folder", type=Path)
    maintenance_on_parser.add_argument("--note", required=True)
    maintenance_off_parser = maintenance_actions.add_parser("off")
    maintenance_off_parser.add_argument("folder", type=Path)
    maintenance_parser.set_defaults(handler=command_maintenance)
    # List only the commands with help text in the usage line, so 'release' stays hidden.
    commands.metavar = "{" + ",".join(action.dest for action in commands._choices_actions) + "}"
    return parser


def main(argv=None):
    # Show each line as it happens, even when output goes to a file or pipe.
    sys.stdout.reconfigure(line_buffering=True)
    arguments = build_parser().parse_args(argv)
    try:
        return arguments.handler(arguments)
    except (CommandError, SaveError, SessionError, FileNotFoundError, FileExistsError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
