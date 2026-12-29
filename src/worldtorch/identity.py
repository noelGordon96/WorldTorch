"""Who this install's player is.

Stored locally in AppData, in this install's config (app_config.py), never in
the shared folder: a synced identity would make every player the same player.
Each install is its own player.

The player has one player ID, and a default name (load_identity). A group
can have a name of its own for the player (SharedGroup.player_name): in that
group's worlds, claims and logs carry it instead (identity_for_group,
identity_for_world).
"""

import re
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from .app_config import (
    APP_HOME_ENVIRONMENT_VARIABLE, app_home_folder, config_path, load_groups, read_config, same_folder, write_config,
)

PLAYER_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")

__all__ = ["APP_HOME_ENVIRONMENT_VARIABLE", "Identity", "app_home_folder", "create_identity", "identity_for_group",
           "identity_for_world", "identity_path", "load_identity", "rename_player"]


@dataclass(frozen=True)
class Identity:
    player_id: str
    player_name: str


def identity_path():
    """The file holding the identity: this install's config."""
    return config_path()


def load_identity():
    """Return this install's Identity, or None if it hasn't been created yet."""
    data = read_config()
    player_id = data.get("player_id")
    if not player_id:
        return None
    if not PLAYER_ID_PATTERN.match(player_id):
        raise ValueError(f"{identity_path()} holds an invalid player ID: {player_id!r}")
    return Identity(player_id=player_id, player_name=data["player_name"])


def create_identity(player_name):
    """Create and save a new identity with a random player ID."""
    player_name = player_name.strip()
    if not player_name:
        raise ValueError("Player name can't be empty.")
    if read_config().get("player_id"):
        raise FileExistsError(f"An identity already exists in {identity_path()}.")
    identity = Identity(player_id=uuid.uuid4().hex, player_name=player_name)
    write_config(player_id=identity.player_id, player_name=identity.player_name)
    return identity


def identity_for_group(identity, group):
    """The identity the player has in the group (a SharedGroup, or None):
    the same player ID, with the group's player name if it has one, else
    the default name."""
    if group is None or not group.player_name:
        return identity
    return replace(identity, player_name=group.player_name)


def identity_for_world(identity, world_folder, groups=None):
    """The identity the player has in the world in world_folder: as in the
    group whose shared folder holds it (<group>/<Game>/<World>), from groups,
    or the config's groups if not given. The default name if it's in none."""
    root = Path(world_folder).parent.parent
    groups = load_groups() if groups is None else groups
    return identity_for_group(identity, next((group for group in groups if same_folder(group.path, root)), None))


def rename_player(new_name):
    """Change this install's player name: the default name, used in every
    group without a name of its own. The player ID stays the same."""
    identity = load_identity()
    if identity is None:
        raise FileNotFoundError("No identity yet. Create one first.")
    new_name = new_name.strip()
    if not new_name:
        raise ValueError("Player name can't be empty.")
    write_config(player_id=identity.player_id, player_name=new_name)
    return Identity(identity.player_id, new_name)
