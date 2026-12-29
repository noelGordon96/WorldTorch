"""Tests for this install's config, the shared root layout, the local
install and the updater.

Run from the repo folder:  python -m unittest discover tests
"""

import hashlib
import io
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from worldtorch import app_config, installation, updater
from worldtorch.app_config import APP_HOME_ENVIRONMENT_VARIABLE
from worldtorch.claims import Claim, ClaimKind, ClaimState
from worldtorch.identity import create_identity, load_identity, rename_player
from worldtorch.profiles import load_profile
from worldtorch.shared_root import (
    GroupFolderRenameError, find_world_folders, game_folder, group_folder_name, group_name_from_folder,
    is_shared_root, prepare_shared_root, read_group_name, rename_shared_root, updates_folder, world_folder,
)
from worldtorch.world import create_world


class TemporaryHomeTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "app_home"
        environment = mock.patch.dict(os.environ, {APP_HOME_ENVIRONMENT_VARIABLE: str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)


class ConfigTests(TemporaryHomeTestCase):
    def test_identity_and_groups_share_one_config(self):
        self.assertIsNone(load_identity())
        self.assertEqual(app_config.load_groups(), [])
        identity = create_identity("Noel")
        app_config.add_group("Shared", self.root / "Shared")
        renamed = rename_player("Noel B")
        self.assertEqual(renamed.player_id, identity.player_id)
        data = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(data["player_name"], "Noel B")
        self.assertEqual(Path(data["groups"][0]["path"]), self.root / "Shared")
        with self.assertRaises(FileExistsError):
            create_identity("Someone")

    def test_identity_from_an_earlier_build_is_carried_over(self):
        self.home.mkdir()
        player_id = uuid.uuid4().hex
        (self.home / "identity.json").write_text(json.dumps(
            {"format_version": 1, "player_id": player_id, "player_name": "Old"}), encoding="utf-8")
        self.assertEqual(load_identity().player_id, player_id)
        app_config.add_group("Shared", self.root / "Shared")
        data = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(data["player_id"], player_id)
        self.assertEqual(load_identity().player_name, "Old")

    def test_groups_are_kept_with_name_and_path(self):
        self.assertEqual(app_config.load_groups(), [])
        family, friends = self.root / "WorldTorch (Our Family)", self.root / "WorldTorch (Work Friends)"
        app_config.add_group("Our Family", family)
        groups = app_config.add_group("Work Friends", friends)
        self.assertEqual(groups, [app_config.SharedGroup("Our Family", family),
                                  app_config.SharedGroup("Work Friends", friends)])
        self.assertEqual(app_config.load_groups(), groups)
        data = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(data["groups"][0], {"name": "Our Family", "path": str(family), "nickname": "",
                                             "player_name": ""})
        with self.assertRaises(ValueError):  # names tell the groups' worlds apart, so no two alike
            app_config.add_group("our family", self.root / "Elsewhere")
        renamed = app_config.add_group("The Family", family)  # same folder: renamed, not added twice
        self.assertEqual([group.name for group in renamed], ["Work Friends", "The Family"])
        with self.assertRaises(ValueError):
            app_config.add_group("Relative", "relative")

    def test_forgetting_a_group_keeps_the_others_and_its_folder(self):
        family = prepare_shared_root(self.root / "WorldTorch (Our Family)", "Our Family")
        friends = self.root / "WorldTorch (Work Friends)"
        app_config.add_group("Our Family", family)
        app_config.add_group("Work Friends", friends)
        groups = app_config.remove_group(Path(str(family).upper()))  # the same folder, however it's written
        self.assertEqual(groups, [app_config.SharedGroup("Work Friends", friends)])
        self.assertEqual(app_config.load_groups(), groups)
        self.assertTrue(is_shared_root(family))  # its shared folder isn't touched
        self.assertEqual(app_config.remove_group(friends), [])
        self.assertEqual(app_config.load_groups(), [])

    def _without_home_overrides(self, appdata):
        environment = {key: value for key, value in os.environ.items()
                       if key not in (APP_HOME_ENVIRONMENT_VARIABLE, "OFFLINE_GAME_SERVER_HOME")}
        environment["APPDATA"] = str(appdata)
        return mock.patch.dict(os.environ, environment, clear=True)

    def test_the_folder_from_before_the_rename_becomes_worldtorchs(self):
        appdata = self.root / "AppData"
        legacy = appdata / "OfflineGameServer"
        legacy.mkdir(parents=True)
        player_id = uuid.uuid4().hex
        (legacy / "config.json").write_text(json.dumps(
            {"format_version": 1, "player_id": player_id, "player_name": "Noel"}), encoding="utf-8")
        with self._without_home_overrides(appdata):
            self.assertEqual(app_config.app_home_folder(), appdata / "WorldTorch")
            self.assertEqual(load_identity().player_id, player_id)  # the identity carries over
        self.assertFalse(legacy.exists())
        self.assertTrue((appdata / "WorldTorch" / "config.json").is_file())

    def test_a_new_install_uses_the_worldtorch_folder(self):
        appdata = self.root / "AppData"
        appdata.mkdir()
        with self._without_home_overrides(appdata):
            self.assertEqual(app_config.app_home_folder(), appdata / "WorldTorch")
            with mock.patch.dict(os.environ, {"OFFLINE_GAME_SERVER_HOME": str(self.root / "second")}):
                self.assertEqual(app_config.app_home_folder(), self.root / "second")  # the old variable still works
        self.assertEqual(APP_HOME_ENVIRONMENT_VARIABLE, "WORLDTORCH_HOME")

    def test_a_group_can_be_pointed_at_a_renamed_folder(self):
        old, friends = self.root / "WorldTorch (Old)", self.root / "WorldTorch (Work Friends)"
        app_config.add_group("Old", old)
        app_config.add_group("Work Friends", friends)
        groups = app_config.move_group_folder(old, self.root / "WorldTorch (New)")
        self.assertEqual(groups, [app_config.SharedGroup("Old", self.root / "WorldTorch (New)"),
                                  app_config.SharedGroup("Work Friends", friends)])  # same name, same place
        self.assertEqual(app_config.load_groups(), groups)
        with self.assertRaises(ValueError):
            app_config.move_group_folder(self.root / "Not a group", self.root / "Elsewhere")
        with self.assertRaises(ValueError):  # never onto another group's folder
            app_config.move_group_folder(self.root / "WorldTorch (New)", Path(str(friends).upper()))
        self.assertEqual(app_config.load_groups(), groups)

    def test_a_group_has_a_nickname_and_a_player_name_of_its_own(self):
        family, friends = self.root / "WorldTorch (Our Family)", self.root / "WorldTorch (Work Friends)"
        app_config.add_group("Our Family", family)
        app_config.add_group("Work Friends", friends)
        groups = app_config.set_group_nickname(family, "Family")
        self.assertEqual([group.display_name for group in groups], ["Family", "Work Friends"])
        self.assertEqual(groups[0].name, "Our Family")  # the name for everyone stays
        with self.assertRaises(ValueError):  # two groups can't be called the same on this PC
            app_config.set_group_nickname(friends, "family")
        with self.assertRaises(ValueError):
            app_config.rename_group(friends, "Family")
        app_config.rename_group(family, "Work Friends")  # its nickname is what it's called here, so that's free
        groups = app_config.set_group_player_name(friends, "  Noel at work ")
        self.assertEqual(groups[1].player_name, "Noel at work")
        moved = app_config.move_group_folder(friends, self.root / "WorldTorch (Moved)")[1]
        self.assertEqual((moved.nickname, moved.player_name), ("", "Noel at work"))  # kept when the folder moves
        readded = app_config.add_group("Work Friends", self.root / "WorldTorch (Moved)")[1]
        self.assertEqual(readded.player_name, "Noel at work")  # and when it's added again
        with self.assertRaises(ValueError):  # without its nickname it'd be called "Work Friends" too
            app_config.set_group_nickname(family, "")
        self.assertEqual(app_config.set_group_nickname(family, " Kin ")[0].display_name, "Kin")

    def test_a_local_rename_from_before_nicknames_becomes_the_nickname(self):
        family = prepare_shared_root(self.root / "WorldTorch (Our Family)", "Our Family")
        unnamed = prepare_shared_root(self.root / "WorldTorch (Shared)")  # a marker without a name
        app_config.write_config(groups=[{"name": "Family", "path": str(family)},  # renamed on this PC only
                                        {"name": "Shared", "path": str(unnamed)}])
        self.assertEqual(app_config.load_groups(), [app_config.SharedGroup("Our Family", family, nickname="Family"),
                                                    app_config.SharedGroup("Shared", unnamed)])
        app_config.save_groups(app_config.load_groups())
        from worldtorch.shared_root import _write_marker_group_name
        _write_marker_group_name(family, "Renamed Later")  # once saved, it isn't worked out again
        self.assertEqual(app_config.load_groups()[0], app_config.SharedGroup("Our Family", family, nickname="Family"))

    def test_the_player_has_the_groups_own_name_in_its_worlds(self):
        from worldtorch.identity import identity_for_group, identity_for_world
        identity = create_identity("Noel")
        family, friends = self.root / "WorldTorch (Our Family)", self.root / "WorldTorch (Work Friends)"
        app_config.add_group("Our Family", family)
        app_config.add_group("Work Friends", friends)
        app_config.set_group_player_name(friends, "Noel B")
        at_work = identity_for_world(identity, friends / "Valheim" / "Coast")
        self.assertEqual((at_work.player_id, at_work.player_name), (identity.player_id, "Noel B"))
        self.assertEqual(identity_for_world(identity, family / "Valheim" / "Coast"), identity)  # the default name
        self.assertEqual(identity_for_world(identity, self.root / "Elsewhere" / "Valheim" / "Coast"), identity)
        self.assertEqual(identity_for_group(identity, None), identity)

    def test_silent_update_and_the_game_launch_timeout_can_be_set(self):
        self.assertTrue(app_config.silent_update())
        app_config.set_silent_update(False)
        self.assertFalse(app_config.silent_update())
        self.assertEqual(app_config.game_start_timeout_minutes(), 2)
        app_config.set_game_start_timeout_minutes(5)
        self.assertEqual(app_config.game_start_timeout_minutes(), 5)
        for wrong in (0, 31, 2.5, "5", True):
            with self.assertRaises(ValueError):
                app_config.set_game_start_timeout_minutes(wrong)
        for written in (0, 2.5, "5", None, 100):  # edited by hand: anything unusable means the default
            app_config.write_config(game_start_timeout_minutes=written)
            self.assertEqual(app_config.game_start_timeout_minutes(), 2)

    def test_a_single_group_config_from_an_earlier_build_is_one_group(self):
        legacy = prepare_shared_root(self.root / "WorldTorch (Shared)")
        app_config.write_config(shared_root=str(legacy))  # how a single-group build saved it
        self.assertEqual(app_config.load_groups(), [app_config.SharedGroup("Shared", legacy)])
        groups = app_config.add_group("Our Family", self.root / "WorldTorch (Our Family)")
        self.assertEqual([group.name for group in groups], ["Shared", "Our Family"])


class SharedRootTests(TemporaryHomeTestCase):
    def setUp(self):
        super().setUp()
        self.profile = load_profile("valheim")
        self.shared = prepare_shared_root(self.root / "Shared")

    def test_group_folder_and_marker(self):
        self.assertEqual(group_folder_name("Our Family"), "WorldTorch (Our Family)")
        self.assertEqual(group_folder_name("Mum/Dad?"), "WorldTorch (MumDad)")
        with self.assertRaises(ValueError):
            group_folder_name(" : ")
        folder = prepare_shared_root(self.root / group_folder_name("Our Family"), "Our Family")
        self.assertEqual(read_group_name(folder), "Our Family")
        prepare_shared_root(folder, "Someone Else")  # an existing marker is left alone
        self.assertEqual(read_group_name(folder), "Our Family")
        self.assertIsNone(read_group_name(self.shared))  # made without a name
        self.assertEqual(group_name_from_folder(folder), "Our Family")
        self.assertEqual(group_name_from_folder(self.shared), "Shared")

    def test_layout_and_finding_worlds(self):
        self.assertTrue(is_shared_root(self.shared))
        self.assertEqual(game_folder(self.shared, self.profile), self.shared / "Valheim")
        folder = world_folder(self.shared, self.profile, "Viking: Coast")
        self.assertEqual(folder, self.shared / "Valheim" / "Viking Coast")
        create_world(folder, "Viking: Coast", "valheim", game_world_name="Viking")
        create_world(world_folder(self.shared, self.profile, "Ashlands"), "Ashlands", "valheim")
        updates_folder(self.shared).mkdir()
        (self.shared / "Valheim" / "not a world").mkdir()
        self.assertEqual(find_world_folders(self.shared),
                         [self.shared / "Valheim" / "Ashlands", self.shared / "Valheim" / "Viking Coast"])
        self.assertEqual(find_world_folders(self.root / "missing"), [])

    def test_renaming_a_groups_folder_keeps_its_worlds(self):
        root = prepare_shared_root(self.root / "WorldTorch (Old)", "Old")
        world = create_world(world_folder(root, self.profile, "Coast"), "Coast", "valheim")
        world.write_own_claim(Claim(player_id=uuid.uuid4().hex, player_name="Noel", kind=ClaimKind.SESSION,
                                    state=ClaimState.RELEASED))

        renamed = rename_shared_root(root, "New Name")
        self.assertEqual(renamed, self.root / "WorldTorch (New Name)")
        self.assertFalse(root.exists())
        self.assertTrue(is_shared_root(renamed))
        self.assertEqual(read_group_name(renamed), "New Name")  # the marker and the folder match
        moved = renamed / "Valheim" / "Coast"
        self.assertEqual(find_world_folders(renamed), [moved])  # found by scanning, nothing to repoint

    def test_a_folder_already_named_to_match_only_gets_its_marker_updated(self):
        root = prepare_shared_root(self.root / "WorldTorch (Shared)")  # a marker without a name
        world = create_world(world_folder(root, self.profile, "Coast"), "Coast", "valheim")
        world.write_own_claim(Claim(player_id=uuid.uuid4().hex, player_name="Chris", kind=ClaimKind.SESSION,
                                    state=ClaimState.ACTIVE))  # the folder isn't renamed, so this doesn't matter
        self.assertEqual(rename_shared_root(root, "Shared"), root)
        self.assertEqual(read_group_name(root), "Shared")
        marker = json.loads((root / "worldtorch.json").read_text(encoding="utf-8"))
        self.assertIn("about", marker)  # the rest of the marker is kept

    def test_a_shared_root_from_before_the_rename_still_works(self):
        root = self.root / "WorldTorch (Old Build)"
        root.mkdir()
        legacy = root / "offline_game_server.json"
        legacy.write_text(json.dumps({"format_version": 1, "about": "x", "group_name": "Old Build"}),
                          encoding="utf-8")
        self.assertTrue(is_shared_root(root))
        self.assertEqual(read_group_name(root), "Old Build")
        prepare_shared_root(root, "Someone Else")  # its marker is left as it is: no second one is made
        self.assertFalse((root / "worldtorch.json").exists())
        self.assertEqual(rename_shared_root(root, "Old Build"), root)  # written where it is
        renamed = rename_shared_root(root, "Newer")
        self.assertEqual(read_group_name(renamed), "Newer")
        self.assertTrue((renamed / "offline_game_server.json").is_file())  # still under its old name

    def test_new_shared_roots_get_the_worldtorch_marker(self):
        root = prepare_shared_root(self.root / "WorldTorch (New)", "New")
        self.assertTrue((root / "worldtorch.json").is_file())
        self.assertFalse((root / "offline_game_server.json").exists())
        self.assertIn("WorldTorch", json.loads((root / "worldtorch.json").read_text(encoding="utf-8"))["about"])

    def test_a_groups_folder_isnt_renamed_while_a_world_is_claimed_or_the_name_is_taken(self):
        root = prepare_shared_root(self.root / "WorldTorch (Old)", "Old")
        world = create_world(world_folder(root, self.profile, "Coast"), "Coast", "valheim")
        claim = Claim(player_id=uuid.uuid4().hex, player_name="Chris", kind=ClaimKind.SESSION,
                      state=ClaimState.ACTIVE)
        world.write_own_claim(claim)
        with self.assertRaises(GroupFolderRenameError) as caught:
            rename_shared_root(root, "New")
        self.assertIn("Coast", str(caught.exception))
        self.assertEqual(read_group_name(root), "Old")  # refused before anything changed
        world.claim_path(claim.player_id).unlink()

        (self.root / "WorldTorch (Taken)").mkdir()
        with self.assertRaises(GroupFolderRenameError):
            rename_shared_root(root, "Taken")
        with mock.patch("worldtorch.shared_root.os.rename", side_effect=PermissionError(5, "Access is denied")):
            with self.assertRaises(GroupFolderRenameError) as caught:
                rename_shared_root(root, "New")
        self.assertIn("Find it", str(caught.exception))  # OneDrive refused: rename it there, then reconnect
        self.assertTrue(root.is_dir())
        self.assertEqual(read_group_name(root), "Old")  # the marker's old name is put back, so the two still match



class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exception):
        self.close()


def release_json(version="1.2.0", build=b"new build", digest=None):
    digest = digest or "sha256:" + hashlib.sha256(build).hexdigest()
    return json.dumps({"tag_name": f"v{version}", "assets": [
        {"name": "notes.txt", "browser_download_url": "https://example.invalid/notes.txt"},
        {"name": updater.RELEASE_ASSET_NAME, "browser_download_url": "https://example.invalid/build.exe",
         "digest": digest, "size": len(build)},
    ]}).encode("utf-8")


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.shared = prepare_shared_root(self.root / "Shared")
        self.temp = self.root / "temp"
        self.temp.mkdir()
        self.build = b"new build"
        self.release = updater.Release("1.2.0", "https://example.invalid/build.exe",
                                       hashlib.sha256(self.build).hexdigest(), len(self.build))
        self.downloads = []

    def download(self, url, destination, content=None):
        self.downloads.append(Path(destination))
        Path(destination).write_bytes(self.build if content is None else content)

    def test_versions(self):
        self.assertTrue(updater.is_newer("0.1.0", "0.1.0.dev0"))
        self.assertTrue(updater.is_newer("1.10.0", "1.9.3"))
        self.assertTrue(updater.is_newer("1.0.0", "1.0.0rc2"))
        self.assertFalse(updater.is_newer("1.0", "1.0.0"))
        with self.assertRaises(updater.UpdateError):
            updater.version_key("1.0/../../x")
        self.assertFalse(updater.is_configured("OWNER/REPO"))
        self.assertTrue(updater.is_configured("someone/some-repo"))

    def test_reads_the_latest_release(self):
        def open_url(request, timeout):
            self.assertEqual(request.get_header("User-agent"), updater.USER_AGENT)
            return FakeResponse(release_json())

        release = updater.fetch_latest_release("someone/repo", open_url=open_url)
        self.assertEqual(release, self.release)
        with self.assertRaises(updater.UpdateError):  # no hash published: never installed
            updater.fetch_latest_release("someone/repo", open_url=lambda request, timeout: FakeResponse(
                release_json(digest="nothing")))
        with self.assertRaises(updater.UpdateError):
            updater.fetch_latest_release("OWNER/REPO", open_url=open_url)

    def test_first_player_downloads_locally_then_shares_it(self):
        build = updater.prepare_update(self.release, "Noel", self.shared, download=self.download,
                                       temp_folder=self.temp)
        self.assertEqual(build, updater.shared_build_path(self.shared, "1.2.0"))
        self.assertEqual(build.read_bytes(), self.build)
        self.assertEqual(len(self.downloads), 1)
        self.assertIn("Noel", self.downloads[0].name)
        self.assertEqual(self.downloads[0].parent, self.temp)  # never downloaded into the shared folder
        self.assertFalse(self.downloads[0].exists())  # the local temp is gone once shared
        self.assertEqual(list(updates_folder(self.shared).glob(".*")), [])  # no partial copy left

        # The next player uses the shared copy without downloading.
        again = updater.prepare_update(self.release, "Chris", self.shared, download=self.download,
                                       temp_folder=self.temp)
        self.assertEqual(again, build)
        self.assertEqual(len(self.downloads), 1)

    def test_a_friend_finishing_first_wins(self):
        shared = updater.shared_build_path(self.shared, "1.2.0")

        def download_while_a_friend_finishes(url, destination):
            self.download(url, destination)
            shared.parent.mkdir(parents=True, exist_ok=True)
            shared.write_bytes(self.build)

        build = updater.prepare_update(self.release, "Noel", self.shared, download=download_while_a_friend_finishes,
                                       temp_folder=self.temp)
        self.assertEqual(build, shared)
        self.assertFalse(self.downloads[0].exists())

    def test_a_bad_download_or_bad_shared_copy_is_never_used(self):
        shared = updater.shared_build_path(self.shared, "1.2.0")
        shared.parent.mkdir(parents=True)
        shared.write_bytes(b"tampered")
        with self.assertRaises(updater.UpdateError):
            updater.prepare_update(self.release, "Noel", self.shared, temp_folder=self.temp,
                                   download=lambda url, destination: self.download(url, destination, b"bad"))
        self.assertEqual(list(self.temp.iterdir()), [])
        self.assertEqual(shared.read_bytes(), b"tampered")  # never trusted, never replaced by a bad build

    def test_without_a_shared_root_the_local_copy_is_used(self):
        build = updater.prepare_update(self.release, "Noel", None, download=self.download, temp_folder=self.temp)
        self.assertEqual(build.parent, self.temp)
        self.assertEqual(build.read_bytes(), self.build)

    def test_the_build_spreads_into_every_group(self):
        family = prepare_shared_root(self.root / "WorldTorch (Family)")
        friends = prepare_shared_root(self.root / "WorldTorch (Friends)")
        roots = [self.shared, family, friends]
        build, not_copied = updater.prepare_update_for_groups(self.release, "Noel", roots, download=self.download,
                                                              temp_folder=self.temp)
        self.assertEqual(not_copied, [])
        self.assertEqual(len(self.downloads), 1)
        self.assertEqual(build, updater.shared_build_path(self.shared, "1.2.0"))
        for root in roots:
            self.assertEqual(updater.shared_build_path(root, "1.2.0").read_bytes(), self.build)
            self.assertEqual(list(updates_folder(root).glob(".*")), [])  # no partial copy left

    def test_a_copy_in_any_group_is_used_and_shared_on(self):
        family = prepare_shared_root(self.root / "WorldTorch (Family)")
        # A friend in the second group already fetched it.
        updates_folder(family).mkdir()
        updater.shared_build_path(family, "1.2.0").write_bytes(self.build)
        build, not_copied = updater.prepare_update_for_groups(self.release, "Noel", [self.shared, family],
                                                              download=self.download, temp_folder=self.temp)
        self.assertEqual(self.downloads, [])
        self.assertEqual(build, updater.shared_build_path(family, "1.2.0"))
        self.assertEqual(updater.shared_build_path(self.shared, "1.2.0").read_bytes(), self.build)
        self.assertEqual(not_copied, [])

    def test_a_group_that_cant_be_written_is_reported(self):
        family = prepare_shared_root(self.root / "WorldTorch (Family)")
        build = self.temp / "verified.exe"
        build.write_bytes(self.build)
        real_copy = updater.shutil.copyfile

        def copy_refused_for_family(source, target):
            if str(target).startswith(str(family)):
                raise PermissionError(13, "refused")
            return real_copy(source, target)

        with mock.patch.object(updater.shutil, "copyfile", side_effect=copy_refused_for_family):
            not_copied = updater.share_build(build, self.release, "Noel", [self.shared, family])
        self.assertEqual(not_copied, [family])
        self.assertTrue(updater.shared_build_path(self.shared, "1.2.0").is_file())
        self.assertEqual(list(updates_folder(family).glob("*")), [])

    def test_prunes_old_shared_builds(self):
        folder = updates_folder(self.shared)
        folder.mkdir()
        for version in ("1.0.0", "1.1.0", "1.2.0"):
            (folder / f"WorldTorch-{version}.exe").write_bytes(b"x")
        updater.prune_shared_builds(self.shared)
        self.assertEqual(sorted(path.name for path in folder.iterdir()),
                         ["WorldTorch-1.1.0.exe", "WorldTorch-1.2.0.exe"])

    def test_installs_over_the_installed_copy(self):
        installed = self.root / "Programs" / "WorldTorch.exe"
        installed.parent.mkdir()
        installed.write_bytes(b"old build")
        new_build = self.temp / "build.exe"
        new_build.write_bytes(self.build)
        with mock.patch.object(installation, "installed_executable", return_value=installed), \
                mock.patch.object(installation, "is_installed_copy", return_value=True):
            self.assertEqual(updater.install_update(new_build, self.release), installed)
            self.assertEqual(installed.read_bytes(), self.build)
            self.assertEqual(installation.previous_executable().read_bytes(), b"old build")
            self.assertEqual(installation.installed_version(), self.release.version)  # recorded for the next check
        with mock.patch.object(installation, "is_installed_copy", return_value=False):
            with self.assertRaises(updater.UpdateError):
                updater.install_update(new_build, self.release)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.on_sleep = None  # called after each sleep, to change claims while watching

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(seconds, 1.0)
        if self.on_sleep is not None:
            self.on_sleep()


class OlderVersionHoldBackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.profile = load_profile("valheim")
        self.family = prepare_shared_root(self.root / "WorldTorch (Family)", "Family")
        self.friends = prepare_shared_root(self.root / "WorldTorch (Friends)", "Friends")
        self.world = create_world(world_folder(self.friends, self.profile, "Coast"), "Coast", "valheim")
        self.me = uuid.uuid4().hex
        self.chris = uuid.uuid4().hex
        self.clock = FakeClock()

    def write_claim(self, player_id, app_version, heartbeat_count=0, **changes):
        """Write a claim file as an app of app_version would."""
        fields = {"state": ClaimState.ACTIVE, **changes}
        claim = Claim(player_id=player_id, player_name="Chris", kind=ClaimKind.SESSION,
                      heartbeat_count=heartbeat_count, **fields)
        data = claim.to_json_data()
        if app_version is None:
            del data["app_version"]  # written before versions were recorded
        else:
            data["app_version"] = app_version
        self.world.claims_folder.mkdir(exist_ok=True)
        self.world.claim_path(player_id).write_text(json.dumps(data), encoding="utf-8")

    def find(self, release_version="1.2.0"):
        return updater.find_older_version_sessions([self.family, self.friends], release_version, self.me,
                                                   sleep=self.clock.sleep, clock=self.clock)

    def test_claims_record_the_app_version(self):
        from worldtorch import __version__
        claim = Claim(player_id=self.chris, player_name="Chris", kind=ClaimKind.SESSION, state=ClaimState.ACTIVE)
        self.world.write_own_claim(claim)
        self.assertEqual(self.world.read_own_claim(self.chris).app_version, __version__)
        self.write_claim(self.chris, None)
        self.assertEqual(self.world.read_own_claim(self.chris).app_version, "")

    def test_a_live_session_on_an_older_version_holds_the_update_back(self):
        self.write_claim(self.chris, "1.1.0", heartbeat_count=4)
        self.clock.on_sleep = lambda: self.write_claim(self.chris, "1.1.0", heartbeat_count=5)
        (held,) = self.find()
        self.assertEqual((held.world_name, held.player_name, held.app_version), ("Coast", "Chris", "1.1.0"))
        self.assertEqual(held.group_root, self.friends)
        self.assertLess(self.clock.now, updater.STALE_AFTER_SECONDS)  # stopped watching once it counted

    def test_a_claim_without_a_version_counts_as_older(self):
        self.write_claim(self.chris, None, heartbeat_count=1)
        self.clock.on_sleep = lambda: self.write_claim(self.chris, None, heartbeat_count=2)
        self.assertEqual(len(self.find()), 1)

    def test_a_failed_put_back_holds_it_back_at_once(self):
        self.write_claim(self.chris, "1.1.0", put_back_failure="disk full")
        self.assertEqual(len(self.find()), 1)
        self.assertEqual(self.clock.now, 0.0)

    def test_a_stale_claim_is_ignored_after_the_stale_time(self):
        self.write_claim(self.chris, "1.1.0", heartbeat_count=7)  # crashed: never changes
        self.assertEqual(self.find(), [])
        self.assertGreaterEqual(self.clock.now, updater.STALE_AFTER_SECONDS)

    def test_a_claim_released_while_watched_is_ignored(self):
        self.write_claim(self.chris, "1.1.0", heartbeat_count=3)
        self.clock.on_sleep = lambda: self.write_claim(self.chris, "1.1.0", heartbeat_count=4,
                                                       state=ClaimState.RELEASED)
        self.assertEqual(self.find(), [])

    def test_same_or_newer_versions_own_and_maintenance_claims_dont_count(self):
        self.write_claim(self.chris, "1.2.0", heartbeat_count=1)
        self.write_claim(self.me, "1.0.0", heartbeat_count=1)
        maintenance = Claim(player_id=uuid.uuid4().hex, player_name="Sam", kind=ClaimKind.MAINTENANCE,
                            state=ClaimState.ACTIVE)
        self.world.write_own_claim(maintenance)
        self.clock.on_sleep = lambda: self.fail("nothing needed watching")
        self.assertEqual(self.find(), [])

    def test_closing_the_app_stops_watching(self):
        self.write_claim(self.chris, "1.1.0", heartbeat_count=7)
        held = updater.find_older_version_sessions([self.friends], "1.2.0", self.me, sleep=self.clock.sleep,
                                                   clock=self.clock, should_stop=lambda: True)
        self.assertEqual(len(held), 1)  # to be safe, still treated as holding it back
        self.assertEqual(self.clock.now, 0.0)


class InstallationTests(unittest.TestCase):
    def test_running_from_source_installs_nothing(self):
        self.assertFalse(installation.is_packaged())
        self.assertFalse(installation.needs_install())
        self.assertIsNone(installation.running_executable())
        self.assertEqual(installation.installed_executable().name, "WorldTorch.exe")
        self.assertEqual(installation.installed_executable().parent.name, "WorldTorch")
        self.assertEqual(updater.RELEASE_ASSET_NAME, "WorldTorch.exe")  # the release file the updater looks for

    def test_only_replaces_the_installed_copy_when_there_is_none_or_it_is_older(self):
        with tempfile.TemporaryDirectory() as folder:
            installed = Path(folder) / "WorldTorch.exe"
            with mock.patch.object(installation, "installed_executable", return_value=installed):
                self.assertTrue(installation.should_replace_installed_copy("1.2.0"))  # nothing installed
                installed.write_bytes(b"build")
                self.assertIsNone(installation.installed_version())
                self.assertTrue(installation.should_replace_installed_copy("1.2.0"))  # its version isn't known
                installation.record_installed_version("1.2.0")
                self.assertEqual(installation.installed_version(), "1.2.0")
                self.assertFalse(installation.should_replace_installed_copy("1.2.0"))  # the same version
                self.assertFalse(installation.should_replace_installed_copy("1.1.0"))  # never downgraded
                self.assertTrue(installation.should_replace_installed_copy("1.3.0"))  # newer
                installation.record_installed_version("not a version")
                self.assertTrue(installation.should_replace_installed_copy("1.2.0"))

    def test_installing_the_running_copy_records_its_version(self):
        with tempfile.TemporaryDirectory() as folder:
            running = Path(folder) / "Downloads" / "WorldTorch.exe"
            running.parent.mkdir()
            running.write_bytes(b"build")
            installed = Path(folder) / "Programs" / "WorldTorch" / "WorldTorch.exe"
            with mock.patch.object(installation, "running_executable", return_value=running), \
                    mock.patch.object(installation, "installed_executable", return_value=installed):
                self.assertEqual(installation.install_running_copy(), installed)
                self.assertEqual(installation.installed_version(), installation.__version__)
                self.assertFalse(installation.should_replace_installed_copy())  # run again: starts that copy

    def test_a_launched_exe_gets_a_clean_environment(self):
        # Inherited, these made an updated exe load the old exe's deleted temp folder.
        inherited = {
            "PATH": r"C:\Windows",
            "_PYI_ARCHIVE_FILE": r"C:\old\WorldTorch.exe",
            "_PYI_APPLICATION_HOME_DIR": r"C:\Temp\_MEI1234",
            "_pyi_parent_process_level": "1",
            "_MEIPASS2": r"C:\Temp\_MEI1234",
        }
        self.assertEqual(installation.clean_launch_environment(inherited),
                         {"PATH": r"C:\Windows", "PYINSTALLER_RESET_ENVIRONMENT": "1"})
        self.assertIn("_PYI_ARCHIVE_FILE", inherited)  # the original is left alone

        started = mock.Mock()
        executable = Path(r"C:\Programs\WorldTorch\WorldTorch.exe")
        with mock.patch.dict(os.environ, {"_PYI_ARCHIVE_FILE": r"C:\old\WorldTorch.exe"}):
            installation.launch(executable, ["--from-app"], start=started)
        command, = started.call_args.args
        self.assertEqual(command, [str(executable), "--from-app"])
        environment = started.call_args.kwargs["env"]
        self.assertNotIn("_PYI_ARCHIVE_FILE", environment)
        self.assertEqual(environment["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertEqual(started.call_args.kwargs["cwd"], str(executable.parent))


class SilentUpdateSettingTests(TemporaryHomeTestCase):
    def test_silent_update_is_on_by_default_and_written_into_the_config(self):
        self.assertTrue(app_config.silent_update())  # no config yet
        app_config.add_group("Shared", self.root / "Shared")
        data = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        self.assertIs(data["silent_update"], True)  # there for the player to find and change
        self.assertTrue(app_config.silent_update())

    def test_only_an_explicit_false_turns_it_off_and_it_is_kept(self):
        for value, expected in ((False, False), ("false", False), ("No", False), ("off", False), ("0", False),
                                (0, False), (True, True), ("true", True), (None, True), ("yes", True)):
            with self.subTest(value=value):
                app_config.write_config(silent_update=value)
                self.assertIs(app_config.silent_update(), expected)
        app_config.write_config(silent_update=False)
        app_config.add_group("Shared", self.root / "Shared")  # other changes keep the player's choice
        self.assertFalse(app_config.silent_update())


if __name__ == "__main__":
    unittest.main()
