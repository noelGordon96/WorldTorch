"""Launching the game and watching its process.

The app watches the game's process, not its window: some games close the
window and keep saving for a few seconds. The world is only put back once the
process has fully exited and the save files have settled.
"""

import os
import time

import psutil


def find_game_processes(process_name):
    """Running processes with this exe name (case-insensitive)."""
    wanted = process_name.lower()
    found = []
    for process in psutil.process_iter(["name"]):
        name = process.info.get("name")
        if name and name.lower() == wanted:
            found.append(process)
    return found


def launch_game(profile):
    """Start the game. Returns False if the profile has no way to launch it,
    in which case the player starts it themselves."""
    if profile.steam_app_id is None:
        return False
    os.startfile(f"steam://rungameid/{profile.steam_app_id}")
    return True


def wait_for_game_start(profile, timeout_seconds, sleep=time.sleep, clock=time.monotonic):
    """Wait for the game's process to appear. Returns the processes, or [] on timeout."""
    deadline = clock() + timeout_seconds
    while True:
        processes = find_game_processes(profile.process_name)
        if processes:
            return processes
        if clock() >= deadline:
            return []
        sleep(2)


def wait_for_game_exit(profile, while_running, interval_seconds, sleep=time.sleep):
    """Block until no process with the game's exe name is left.

    while_running is called about every interval_seconds while the game runs
    (for the heartbeat and snapshots). If it returns True, waiting stops
    early, with the game still running. Steam can restart a game under a new
    process, so this looks the processes up by name each time instead of
    holding on to one.

    Returns True if the game exited, False if while_running stopped the wait.
    """
    while True:
        processes = find_game_processes(profile.process_name)
        if not processes:
            # Give a restarting game a moment to show up again before calling it done.
            sleep(3)
            if not find_game_processes(profile.process_name):
                return True
            continue
        _gone, still_running = psutil.wait_procs(processes, timeout=interval_seconds)
        if still_running and while_running() is True:
            return False
