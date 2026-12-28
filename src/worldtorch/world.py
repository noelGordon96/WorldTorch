"""A shared world: its folder in the cloud and the files the app keeps there.

Layout of a world folder (inside the shared cloud folder):

    <world folder>/
        world.json      world settings: ID, names, game profile, storage provider
        claims/         per player: <player ID>.json (session claim) and
                        <player ID>.maintenance.json (maintenance claim)
        save/           the world's files as last put back
        backups/        earlier versions of save/, one folder per generation
        snapshots/      per player: <player ID>/, the latest copy taken during play
        kept_backups/   copies kept when a failed put-back was overridden; never pruned
        overrides/      per player: <player ID>.json, a log of their forced overrides
        conflicts/      copies a player saved aside because someone else took the
                        world before they could put it back; never pruned
        world.log       what happened to the world, player by player (see activity_log.py)

Only the player holding the world writes save/, backups/, kept_backups/ and world.log.
Each player writes only their own snapshots/ folder and override log, and
only their own folders in conflicts/ (named with their player ID).
"""

import uuid
from dataclasses import dataclass
from pathlib import Path

from .claims import Claim, ClaimKind, claim_file_name, is_claim_file_name, read_claim, write_claim
from .json_files import read_json, write_json_atomically
from .profiles import check_game_world_name, profile_exists

WORLD_FORMAT_VERSION = 1
WORLD_SETTINGS_FILE_NAME = "world.json"
CLAIMS_FOLDER_NAME = "claims"
SAVE_FOLDER_NAME = "save"
BACKUPS_FOLDER_NAME = "backups"
SNAPSHOTS_FOLDER_NAME = "snapshots"
KEPT_BACKUPS_FOLDER_NAME = "kept_backups"
OVERRIDES_FOLDER_NAME = "overrides"
CONFLICTS_FOLDER_NAME = "conflicts"
DEFAULT_BACKUPS_TO_KEEP = 5


@dataclass(frozen=True)
class ClaimsSnapshot:
    """Everything read from the claims folder at one moment."""

    claims: list[Claim]
    unreadable_files: list[str]  # e.g. a claim still downloading


@dataclass(frozen=True)
class World:
    folder: Path
    world_name: str
    game_profile: str
    storage_provider: str
    world_id: str = ""
    game_world_name: str = ""  # the world's name inside the game, used in its file names
    backups_to_keep: int = DEFAULT_BACKUPS_TO_KEEP

    @property
    def settings_path(self):
        return self.folder / WORLD_SETTINGS_FILE_NAME

    @property
    def claims_folder(self):
        return self.folder / CLAIMS_FOLDER_NAME

    @property
    def save_folder(self):
        return self.folder / SAVE_FOLDER_NAME

    @property
    def backups_folder(self):
        return self.folder / BACKUPS_FOLDER_NAME

    @property
    def kept_backups_folder(self):
        return self.folder / KEPT_BACKUPS_FOLDER_NAME

    @property
    def overrides_folder(self):
        return self.folder / OVERRIDES_FOLDER_NAME

    @property
    def conflicts_folder(self):
        return self.folder / CONFLICTS_FOLDER_NAME

    def snapshot_folder(self, player_id):
        return self.folder / SNAPSHOTS_FOLDER_NAME / player_id

    def claim_path(self, player_id, kind=ClaimKind.SESSION):
        return self.claims_folder / claim_file_name(player_id, kind)

    def read_claims(self):
        claims, unreadable = [], []
        for entry in sorted(self.claims_folder.iterdir()):
            if not entry.is_file() or not is_claim_file_name(entry.name):
                continue
            try:
                claims.append(read_claim(entry))
            except ValueError as error:
                unreadable.append(str(error))
        return ClaimsSnapshot(claims, unreadable)

    def read_own_claim(self, player_id, kind=ClaimKind.SESSION):
        path = self.claim_path(player_id, kind)
        if not path.exists():
            return None
        return read_claim(path)

    def write_own_claim(self, claim):
        write_claim(self.claim_path(claim.player_id, claim.kind), claim)

    def expected_claim_file_names(self):
        return [entry.name for entry in self.claims_folder.iterdir() if is_claim_file_name(entry.name)]


def create_world(folder, world_name, game_profile, storage_provider="onedrive", game_world_name=None):
    """Set up a new world folder (the once-per-world setup layer).

    game_world_name is the world's name inside the game (it names the save
    files). It defaults to world_name.
    """
    folder = Path(folder)
    if (folder / WORLD_SETTINGS_FILE_NAME).exists():
        raise FileExistsError(f"{folder} is already a world folder.")
    if not profile_exists(game_profile):
        raise ValueError(f"No game profile called {game_profile!r}.")
    game_world_name = (game_world_name or world_name).strip()
    check_game_world_name(game_world_name)
    (folder / CLAIMS_FOLDER_NAME).mkdir(parents=True, exist_ok=True)
    write_json_atomically(folder / WORLD_SETTINGS_FILE_NAME, {
        "format_version": WORLD_FORMAT_VERSION,
        "world_id": uuid.uuid4().hex,
        "world_name": world_name,
        "game_profile": game_profile,
        "game_world_name": game_world_name,
        "storage_provider": storage_provider,
        "backups_to_keep": DEFAULT_BACKUPS_TO_KEEP,
    })
    return open_world(folder)


def open_world(folder):
    folder = Path(folder)
    settings_path = folder / WORLD_SETTINGS_FILE_NAME
    if not settings_path.exists():
        raise FileNotFoundError(f"{folder} isn't a world folder (no {WORLD_SETTINGS_FILE_NAME}).")
    data = read_json(settings_path)
    if not data.get("world_id"):
        raise ValueError(f"{settings_path} has no world_id. It was made by an older test build; create the world again.")
    (folder / CLAIMS_FOLDER_NAME).mkdir(exist_ok=True)
    return World(
        folder=folder,
        world_name=data["world_name"],
        game_profile=data["game_profile"],
        storage_provider=data.get("storage_provider", "onedrive"),
        world_id=data["world_id"],
        game_world_name=data.get("game_world_name") or data["world_name"],
        backups_to_keep=max(1, int(data.get("backups_to_keep", DEFAULT_BACKUPS_TO_KEEP))),
    )
