"""Updating the app from GitHub Releases, sharing each new build through the
players' group folders so only one player downloads it, and it spreads from
group to group through players who are in more than one.

At startup the launcher asks GitHub for the latest release: its version,
the build's download link and the build's SHA-256 hash (GitHub publishes it
as the asset's digest). If that version is newer than this one:

0. The update is held back if a friend in any of this player's groups is
   playing a world on an older app version (find_older_version_sessions):
   every claim records the app version that wrote it. Only a live session
   counts: an active claim whose heartbeat changes while it's watched (for
   up to the stale time, on this PC's clock), or one whose put-back failed.
   A stale claim (a crash) doesn't hold anything back. One busy group holds
   the update back for all of them.
1. A finished copy in any group's updates folder, named for that version,
   is used if its hash matches GitHub's.
2. Otherwise this player downloads the build from GitHub to a local temp
   file with their own name in it (never into the shared folder), and checks
   its hash. If a matching finished copy turned up in the shared folder in
   the meantime, the local file is deleted and that copy used. If not, the
   build is copied into the updates folder under a temporary name (again
   with the player's name in it), checked again, then renamed into place, so
   two friends downloading at once never see each other's half-written file.
   (prepare_update does this for one shared folder.)
3. The verified build is copied the same way into every other group's
   updates folder that doesn't have it yet (share_build), so friends in
   those groups don't download it again. prepare_update_for_groups runs
   steps 1 to 3.
4. The verified build replaces the installed exe (installation.py) and the
   app restarts.

Steps 1 to 4 run without asking when the config's silent_update setting is
true (the default). When it's false, the player is asked after step 0,
before anything is downloaded; no leaves them on their version until the
next start, and nothing is downloaded or copied into any group's folder.

Nothing is installed without a hash from GitHub that matches the build.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import installation
from .claims import STALE_AFTER_SECONDS, ClaimKind, is_superseded
from .shared_root import find_world_folders, safe_folder_name, updates_folder
from .world import open_world

# The app's GitHub repository ("owner/repo"), whose latest release is the update.
GITHUB_REPOSITORY = "noelGordon96/WorldTorch"
RELEASE_ASSET_NAME = "WorldTorch.exe"
SHARED_BUILD_PREFIX = "WorldTorch-"
REQUEST_TIMEOUT_SECONDS = 20
SHARED_BUILDS_TO_KEEP = 2
# How often claims are read again while watching older-version sessions.
OLDER_VERSION_POLL_SECONDS = 15
# A generic client name: no player or PC details go to GitHub.
USER_AGENT = "WorldTorch-updater"

_VERSION_PATTERN = re.compile(r"^(\d+(?:\.\d+)*)(?:[.-]?(dev|a|b|rc)(\d*))?$")
_PRE_RELEASE_ORDER = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4}


class UpdateError(Exception):
    """The update couldn't be checked, downloaded or installed, explained for the player."""


@dataclass(frozen=True)
class Release:
    version: str
    download_url: str
    sha256: str  # lowercase hex
    size: int


def is_configured(repository=GITHUB_REPOSITORY):
    return bool(repository) and repository != "OWNER/REPO" and re.fullmatch(r"[\w.-]+/[\w.-]+", repository)


def version_key(version):
    """A sortable key for a version like 1.2.0, 1.3.0rc1 or 0.1.0.dev0."""
    match = _VERSION_PATTERN.match(version.strip().lstrip("vV"))
    if match is None:
        raise UpdateError(f"{version!r} isn't a version number.")
    numbers = [int(part) for part in match.group(1).split(".")]
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers), _PRE_RELEASE_ORDER[match.group(2)], int(match.group(3) or 0)


def is_newer(candidate, current):
    return version_key(candidate) > version_key(current)


def fetch_latest_release(repository=GITHUB_REPOSITORY, open_url=urllib.request.urlopen):
    """The latest release on GitHub, or raise UpdateError."""
    if not is_configured(repository):
        raise UpdateError("No GitHub repository is set for updates yet.")
    request = urllib.request.Request(f"https://api.github.com/repos/{repository}/releases/latest",
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT})
    try:
        with open_url(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, ValueError) as error:
        raise UpdateError(f"Couldn't check GitHub for updates: {error}") from error
    version = str(data.get("tag_name", "")).strip().lstrip("vV")
    version_key(version)  # a tag that isn't a plain version is refused (it names files)
    asset = next((item for item in data.get("assets", []) if item.get("name") == RELEASE_ASSET_NAME), None)
    if asset is None:
        raise UpdateError(f"The latest release ({version}) has no {RELEASE_ASSET_NAME}.")
    digest = str(asset.get("digest") or "")
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise UpdateError(f"GitHub publishes no SHA-256 hash for {version}'s build, so it isn't installed.")
    url = str(asset.get("browser_download_url") or "")
    if not url.startswith("https://"):
        raise UpdateError(f"{version}'s build has no secure download link.")
    return Release(version=version, download_url=url, sha256=digest.split(":", 1)[1].lower(),
                   size=int(asset.get("size") or 0))


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _matches(path, release):
    try:
        return Path(path).is_file() and file_sha256(path) == release.sha256
    except OSError:
        return False


def shared_build_path(root, version):
    """The finished copy of a version's build in the shared root."""
    return updates_folder(root) / f"{SHARED_BUILD_PREFIX}{version}.exe"


def download_file(url, destination, open_url=urllib.request.urlopen):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with open_url(request, timeout=REQUEST_TIMEOUT_SECONDS) as response, open(destination, "wb") as file:
            shutil.copyfileobj(response, file, 1024 * 1024)
    except (OSError, urllib.error.URLError) as error:
        raise UpdateError(f"Couldn't download the new build: {error}") from error


def prepare_update(release, player_name, shared_root=None, download=download_file, temp_folder=None):
    """A verified copy of the release's build on this PC or in the shared
    root (see the module's description). Returns its Path."""
    shared = shared_build_path(shared_root, release.version) if shared_root is not None else None
    if shared is not None and _matches(shared, release):
        return shared

    player = _player_tag(player_name)
    local = Path(temp_folder or tempfile.gettempdir()) / f"{SHARED_BUILD_PREFIX}{release.version}-{player}.download"
    local.unlink(missing_ok=True)
    download(release.download_url, local)
    if not _matches(local, release):
        local.unlink(missing_ok=True)
        raise UpdateError(f"The downloaded build for {release.version} doesn't match GitHub's hash, so it wasn't "
                          "used.")
    if shared is None:
        return local

    if _matches(shared, release):  # a friend finished first
        local.unlink(missing_ok=True)
        return shared
    if _copy_into_shared(local, release, shared, player):
        local.unlink(missing_ok=True)
        return shared
    return local  # the shared folder can't be written right now: install from the local copy


def _player_tag(player_name):
    """The player's name as it goes into temporary file names."""
    return safe_folder_name(player_name).replace(" ", "_") or "player"


def _copy_into_shared(source, release, shared, player):
    """Copy a verified build to the shared path under a temporary name with
    the player's name in it, check it, then rename it into place. True if a
    matching finished copy is there afterwards (this one or a friend's)."""
    partial = shared.with_name(f".{SHARED_BUILD_PREFIX}{release.version}-{player}.partial")
    try:
        shared.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, partial)
        if not _matches(partial, release):
            raise UpdateError("The copy in the shared folder doesn't match GitHub's hash.")
        try:
            os.rename(partial, shared)
        except FileExistsError:
            pass  # a friend renamed theirs into place first
    except (OSError, UpdateError):
        partial.unlink(missing_ok=True)
        return False
    partial.unlink(missing_ok=True)
    return _matches(shared, release)


def find_shared_build(release, shared_roots):
    """A finished copy of the release's build, matching GitHub's hash, in any
    of the shared roots' updates folders, or None."""
    for root in shared_roots:
        shared = shared_build_path(root, release.version)
        if _matches(shared, release):
            return shared
    return None


def share_build(build_file, release, player_name, shared_roots):
    """Copy a verified build into every shared root's updates folder that
    doesn't have a matching copy yet, so it spreads to all the player's
    groups. Returns the roots it couldn't be copied into."""
    player = _player_tag(player_name)
    not_copied = []
    for root in shared_roots:
        shared = shared_build_path(root, release.version)
        if Path(build_file) == shared or _matches(shared, release):
            continue
        if not _copy_into_shared(build_file, release, shared, player):
            not_copied.append(root)
    return not_copied


def prepare_update_for_groups(release, player_name, shared_roots, download=download_file, temp_folder=None):
    """A verified copy of the release's build, shared into every group.

    Uses a finished copy from any group's updates folder if there is one;
    otherwise downloads it (prepare_update, through the first group's
    folder). Either way the build is then copied into the other groups'
    updates folders, and each folder's older builds are pruned.
    Returns (build path, roots the build couldn't be copied into).
    """
    shared_roots = list(shared_roots)
    build = find_shared_build(release, shared_roots)
    if build is None:
        build = prepare_update(release, player_name, shared_roots[0] if shared_roots else None,
                               download=download, temp_folder=temp_folder)
    not_copied = share_build(build, release, player_name, shared_roots)
    for root in shared_roots:
        prune_shared_builds(root)
    return build, not_copied


# --- Holding an update back --------------------------------------------------------


@dataclass(frozen=True)
class OlderVersionSession:
    """A friend playing a world on an app version older than the update."""

    group_root: Path
    world_name: str
    player_name: str
    app_version: str  # "" when their app predates recording versions


def _is_older_version(app_version, release_version):
    if not app_version:
        return True  # written before claims recorded their version
    try:
        return version_key(app_version) < version_key(release_version)
    except UpdateError:
        return True  # can't tell, so assume it's older


def _older_version_claims(shared_roots, release_version, own_player_id):
    """Active, not taken over, session claims by other players on an older app
    version, in every world of every root: {(world folder, player ID): (root, world, claim)}."""
    found = {}
    for root in shared_roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for folder in find_world_folders(root):
            try:
                world = open_world(folder)
                claims = world.read_claims().claims
            except (OSError, ValueError):
                continue
            for claim in claims:
                if (claim.is_active and claim.kind is ClaimKind.SESSION and claim.player_id != own_player_id
                        and not is_superseded(claim, claims)
                        and _is_older_version(claim.app_version, release_version)):
                    found[(str(folder).lower(), claim.player_id)] = (root, world, claim)
    return found


def find_older_version_sessions(shared_roots, release_version, own_player_id, watch_seconds=STALE_AFTER_SECONDS,
                                poll_seconds=OLDER_VERSION_POLL_SECONDS, sleep=time.sleep, clock=time.monotonic,
                                should_stop=lambda: False):
    """Live sessions, in any of the shared roots' worlds, by friends on an app
    version older than release_version. Any of them means: hold the update back.

    A claim whose put-back failed counts at once (it's never stale). Any other
    older-version claim is watched, on this PC's clock, for up to watch_seconds
    (the stale time): it counts once its heartbeat changes, and is ignored if it
    stays unchanged that long (a crashed session), is released or taken over,
    or its player moves to a newer version. Watching stops as soon as one
    counts. If should_stop() turns true (the app is closing), the claims still
    being watched are returned too, to be safe.
    Returns a list of OlderVersionSession; empty means nothing holds it back.
    """
    def session(entry):
        root, world, claim = entry
        return OlderVersionSession(root, world.world_name, claim.player_name, claim.app_version)

    watching = _older_version_claims(shared_roots, release_version, own_player_id)
    live = {key: entry for key, entry in watching.items() if entry[2].put_back_failed}
    for key in live:
        del watching[key]
    deadline = clock() + watch_seconds
    while watching and not live and clock() < deadline:
        if should_stop():
            return [session(entry) for entry in list(live.values()) + list(watching.values())]
        sleep(min(poll_seconds, max(0.0, deadline - clock())))
        current = _older_version_claims(shared_roots, release_version, own_player_id)
        for key, (_root, _world, claim) in list(watching.items()):
            now = current.get(key)
            if now is None:
                del watching[key]  # released, taken over, or on a newer version now
            elif now[2].heartbeat_count != claim.heartbeat_count or now[2].put_back_failed:
                live[key] = now
                del watching[key]
    return [session(entry) for entry in live.values()]


def install_update(build_file, release):
    """Replace the installed exe with the verified build, and record its
    version next to it. Returns the installed exe's path; start it and exit
    to finish the update."""
    if not installation.is_installed_copy():
        raise UpdateError("Only the installed app can update itself.")
    target = installation.installed_executable()
    incoming = target.with_name(f"{target.name}.new")
    shutil.copyfile(build_file, incoming)
    if not _matches(incoming, release):
        incoming.unlink(missing_ok=True)
        raise UpdateError("The build changed while it was copied, so it wasn't installed.")
    previous = installation.previous_executable()
    previous.unlink(missing_ok=True)
    os.replace(target, previous)  # the running exe can be moved aside, not overwritten
    try:
        os.replace(incoming, target)
    except OSError:
        os.replace(previous, target)  # put the running version back
        raise
    installation.record_installed_version(release.version)
    return target


def prune_shared_builds(shared_root, keep=SHARED_BUILDS_TO_KEEP):
    """Delete older builds from the shared updates folder, keeping the newest few."""
    folder = updates_folder(shared_root)
    builds = []
    for path in folder.glob(f"{SHARED_BUILD_PREFIX}*.exe"):
        try:
            builds.append((version_key(path.stem[len(SHARED_BUILD_PREFIX):]), path))
        except UpdateError:
            continue
    builds.sort(reverse=True)
    for _key, path in builds[keep:]:
        try:
            path.unlink()
        except OSError:
            pass
