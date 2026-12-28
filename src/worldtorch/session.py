"""One play session from start to finish, for the command line and the
window:

    session = PlaySession(...)
    session.start()   # check the world is local, take it and copy it in
    session.play()    # launch the game; heartbeat and snapshots until it exits
    session.finish()  # put the world back, release it, move it out of the game's folder

The world is only in the game's save folder while this player has it: each
session copies it in, and once it's put back it's moved into this PC's
local backups. So the game never lists a stale copy of the shared world.

During play the game's log is watched (if the profile has one): when the
game loads a different world, the shared world is put back and released
while the game keeps running. A hidden 'release' command does the same on
request, as a backup in case the log format changes. When the game closes
the shared world without loading another (back to the main menu), the
player keeps it, and the time they left goes on their claim.

If putting the world back fails, that's written into the player's claim at
once, so other players are told the newest world is still on this PC. If
that player can't fix it, another player can override it with a hidden
command (force_take_over; see overrides.py).

Every line a session reports also goes into the app log, tagged with the
world, and this player's log in the group folder. While holding the world,
the session notes what happens to it (taken, copied in, game started and
closed, put back, released, a failure) in the world's log (activity_log.py).

If another player took the world before it's put back (they took over a
session that looked stopped), the lock is checked again right before
writing, and this player's copy is saved aside as a conflict backup in the
world's conflicts/ folder instead of overwriting the live world.
"""

import time
from dataclasses import dataclass

from .activity_log import WorldReport, log_world_event
from .claims import is_superseded
from .game import find_game_processes, launch_game, wait_for_game_exit, wait_for_game_start
from .game_log import WORLD_CLOSED, GameLogWatcher
from .lock import LockTimings, acquire_session
from .overrides import keep_stuck_players_backup, record_override
from .player_world_settings import release_request_path
from .saves import (
    PutBackResult, SaveError, SaveTimings, WorldTakenOverError, copy_in, latest_save_manifest, move_world_out, put_back,
    restore_snapshot, save_conflict_backup, take_snapshot,
)
from .steam_cloud import find_steam_cloud_worlds


class SessionError(Exception):
    """A problem that stops the session, explained for the player."""


@dataclass(frozen=True)
class SessionTimings:
    heartbeat_seconds: float = 60.0
    snapshot_interval_seconds: float = 300.0
    game_start_timeout_seconds: float = 300.0
    # How often the game's log and release requests are checked during play.
    log_poll_seconds: float = 5.0


class PlaySession:
    def __init__(self, world, identity, provider, profile, save_folder, report=print,
                 session_timings=SessionTimings(), lock_timings=LockTimings(), save_timings=SaveTimings(),
                 sleep=time.sleep, clock=time.monotonic):
        self.world = world
        self.identity = identity
        self.provider = provider
        self.profile = profile
        self.save_folder = save_folder
        self.report = WorldReport(world, identity, report)  # also into the app log and player log
        self.session_timings = session_timings
        self.lock_timings = lock_timings
        self.save_timings = save_timings
        self._sleep = sleep
        self._clock = clock
        self.lock = None
        self.current_manifest = None  # the save this session started from
        self.released_during_play = None  # the PutBackResult, if the world was released mid-game
        self.released_during_play_reason = ""  # why, for the player: e.g. "Valheim loaded a different world."
        self._last_snapshot = None
        self._last_snapshot_attempt = None
        self._shared_world_open = False  # the game's log showed the shared world loaded, not yet closed

    def _world_event(self, text):
        """Note what happened to the world in its world log (see activity_log.py), only while holding it."""
        if self.lock is not None:
            log_world_event(self.world, self.identity, text)

    def _check_game_not_running(self):
        if find_game_processes(self.profile.process_name):
            raise SessionError(f"{self.profile.display_name} is already running. Close it first, so it "
                               "doesn't overwrite the world while it's being copied.")

    # --- Where the world is: local, not cloud ----------------------------------

    def _local_world_exists(self):
        names = self.profile.world_file_names(self.save_folder, self.world.game_world_name)
        return bool(names) and all((self.save_folder / name).is_file() for name in names)

    def _shared_save_exists(self):
        if latest_save_manifest(self.world.read_claims().claims) is not None:
            return True
        return self.world.save_folder.is_dir() and any(path.is_file() for path in self.world.save_folder.rglob("*"))

    def _missing_local_world_message(self):
        game = self.profile.display_name
        name = self.world.game_world_name
        message = f"There's no local {game} world called \"{name}\" in {self.save_folder}."
        if find_steam_cloud_worlds(self.profile, name):
            message += (f" \"{name}\" is a Steam cloud world, which can't be shared. Move it from cloud to "
                        f"local in {game}'s own menu, then try again.")
        found = self.profile.find_local_worlds(self.save_folder)
        if found:
            shown = ", ".join(found[:15]) + (", ..." if len(found) > 15 else "")
            message += f" Local worlds there: {shown}."
        return message

    def check_world_location(self):
        """Check the world is a local one, not a Steam cloud world, before
        the game starts. Returns notes to show the player; raises
        SessionError if the session can't work (a cloud world with no local
        or shared copy would never be put back)."""
        game = self.profile.display_name
        name = self.world.game_world_name
        cloud = find_steam_cloud_worlds(self.profile, name)
        local_exists = self._local_world_exists()
        shared_exists = self._shared_save_exists()
        if cloud and not local_exists and not shared_exists:
            raise SessionError(
                f"\"{name}\" is a Steam cloud world, so it can't be shared: {game} keeps it in Steam's folder, "
                f"not in {self.save_folder}. Move it from cloud to local in {game}'s own menu, then try again."
            )
        if cloud:
            return [f"There's also a Steam cloud world called \"{name}\" on this PC. When {game} starts, "
                    "pick the local one, not the cloud one, or your progress won't be put back."]
        if not local_exists and not shared_exists:
            return [f"This is the world's first session. In {game}, create a new world named exactly "
                    f"\"{name}\" and make it a local world, not a cloud one."]
        return [f"In {game}, pick the local world \"{name}\", not a cloud world."]

    # --- Start --------------------------------------------------------------------

    def start(self, take_over=(), resume_own=False, restore_snapshot_from=None):
        """Check the world is local, take it and bring the latest save into
        the game's save folder.

        restore_snapshot_from: a SnapshotInfo from a crashed session being taken
        over; its files are used instead of the shared save.
        Returns the LockResult. Raises SessionError or SaveError if the world
        was taken but couldn't be copied in (the claim is withdrawn first).
        """
        return self._take_and_bring_in(take_over, resume_own, restore_snapshot_from)

    def _take_and_bring_in(self, take_over, resume_own, restore_snapshot_from, after_acquired=None):
        self._check_game_not_running()
        notes = self.check_world_location()
        result = acquire_session(self.world, self.identity, self.provider, take_over=take_over,
                                 resume_own=resume_own, timings=self.lock_timings,
                                 sleep=self._sleep, clock=self._clock)
        if not result.acquired:
            return result
        self.lock = result.lock
        if take_over:
            stuck = [claim for claim in take_over if claim.put_back_failed]
            names = ", ".join(claim.player_name for claim in take_over)
            self._world_event(f"Overrode {names}'s failed put-back and took the world." if stuck
                              else f"Took the world over from {names} (their session had stopped).")
        else:
            self._world_event("Took the world back to finish an unclosed session." if resume_own
                              else "Took the world.")
        if after_acquired is not None:
            after_acquired()
        try:
            self._bring_save_in(resume_own, restore_snapshot_from)
        except Exception as error:
            self._world_event(f"Couldn't bring the world in, so it was released: {error}")
            self.lock.release()
            self.lock = None
            raise
        for note in notes:
            self.report(note)
        return result

    # --- Forced override of a failed put-back ------------------------------------

    def failed_put_back_claims(self):
        """Other players' claims whose put-back failed and nobody has overridden."""
        claims = self.world.read_claims().claims
        return [claim for claim in claims
                if claim.put_back_failed and claim.player_id != self.identity.player_id
                and not is_superseded(claim, claims)]

    def force_take_over(self, typed_world_name):
        """Override other players' failed put-backs and take the world (the
        hidden force-take-over command; never offered in the window).

        typed_world_name must be the world's name exactly, as the player's
        confirmation. Before anything changes, the stuck players' last copies
        in the shared folder are kept (see overrides.py); once the world is
        taken, each override is logged under this player's name.
        Returns (LockResult, list of (stuck claim, kept folder)).
        """
        stuck = self.failed_put_back_claims()
        if not stuck:
            raise SessionError("No player has a failed put-back to override.")
        if typed_world_name.strip() != self.world.world_name:
            raise SessionError("That isn't the world's name, so nothing was changed.")
        self._check_game_not_running()
        kept = [(claim, keep_stuck_players_backup(self.world, claim, self.identity)) for claim in stuck]

        def log_overrides():
            for claim, folder in kept:
                record_override(self.world, self.identity, claim, folder)

        result = self._take_and_bring_in(stuck, False, None, after_acquired=log_overrides)
        return result, kept

    def _bring_save_in(self, resume_own, restore_snapshot_from):
        latest = latest_save_manifest(self.world.read_claims().claims)
        own = self.lock.claim.save_manifest
        if resume_own and (latest is None or (own is not None and own.generation == latest.generation)):
            # The unclosed session had the latest save, so this PC's files hold
            # its progress. Copying in would throw that away.
            self.report("Resuming: keeping the world files on this PC, which hold your last session's progress.")
            self._world_event("Kept the world files on their PC, which hold their unclosed session's progress.")
            self.current_manifest = latest
            return
        if restore_snapshot_from is not None:
            if latest is not None and restore_snapshot_from.based_on_generation != latest.generation:
                raise SessionError(f"{restore_snapshot_from.player_name}'s snapshot is older than the latest "
                                   "save, so it wasn't used.")
            backup = restore_snapshot(self.world, self.profile, self.save_folder, restore_snapshot_from,
                                      self.save_timings, self._sleep, self._clock)
            self.report(f"Restored {restore_snapshot_from.player_name}'s last snapshot "
                        f"({restore_snapshot_from.taken_at_local_clock}).")
            self._world_event(f"Continued from {restore_snapshot_from.player_name}'s last snapshot "
                              f"({restore_snapshot_from.taken_at_local_clock}).")
            if backup:
                self.report(f"Your previous copy is backed up in {backup}")
            self.current_manifest = latest
        else:
            copied = copy_in(self.world, self.profile, self.provider, self.save_folder, latest,
                             self.save_timings, self._sleep, self._clock)
            self.report(copied.message)
            self._world_event(copied.message)
            if copied.local_backup_folder:
                self.report(f"Your previous copy is backed up in {copied.local_backup_folder}")
            self.current_manifest = copied.manifest
        if self.current_manifest is not None:
            self.lock.record_save_manifest(self.current_manifest)

    # --- Play -----------------------------------------------------------------------

    def tick(self):
        """Heartbeat, plus a snapshot when one is due. Returns the HeartbeatReport."""
        report = self.lock.heartbeat()
        now = self._clock()
        if self._last_snapshot_attempt is None:
            self._last_snapshot_attempt = now  # the first snapshot waits a full interval
        elif now - self._last_snapshot_attempt >= self.session_timings.snapshot_interval_seconds:
            self._last_snapshot_attempt = now
            try:
                snapshot = take_snapshot(self.world, self.profile, self.save_folder, self.identity,
                                         self.current_manifest, self._last_snapshot, self._sleep, self._clock)
            except OSError as error:
                self.report(f"Couldn't take a snapshot: {error}")
                snapshot = None
            if snapshot is not None:
                self._last_snapshot = snapshot
                self.report("Took a snapshot of the world.")
                self._world_event("Took a snapshot of the world.")
        return report

    def _take_release_request(self):
        """True (once) if the hidden 'release' command asked for a release."""
        path = release_request_path(self.world)
        if not path.exists():
            return False
        try:
            path.unlink()
        except OSError:
            pass
        return True

    def _release_while_running(self, reason, short_reason):
        """Put the shared world back and release it, leaving the game running.
        short_reason (one sentence) goes in released_during_play_reason."""
        self.report(f"{reason} Putting the shared world back and releasing it; the game keeps running.")
        self._world_event(f"{reason} Putting the world back while the game keeps running.")
        result = self.finish()
        self.released_during_play = result
        self.released_during_play_reason = short_reason
        self.report(result.message)
        self.report(f"The world is free for other players. Don't go back into \"{self.world.game_world_name}\" "
                    f"in this run of {self.profile.display_name}: close it and start from the launcher to play "
                    "the shared world again.")
        return True

    def check_during_play(self, log_watcher):
        """One check during play: a release request, or the log showing a
        different world loaded (release) or the shared world closed or
        loaded again (noted on the claim). Returns True once the world was
        released."""
        if self._take_release_request():
            return self._release_while_running("Release requested.", "A release was requested.")
        if log_watcher is None:
            return False
        game = self.profile.display_name
        for event in log_watcher.world_events():
            if event.kind == WORLD_CLOSED:
                if self._shared_world_open:
                    # Keep the world: a short break (say, to change world
                    # settings) shouldn't release it. Others see when they left.
                    self._shared_world_open = False
                    self.lock.record_left_world()
                    self.report(f"You left the shared world \"{self.world.game_world_name}\". You still have it, "
                                f"and other players are told when you left. Rejoin it, or close {game} to put "
                                "it back.")
                    self._world_event("Left the world in the game, keeping it.")
                continue
            name = event.world_name
            if name.casefold() == self.world.game_world_name.casefold():
                self._shared_world_open = True
                if self.lock.claim.left_world:
                    self.lock.record_back_in_world()
                    self.report(f"Back in the shared world \"{name}\".")
                    self._world_event("Back in the world in the game.")
                else:
                    self.report(f"{game} loaded the shared world \"{name}\".")
                    self._world_event(f"{game} loaded the world.")
            else:
                return self._release_while_running(f"{game} loaded a different world (\"{name}\").",
                                                   f"{game} loaded a different world.")
        return False

    def play(self, on_tick=None, watch_log=True, on_game_started=None, keep_waiting_for_game=None):
        """Launch the game and wait for it to exit, calling tick() about every
        heartbeat interval. on_tick receives each HeartbeatReport.

        on_game_started() is called once the game's process is seen. If it
        isn't seen within game_start_timeout_seconds, keep_waiting_for_game()
        is asked: True waits that long again (and asks again), False (or no
        keep_waiting_for_game) raises SessionError, with the world still held.

        Returns True when the game exits. Returns False, with the game still
        running, if the world was released during play (another world
        loaded, or a release was requested); released_during_play then holds
        the PutBackResult (and released_during_play_reason says why), and
        finish() just returns it. wait_for_game_to_close() then waits on.
        """
        release_request_path(self.world).unlink(missing_ok=True)  # an old request doesn't count
        log_watcher = GameLogWatcher.for_profile(self.profile) if watch_log else None
        if log_watcher is not None:
            log_watcher.start()
        if launch_game(self.profile):
            self.report(f"Starting {self.profile.display_name} through Steam...")
        else:
            self.report(f"Start {self.profile.display_name} now.")
        while not wait_for_game_start(self.profile, self.session_timings.game_start_timeout_seconds,
                                      self._sleep, self._clock):
            if keep_waiting_for_game is None or not keep_waiting_for_game():
                self._world_event(f"{self.profile.display_name} didn't start within "
                                  f"{self.session_timings.game_start_timeout_seconds:.0f} seconds.")
                raise SessionError(f"{self.profile.display_name} didn't start within "
                                   f"{self.session_timings.game_start_timeout_seconds:.0f} seconds.")
            self.report(f"Still waiting for {self.profile.display_name} to start...")
        if on_game_started is not None:
            on_game_started()
        self._world_event(f"{self.profile.display_name} started.")
        self.report(f"{self.profile.display_name} is running. The world is put back when it exits"
                    + (" or another world loads." if log_watcher is not None else "."))

        last_tick = self._clock()

        def while_running():
            nonlocal last_tick
            if self.check_during_play(log_watcher):
                return True
            if self._clock() - last_tick >= self.session_timings.heartbeat_seconds:
                last_tick = self._clock()
                report = self.tick()
                if on_tick:
                    on_tick(report)
            return False

        interval = min(self.session_timings.heartbeat_seconds, self.session_timings.log_poll_seconds)
        if not wait_for_game_exit(self.profile, while_running, interval, self._sleep):
            return False
        self.report(f"{self.profile.display_name} has exited.")
        self._world_event(f"{self.profile.display_name} closed.")
        return True

    def wait_for_game_to_close(self):
        """After the world was released during play (play() returned False):
        wait, with nothing more to check, until the game closes."""
        wait_for_game_exit(self.profile, lambda: False, self.session_timings.log_poll_seconds, self._sleep)
        self.report(f"{self.profile.display_name} has exited.")

    # --- Finish ---------------------------------------------------------------------

    def finish(self, on_uploading=None):
        """Put the world back and release it, then move it out of the game's
        save folder into this PC's local backups. Returns the PutBackResult.
        on_uploading: called once the files are copied into the shared folder
        and the wait for them to upload starts (see put_back).

        If another player took over this session meanwhile, nothing is put
        back (their world is the live one): this PC's copy is saved aside as
        a conflict backup in the world's conflicts/ folder, the claim is
        released, this PC's files are left as they are, and a SessionError
        says where the copy is. The lock is checked once here and again
        right before the shared save is written (put_back's recheck_owner).

        If putting back fails, the failure is written into the claim at once
        (it stays active, so other players stay blocked and are told why) and
        a SaveError is raised.

        If the world has no save yet and the game never created it (say, the
        game was closed before the first session started the world), there's
        nothing to put back: that isn't a failure, and the claim is simply
        released.
        """
        if self.lock is None and self.released_during_play is not None:
            return self.released_during_play
        owners = self._other_owners()
        if owners:
            self._save_aside_as_conflict(owners)
        if self._world_was_never_created():
            return self._release_world_never_created()
        try:
            result = put_back(self.world, self.profile, self.provider, self.save_folder, self.identity,
                              self.current_manifest, self.save_timings, self._sleep, self._clock,
                              recheck_owner=self._other_owners, on_uploading=on_uploading)
        except WorldTakenOverError as error:
            self._save_aside_as_conflict(error.owners)
        except (SaveError, OSError) as error:
            message = str(error) if isinstance(error, SaveError) else f"Couldn't copy the world: {error}"
            if not self._local_world_exists() and find_steam_cloud_worlds(self.profile, self.world.game_world_name):
                message += (f" \"{self.world.game_world_name}\" looks like a Steam cloud world: move it to local "
                            f"in {self.profile.display_name}, then run upload.")
            self.lock.record_put_back_failure(message)
            self._world_event(f"Putting the world back failed, so they still have it: {message}")
            self.lock = None
            raise SaveError(message + " Other players are told the newest world is still on this PC. "
                            "Once it's fixed, run upload.") from error
        if result.changed:
            self.lock.record_save_manifest(result.manifest)
            self.current_manifest = result.manifest
        self._world_event(f"{result.message} Released the world.")  # while still holding it
        released = self.lock.release()
        self.lock = None
        if not released:
            self.report("The release hasn't uploaded yet. Keep this PC online for a minute.")
        self._move_world_out()
        return result

    def _world_was_never_created(self):
        """Whether there's no world to put back and none was expected: the
        shared world has no save yet, none of its files are on this PC, and
        there's no Steam cloud world of that name (one played by mistake
        would still need putting back)."""
        name = self.world.game_world_name
        return (self.current_manifest is None
                and not self.profile.world_file_names(self.save_folder, name)
                and not self._shared_save_exists()
                and not find_steam_cloud_worlds(self.profile, name))

    def _release_world_never_created(self):
        """Release the claim of a session whose world was never created."""
        self._world_event(f"\"{self.world.game_world_name}\" was never created in {self.profile.display_name}, "
                          "so there was nothing to put back. Released the world.")
        released = self.lock.release()
        self.lock = None
        if not released:
            self.report("The release hasn't uploaded yet. Keep this PC online for a minute.")
        return PutBackResult(
            None, False, None, released,
            f"\"{self.world.game_world_name}\" was never created in {self.profile.display_name}, so there was "
            "nothing to put back. The world is released and still has no save: whoever plays it first creates it.")

    def _other_owners(self):
        """Check the lock (a heartbeat): the claims of other players who hold
        the world now, by taking over this session or claiming alongside it."""
        report = self.lock.heartbeat()
        return report.taken_over_by + report.competing_claims

    def _save_aside_as_conflict(self, owners):
        """Someone else holds the world: save this PC's copy aside as a
        conflict backup instead of putting it back, release the claim, and
        raise SessionError saying where the copy is."""
        names = ", ".join(claim.player_name for claim in owners)
        try:
            folder = save_conflict_backup(self.world, self.profile, self.save_folder, self.identity, owners,
                                          self.current_manifest)
        except (SaveError, OSError) as error:
            folder, problem = None, error
        else:
            problem = None
        self.lock.release()
        self.lock = None
        message = f"{names} took over the world during this session, so it wasn't put back."
        if folder is not None:
            message += (f" Your copy is saved aside as a conflict backup in {folder}, so the group can decide "
                        "whether to use it.")
        elif problem is not None:
            message += f" Your copy couldn't be saved aside as a conflict backup ({problem})."
        raise SessionError(message + f" Your progress is still in {self.save_folder}.")

    def _move_world_out(self):
        """After a put-back: take the world out of the game's save folder, so
        the game only lists it while this player has it checked out. A
        failure here doesn't undo the put-back; the next copy-in replaces
        whatever is left."""
        game = self.profile.display_name
        try:
            folder = move_world_out(self.world, self.profile, self.save_folder)
        except (SaveError, OSError) as error:
            self.report(f"The world was put back, but couldn't be moved out of {game}'s save folder ({error}). "
                        f"It still shows in {game}, but only the copy from the launcher is the shared world.")
            return
        if folder is not None:
            self.report(f"Moved \"{self.world.game_world_name}\" out of {game}'s save folder, so it's only there "
                        f"while you have it. This PC's copy is backed up in {folder}")

    # --- Put back an unclosed session without playing -----------------------------------

    def upload_problem(self):
        """Why this player's unclosed session can't be put back without
        playing (start(resume_own=True), then finish()), or None if it can."""
        own = self.world.read_own_claim(self.identity.player_id)
        snapshot = self.world.read_claims()
        if own is None or not own.is_active:
            return "You don't have an unclosed session, so there's nothing to put back."
        if is_superseded(own, snapshot.claims):
            return ("Another player took over your session, so it wasn't put back. Your files are still on this "
                    "PC; they're backed up locally the next time you play and copy the world in.")
        latest = latest_save_manifest(snapshot.claims)
        if latest is not None and (own.save_manifest is None or own.save_manifest.generation != latest.generation):
            return ("Your unclosed session never finished copying in the latest save, so the files on this PC "
                    "aren't based on it. Nothing was put back.")
        return None

    # --- Import an existing world ------------------------------------------------------

    def import_local_world(self):
        """Put the world this player already has on this PC into a shared
        world that has no save yet, as its first version. Takes the world
        for the moment it takes, like a session without the game.
        Returns the PutBackResult; raises SessionError or SaveError."""
        self._check_game_not_running()
        if self._shared_save_exists():
            raise SessionError(f"{self.world.world_name} already has a save in the shared folder, so there's "
                               "nothing to import into. Play it instead.")
        if not self._local_world_exists():
            raise SessionError(self._missing_local_world_message())
        result = acquire_session(self.world, self.identity, self.provider, timings=self.lock_timings,
                                 sleep=self._sleep, clock=self._clock)
        if not result.acquired:
            raise SessionError(result.message)
        self.lock = result.lock
        self._world_event("Took the world to import their own copy of it as its first save.")
        if latest_save_manifest(self.world.read_claims().claims) is not None:
            self._world_event("Another player put a save in first, so nothing was imported. Released the world.")
            self.lock.release()
            self.lock = None
            raise SessionError("Another player put a save into the world just now, so nothing was imported.")
        self.current_manifest = None
        return self.finish()
