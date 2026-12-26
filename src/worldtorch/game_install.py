"""Finding a game's installed exe and Steam's artwork for it on this PC.

The app ships no game artwork: each game's icon is read from the game's own
exe on the player's machine. For a Steam game the exe is found through
Steam's library list (steamapps\\libraryfolders.vdf), then the game's app
manifest (appmanifest_<app ID>.acf), which names its install folder under
steamapps\\common. The profile's process_name is the exe's file name.

The game's pictures (the wide hero image, header, capsule and logo) come
from Steam's own library cache on this PC (appcache\\librarycache), which
Steam fills for the games in the player's library. They're only read there,
never copied anywhere.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from .steam_cloud import steam_folder

# "key"   "value" pairs in Valve's text format (KeyValues), with \\ escapes.
_KEY_VALUE_PATTERN = re.compile(r'"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"')
# How deep inside the install folder to look for the exe.
_SEARCH_DEPTH = 3
# Steam's cached pictures for a game: newer Steam keeps them in
# librarycache\<app ID>\ (often one subfolder each), older Steam as
# librarycache\<app ID>_<name> files. First name found wins.
_ARTWORK_FILE_NAMES = {
    "hero": ("library_hero.jpg", "library_hero.png"),
    "header": ("library_header.jpg", "header.jpg", "library_header.png"),
    "capsule": ("library_capsule.jpg", "library_600x900.jpg", "library_600x900_2x.jpg"),
    "logo": ("logo.png",),
}


@dataclass(frozen=True)
class SteamArtwork:
    """Steam's cached pictures for a game on this PC. Any may be None."""
    hero: Path | None = None     # wide background (about 3840 x 1240)
    header: Path | None = None   # small wide banner (460 x 215)
    capsule: Path | None = None  # tall cover (600 x 900)
    logo: Path | None = None     # the game's title logo, transparent PNG

    @property
    def background(self):
        """The best wide picture for a banner, or None."""
        return self.hero or self.header


def _read_key_values(path):
    """Every (key, value) pair in a Valve text file, in order, keys lowercased.
    Empty if the file can't be read."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [(key.lower(), value.replace("\\\\", "\\")) for key, value in _KEY_VALUE_PATTERN.findall(text)]


def steam_library_folders(steam_root=None):
    """Steam's library folders on this PC (each holding a steamapps folder),
    Steam's own folder first. Empty if Steam isn't found."""
    root = Path(steam_root) if steam_root is not None else steam_folder()
    if root is None:
        return []
    folders = [root]
    for key, value in _read_key_values(root / "steamapps" / "libraryfolders.vdf"):
        if key == "path" and value:
            folders.append(Path(value))
    unique = {}
    for folder in folders:
        unique.setdefault(str(folder).lower().rstrip("\\/"), folder)
    return [folder for folder in unique.values() if (folder / "steamapps").is_dir()]


def _find_file(folder, file_name, depth):
    """The first file called file_name (ignoring case) in folder or its
    subfolders up to depth levels down, or None."""
    wanted = file_name.lower()
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return None
    for entry in entries:
        if entry.name.lower() == wanted and entry.is_file():
            return entry
    if depth <= 0:
        return None
    for entry in entries:
        if entry.is_dir():
            found = _find_file(entry, file_name, depth - 1)
            if found is not None:
                return found
    return None


def find_game_executable(profile, steam_root=None):
    """The game's installed exe on this PC, or None if it can't be found
    (not a Steam game, Steam not found, or the game isn't installed)."""
    if profile.steam_app_id is None:
        return None
    for library in steam_library_folders(steam_root):
        manifest = library / "steamapps" / f"appmanifest_{profile.steam_app_id}.acf"
        install_folder_name = next((value for key, value in _read_key_values(manifest) if key == "installdir"), None)
        if not install_folder_name or re.search(r"[\\/:]|\.\.", install_folder_name):
            continue
        install_folder = library / "steamapps" / "common" / install_folder_name
        if install_folder.is_dir():
            found = _find_file(install_folder, profile.process_name, _SEARCH_DEPTH)
            if found is not None:
                return found
    return None


def find_steam_artwork(profile, steam_root=None):
    """Steam's cached pictures for the game on this PC, or None if there are
    none (not a Steam game, Steam not found, or nothing cached)."""
    if profile.steam_app_id is None:
        return None
    root = Path(steam_root) if steam_root is not None else steam_folder()
    if root is None:
        return None
    cache = root / "appcache" / "librarycache"
    app_id = str(profile.steam_app_id)
    found = {}
    for kind, names in _ARTWORK_FILE_NAMES.items():
        for name in names:
            path = _find_file(cache / app_id, name, 1)
            if path is None and (cache / f"{app_id}_{name}").is_file():
                path = cache / f"{app_id}_{name}"
            if path is not None:
                found[kind] = path
                break
    return SteamArtwork(**found) if found else None
