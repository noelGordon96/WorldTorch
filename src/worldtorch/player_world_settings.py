"""Files one player keeps for one world, on their own PC, in AppData, never in
the shared folder. Each is named by the world's ID, so it's found wherever
the world's folder is.

Where the game saves on this PC isn't kept per world: every world of a game
saves to the same folder, so it's one setting per game in the config (see
app_config.game_save_folder).
"""

from .identity import app_home_folder


def local_backups_folder(world):
    """Where this PC keeps its own world files before they're overwritten."""
    return app_home_folder() / "local_backups" / world.world_id


def release_request_path(world):
    """A file the hidden 'release' command creates to ask this PC's running
    session to put the world back and release it while the game keeps
    running. The session deletes it once it has acted."""
    return app_home_folder() / "worlds" / f"{world.world_id}.release-request"
