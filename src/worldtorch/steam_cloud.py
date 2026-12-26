"""Finding Steam cloud worlds, which the app can't share.

Some games (Valheim) let a world be a "cloud" world kept in Steam's own
folder, Steam\\userdata\\<account>\\<app ID>\\remote, instead of the save
folder the app copies from. A cloud world is never put back, so the player
must move it to local in the game first. See the game profile's
save.steam_cloud_folder.
"""

from pathlib import Path

try:
    import winreg
except ImportError:  # not Windows
    winreg = None

_STEAM_REGISTRY_KEY = r"Software\Valve\Steam"


def steam_folder():
    """Steam's install folder from the registry, or None if Steam isn't found."""
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _STEAM_REGISTRY_KEY) as key:
            value, _type = winreg.QueryValueEx(key, "SteamPath")
    except OSError:
        return None
    folder = Path(value)
    return folder if folder.is_dir() else None


def find_steam_cloud_worlds(profile, game_world_name, steam_root=None):
    """Folders where this world exists as a Steam cloud world (one per Steam
    account on this PC that has it), holding at least one file. Empty if
    none, if Steam isn't found, or if the profile doesn't say where to look."""
    relative = profile.steam_cloud_folder_name(game_world_name)
    if relative is None or profile.steam_app_id is None:
        return []
    root = Path(steam_root) if steam_root is not None else steam_folder()
    if root is None:
        return []
    userdata = root / "userdata"
    if not userdata.is_dir():
        return []
    found = []
    for account in sorted(userdata.iterdir()):
        candidate = account / str(profile.steam_app_id) / "remote" / relative
        try:
            if candidate.is_dir() and any(path.is_file() for path in candidate.iterdir()):
                found.append(candidate)
        except OSError:
            continue
    return found
