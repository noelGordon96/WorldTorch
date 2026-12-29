"""Tests for the uninstaller: what holds it up, what it removes (and
never removes), keeping the uninstaller copy in step, and its windows.

Run from the repo folder:  python -m unittest discover tests
"""

import os
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # the window's toolkit isn't installed: skip the window tests
    QApplication = None

from worldtorch import installation, uninstall
from worldtorch.app_config import APP_HOME_ENVIRONMENT_VARIABLE, SharedGroup
from worldtorch.claims import Claim, ClaimKind, ClaimState, SupersededClaim
from worldtorch.identity import Identity
from worldtorch.profiles import load_profile
from worldtorch.shared_root import prepare_shared_root, world_folder
from worldtorch.shortcuts import ShortcutError
from worldtorch.world import create_world


class UninstallTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "app_home"
        environment = mock.patch.dict(os.environ, {APP_HOME_ENVIRONMENT_VARIABLE: str(self.home),
                                                   "LOCALAPPDATA": str(self.root / "LocalAppData")})
        environment.start()
        self.addCleanup(environment.stop)
        self.me = Identity(uuid.uuid4().hex, "Noel")
        self.chris = Identity(uuid.uuid4().hex, "Chris")


class BlockerTests(UninstallTestCase):
    def setUp(self):
        super().setUp()
        self.shared = prepare_shared_root(self.root / "WorldTorch (Weekend Crew)", "Weekend Crew")
        self.group = SharedGroup("Weekend Crew", self.shared, nickname="Crew")
        self.world = create_world(world_folder(self.shared, load_profile("valheim"), "Coast"), "Coast", "valheim")

    def claim(self, identity, kind=ClaimKind.SESSION, state=ClaimState.ACTIVE, **changes):
        claim = Claim(player_id=identity.player_id, player_name=identity.player_name, kind=kind, state=state,
                      **changes)
        self.world.write_own_claim(claim)
        return claim

    def blockers(self):
        return uninstall.find_uninstall_blockers(self.me, [self.group])

    def test_nothing_held_means_nothing_blocks(self):
        self.assertEqual(self.blockers(), [])
        self.claim(self.me, state=ClaimState.RELEASED)  # a finished session
        self.claim(self.chris)  # someone else playing isn't this PC's to strand
        self.claim(self.chris, ClaimKind.MAINTENANCE)
        self.assertEqual(self.blockers(), [])
        self.assertEqual(uninstall.find_uninstall_blockers(None, [self.group]), [])  # never set up: nothing held

    def test_a_held_world_a_failed_put_back_and_maintenance_block_it(self):
        self.claim(self.me)
        (held,) = self.blockers()
        self.assertEqual(held.place, "Coast (Crew)")  # what the group is called on this PC
        self.assertIn("still hold it", held.reason)
        self.claim(self.me, put_back_failure="disk full")
        self.assertIn("Putting it back failed", self.blockers()[0].reason)
        self.claim(self.me, ClaimKind.MAINTENANCE)
        self.assertEqual(len(self.blockers()), 2)
        self.assertTrue(any("maintenance" in blocker.reason for blocker in self.blockers()))

    def test_a_session_another_player_took_over_doesnt_block_it(self):
        mine = self.claim(self.me, heartbeat_count=4)
        self.claim(self.chris, superseded_claims=(SupersededClaim(self.me.player_id, mine.heartbeat_count),))
        self.assertEqual(self.blockers(), [])

    def test_what_cant_be_checked_blocks_it(self):
        missing = SharedGroup("Gone", self.root / "WorldTorch (Gone)")
        (blocker,) = uninstall.find_uninstall_blockers(self.me, [missing])
        self.assertEqual(blocker.place, "The group \"Gone\"")
        self.assertIn("isn't at", blocker.reason)
        (self.world.claims_folder / f"{self.chris.player_id}.json").write_text("{half", encoding="utf-8")
        self.assertIn("can't be read", self.blockers()[0].reason)
        broken = uninstall.find_uninstall_blockers(self.me, [self.group], open_world_at=mock.Mock(
            side_effect=ValueError("no world file")))
        self.assertIn("no world file", broken[0].reason)


class RemovalTests(UninstallTestCase):
    def setUp(self):
        super().setUp()
        self.folder = installation.install_folder()
        self.folder.mkdir(parents=True)
        for name in ("WorldTorch.exe", "WorldTorch.exe.old", "installed_version.json", "Uninstall WorldTorch.exe",
                     "WorldTorch.exe.0123.tmp"):
            (self.folder / name).write_bytes(b"x")
        self.home.mkdir()
        (self.home / "config.json").write_text("{}", encoding="utf-8")
        self.shortcut = self.root / "Desktop" / "Coast.lnk"
        self.shortcut.parent.mkdir()
        self.shortcut.write_bytes(b"lnk")
        self.shared = prepare_shared_root(self.root / "WorldTorch (Crew)", "Crew")

    def test_the_running_uninstaller_stays_for_its_self_delete_and_settings_are_kept(self):
        uninstaller = installation.uninstaller_executable()
        result = uninstall.uninstall(False, find_shortcuts=lambda executable: [self.shortcut],
                                     running_uninstaller=uninstaller)
        self.assertTrue(result.succeeded)
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["Uninstall WorldTorch.exe"])
        self.assertFalse(self.shortcut.exists())
        self.assertTrue((self.home / "config.json").is_file())  # not chosen: kept
        self.assertTrue((self.shared / "worldtorch.json").is_file())  # shared folders are never touched

    def test_clearing_settings_and_removing_the_whole_folder(self):
        result = uninstall.uninstall(True, find_shortcuts=lambda executable: [],
                                     running_uninstaller=self.root / "elsewhere.exe")
        self.assertTrue(result.succeeded)
        self.assertFalse(self.folder.exists())  # the uninstaller wasn't running from it: all gone
        self.assertFalse(self.home.exists())
        self.assertTrue((self.shared / "worldtorch.json").is_file())

    def test_shortcuts_that_cant_be_looked_for_are_reported(self):
        def fail(executable):
            raise ShortcutError("no PowerShell")
        result = uninstall.uninstall(False, find_shortcuts=fail, running_uninstaller=self.root / "elsewhere.exe")
        self.assertFalse(result.succeeded)
        self.assertIn("no PowerShell", result.problems[0])
        self.assertFalse(self.folder.exists())  # the rest still went

    def test_the_self_delete_is_started_hidden_outside_the_install_folder(self):
        start = mock.Mock()
        uninstall.schedule_self_delete(self.folder / "Uninstall WorldTorch.exe", self.folder, start=start)
        arguments, options = start.call_args
        self.assertEqual(arguments[0][0], "powershell.exe")
        self.assertEqual(options["env"]["OGS_UNINSTALL_EXECUTABLE"], str(self.folder / "Uninstall WorldTorch.exe"))
        self.assertEqual(options["env"]["OGS_UNINSTALL_FOLDER"], str(self.folder))
        self.assertNotEqual(Path(options["cwd"]), self.folder)


class UninstallerCopyTests(UninstallTestCase):
    def test_the_uninstaller_is_kept_a_copy_of_the_installed_exe(self):
        self.assertFalse(installation.refresh_uninstaller())  # nothing installed
        installed = installation.installed_executable()
        installed.parent.mkdir(parents=True)
        installed.write_bytes(b"build 1")
        uninstaller = installation.uninstaller_executable()
        self.assertEqual(uninstaller.parent, installed.parent)
        self.assertTrue(installation.refresh_uninstaller())
        self.assertEqual(uninstaller.read_bytes(), b"build 1")
        self.assertTrue(installation.refresh_uninstaller())  # already in step
        installed.write_bytes(b"build 2, updated")
        self.assertTrue(installation.refresh_uninstaller())
        self.assertEqual(uninstaller.read_bytes(), b"build 2, updated")

    def test_the_uninstaller_is_known_by_its_name(self):
        self.assertFalse(installation.is_uninstaller())  # running from source
        with mock.patch.object(installation, "running_executable",
                               return_value=Path("C:/Programs/WorldTorch/uninstall worldtorch.EXE")):
            self.assertTrue(installation.is_uninstaller())
        with mock.patch.object(installation, "running_executable",
                               return_value=Path("C:/Programs/WorldTorch/WorldTorch.exe")):
            self.assertFalse(installation.is_uninstaller())


class RunningAppTests(unittest.TestCase):
    def test_only_other_worldtorch_processes_count(self):
        processes = [SimpleNamespace(pid=1, info={"name": "WorldTorch.exe"}),
                     SimpleNamespace(pid=2, info={"name": "worldtorch.EXE"}),
                     SimpleNamespace(pid=3, info={"name": "Uninstall WorldTorch.exe"}),
                     SimpleNamespace(pid=4, info={"name": None})]
        with mock.patch.object(uninstall.psutil, "process_iter", return_value=processes):
            self.assertEqual([process.pid for process in uninstall.find_running_apps(own_process_id=2)], [1])

    def test_waiting_for_the_app_to_close(self):
        answers = [["app"], ["app"], []]
        now = [0.0]
        sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
        self.assertEqual(uninstall.wait_for_app_to_close(find=lambda: answers.pop(0), sleep=sleep,
                                                         clock=lambda: now[0]), [])
        self.assertEqual(uninstall.wait_for_app_to_close(timeout_seconds=2, find=lambda: ["app"], sleep=sleep,
                                                         clock=lambda: now[0]), ["app"])  # gave up


@unittest.skipIf(QApplication is None, "PySide6 isn't installed")
class UninstallWindowTests(UninstallTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def click_on_exec(self, text):
        """Make QMessageBox.exec click the button labelled text instead of waiting for the player."""
        from PySide6.QtWidgets import QMessageBox

        def exec_(box):
            next(button for button in box.buttons() if button.text().replace("&", "") == text).click()
            return 0
        return mock.patch.object(QMessageBox, "exec", exec_)

    def test_the_window_says_only_this_pc_is_affected_and_settings_are_optional(self):
        from worldtorch.gui.uninstall_window import SHARED_WORLDS_NOTE, UninstallDialog
        dialog = UninstallDialog(None, settings_folder=self.home)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.shared_worlds_label.text(), SHARED_WORLDS_NOTE)
        self.assertIn("by hand", SHARED_WORLDS_NOTE)
        self.assertFalse(dialog.clear_settings())  # only if the player chooses to
        dialog.clear_settings_check.setChecked(True)
        self.assertTrue(dialog.clear_settings())

    def test_it_waits_while_worldtorch_runs(self):
        from worldtorch.gui.uninstall_window import ask_to_close_running_app
        answers = [["app"], []]
        with self.click_on_exec("Try again"):
            self.assertTrue(ask_to_close_running_app(find=lambda: answers.pop(0)))
        with self.click_on_exec("Cancel"):
            self.assertFalse(ask_to_close_running_app(find=lambda: ["app"]))

    def test_when_blocked_it_offers_to_open_the_app_not_to_release_anything(self):
        from worldtorch.gui.uninstall_window import show_blockers
        installed = installation.installed_executable()
        installed.parent.mkdir(parents=True)
        installed.write_bytes(b"build")
        launch = mock.Mock()
        blockers = [uninstall.UninstallBlocker("Coast (Crew)", "You still hold it.")]
        with self.click_on_exec("Open WorldTorch"):
            self.assertTrue(show_blockers(blockers, launch_app=launch))
        launch.assert_called_once()
        with self.click_on_exec("Close"):
            self.assertFalse(show_blockers(blockers, launch_app=launch))
        launch.assert_called_once()

    def test_the_whole_run_deletes_itself_after_uninstalling(self):
        from worldtorch.gui import uninstall_window
        dialog = mock.Mock()
        dialog.exec.return_value = uninstall_window.QDialog.DialogCode.Accepted
        dialog.clear_settings.return_value = True
        with mock.patch.object(uninstall_window, "ask_to_close_running_app", return_value=True), \
                mock.patch.object(uninstall_window, "_check_good_standing", return_value=True) as check, \
                mock.patch.object(uninstall_window, "UninstallDialog", return_value=dialog), \
                mock.patch.object(uninstall_window.uninstall, "uninstall",
                                  return_value=uninstall.UninstallResult()) as remove, \
                mock.patch.object(uninstall_window.installation, "is_uninstaller", return_value=True), \
                mock.patch.object(uninstall_window.installation, "running_executable",
                                  return_value=Path("C:/Programs/WorldTorch/Uninstall WorldTorch.exe")), \
                mock.patch.object(uninstall_window.uninstall, "schedule_self_delete") as self_delete, \
                mock.patch.object(uninstall_window, "show_result") as shown:
            self.assertEqual(uninstall_window.run_uninstaller(), 0)
        self.assertEqual(check.call_count, 2)  # checked again once confirmed
        remove.assert_called_once_with(True)
        self_delete.assert_called_once()
        shown.assert_called_once()

    def test_a_blocked_run_removes_nothing(self):
        from worldtorch.gui import uninstall_window
        with mock.patch.object(uninstall_window, "ask_to_close_running_app", return_value=True), \
                mock.patch.object(uninstall_window, "_check_good_standing", return_value=False), \
                mock.patch.object(uninstall_window.uninstall, "uninstall") as remove:
            self.assertEqual(uninstall_window.run_uninstaller(), 0)
        remove.assert_not_called()

    def test_the_apps_uninstall_button_closes_it_and_opens_the_uninstaller(self):
        from worldtorch.gui import main_window
        from worldtorch.gui.app import parse_arguments
        window = main_window.MainWindow(self.me, auto_refresh=False, groups=[])
        self.addCleanup(window.deleteLater)
        with mock.patch.object(main_window.installation, "refresh_uninstaller", return_value=True), \
                mock.patch.object(main_window.installation, "launch") as launch, \
                mock.patch.object(main_window.QApplication, "quit") as quit_app:
            window.phase = main_window.PLAYING
            with mock.patch.object(main_window.QMessageBox, "information"):
                self.assertFalse(window.start_uninstall())  # not during a session
            launch.assert_not_called()
            window.phase = main_window.IDLE
            self.assertTrue(window.start_uninstall())
        launch.assert_called_once_with(installation.uninstaller_executable(), ["--from-app"])
        quit_app.assert_called_once()
        arguments = parse_arguments(["--uninstall", "--from-app"])
        self.assertTrue(arguments.uninstall and arguments.from_app)


if __name__ == "__main__":
    unittest.main()
