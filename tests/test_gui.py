"""Tests for the launcher window's helpers (world statuses, adding a world,
desktop shortcuts, each game's save folder on this PC) and a smoke test of
the window itself, drawn off screen.

Run from the repo folder:  python -m unittest discover tests
"""

import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # the window's toolkit isn't installed: skip these tests
    QApplication = None

from worldtorch.app_config import game_save_folder, read_config, set_game_save_folder
from worldtorch.claims import Claim, ClaimKind, ClaimState
from worldtorch.identity import APP_HOME_ENVIRONMENT_VARIABLE, Identity
from worldtorch.profiles import load_profile
from worldtorch.shortcuts import shortcut_command, shortcut_file_name
from worldtorch.storage import FileSyncState, ProviderStatus
from worldtorch.storage.onedrive import OneDriveProvider
from worldtorch.world import create_world


class FakeProvider(OneDriveProvider):
    display_name = "FakeDrive"

    def file_sync_state(self, path):
        return FileSyncState.SYNCED if Path(path).exists() else FileSyncState.MISSING

    def provider_status(self, folder):
        return ProviderStatus.READY


class LocalSetupTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_folder.cleanup)
        self.root = Path(self.temporary_folder.name)
        environment = mock.patch.dict(os.environ, {APP_HOME_ENVIRONMENT_VARIABLE: str(self.root / "app_home")})
        environment.start()
        self.addCleanup(environment.stop)
        self.saves = self.root / "saves"
        self.saves.mkdir()
        set_game_save_folder("valheim", self.saves)  # every Valheim world on this PC saves here
        self.noel = Identity(uuid.uuid4().hex, "Noel")
        self.chris = Identity(uuid.uuid4().hex, "Chris")

    def make_world(self, name="Shared World", folder_name=None):
        return create_world(self.root / (folder_name or name), name, "valheim", game_world_name="Shared")


class GameSaveFolderTests(LocalSetupTestCase):
    def setUp(self):
        super().setUp()
        # The profile's usual folder is under %USERPROFILE%: point it into the test's folder.
        home = mock.patch.dict(os.environ, {"USERPROFILE": str(self.root / "home")})
        home.start()
        self.addCleanup(home.stop)
        self.profile = load_profile("valheim")

    def test_one_save_folder_per_game_in_the_config(self):
        self.assertEqual(game_save_folder(self.profile), self.saves)
        self.assertEqual(read_config()["game_save_folders"], {"valheim": str(self.saves)})
        set_game_save_folder("other_game", self.root)  # another game's folder is kept alongside
        self.assertEqual(read_config()["game_save_folders"], {"valheim": str(self.saves), "other_game": str(self.root)})

    def test_without_a_setting_the_usual_folder_is_used_if_it_exists(self):
        self.saves.rmdir()  # the folder set for the game is gone
        self.assertIsNone(game_save_folder(self.profile))  # and the usual one isn't there either: ask
        usual = self.profile.expanded_default_save_folder()
        usual.mkdir(parents=True)
        self.assertEqual(game_save_folder(self.profile), usual)

    def test_refuses_a_folder_that_isnt_there(self):
        with self.assertRaises(ValueError):
            set_game_save_folder("valheim", "relative\\folder")
        with self.assertRaises(FileNotFoundError):
            set_game_save_folder("valheim", self.root / "missing")
        self.assertEqual(game_save_folder(self.profile), self.saves)  # unchanged

    def test_the_game_save_folder_command(self):
        import contextlib
        import io
        from worldtorch.cli import build_parser
        other = self.root / "other saves"
        other.mkdir()

        def run(*argv):
            arguments = build_parser().parse_args(list(argv))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = arguments.handler(arguments)
            return code, output.getvalue()

        code, output = run("game", "save-folder", "valheim", "--set", str(other))
        self.assertEqual(code, 0)
        self.assertIn(str(other), output)
        self.assertEqual(game_save_folder(self.profile), other)
        other.rmdir()
        code, output = run("game", "save-folder", "valheim")  # gone, and the usual folder isn't there
        self.assertEqual(code, 1)
        self.assertIn("--set PATH", output)


class GameExecutableTests(unittest.TestCase):
    def make_steam(self, root, library_folder):
        steam = root / "Steam"
        (steam / "steamapps").mkdir(parents=True)
        escaped = str(library_folder).replace("\\", "\\\\")
        (steam / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"' + str(steam).replace("\\", "\\\\") + '"\n\t}\n'
            '\t"1"\n\t{\n\t\t"path"\t\t"' + escaped + '"\n\t\t"apps"\n\t\t{\n\t\t\t"892970"\t\t"1"\n\t\t}\n\t}\n}\n',
            encoding="utf-8")
        return steam

    def test_finds_the_exe_through_the_library_and_manifest(self):
        from worldtorch.game_install import find_game_executable, steam_library_folders
        from worldtorch.profiles import load_profile
        profile = load_profile("valheim")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            library = root / "Games"
            steam = self.make_steam(root, library)
            self.assertEqual(steam_library_folders(steam), [steam])  # the other library has no steamapps yet
            self.assertIsNone(find_game_executable(profile, steam))
            (library / "steamapps").mkdir(parents=True)
            (library / "steamapps" / "appmanifest_892970.acf").write_text(
                '"AppState"\n{\n\t"appid"\t\t"892970"\n\t"installdir"\t\t"Valheim"\n}\n', encoding="utf-8")
            install = library / "steamapps" / "common" / "Valheim"
            install.mkdir(parents=True)
            self.assertIsNone(find_game_executable(profile, steam))  # installed folder without the exe
            (install / "Valheim.EXE").write_bytes(b"MZ")
            self.assertEqual(find_game_executable(profile, steam), install / "Valheim.EXE")
            self.assertIsNone(find_game_executable(profile, root / "no steam here"))

    def test_install_folder_that_would_escape_is_ignored(self):
        from worldtorch.game_install import find_game_executable
        from worldtorch.profiles import load_profile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            steam = self.make_steam(root, root / "Steam")
            (steam / "steamapps" / "appmanifest_892970.acf").write_text(
                '"AppState"\n{\n\t"installdir"\t\t"..\\\\..\\\\elsewhere"\n}\n', encoding="utf-8")
            (root / "elsewhere").mkdir()
            (root / "elsewhere" / "valheim.exe").write_bytes(b"MZ")
            self.assertIsNone(find_game_executable(load_profile("valheim"), steam))

    def test_finds_steam_artwork_in_both_cache_layouts(self):
        from worldtorch.game_install import find_steam_artwork
        from worldtorch.profiles import load_profile
        profile = load_profile("valheim")
        with tempfile.TemporaryDirectory() as folder:
            steam = Path(folder) / "Steam"
            cache = steam / "appcache" / "librarycache"
            cache.mkdir(parents=True)
            self.assertIsNone(find_steam_artwork(profile, steam))
            self.assertIsNone(find_steam_artwork(profile, Path(folder) / "no steam here"))
            (cache / "892970_library_header.jpg").write_bytes(b"jpg")  # older Steam: files named by app ID
            artwork = find_steam_artwork(profile, steam)
            self.assertEqual(artwork.header, cache / "892970_library_header.jpg")
            self.assertIsNone(artwork.hero)
            self.assertEqual(artwork.background, artwork.header)
            hero = cache / "892970" / "54c41f42" / "library_hero.jpg"  # newer Steam: a folder per app
            hero.parent.mkdir(parents=True)
            hero.write_bytes(b"jpg")
            (cache / "892970" / "logo.png").write_bytes(b"png")
            artwork = find_steam_artwork(profile, steam)
            self.assertEqual(artwork.hero, hero)
            self.assertEqual(artwork.background, hero)
            self.assertEqual(artwork.logo, cache / "892970" / "logo.png")


class ShortcutTests(LocalSetupTestCase):
    def test_file_name_and_command(self):
        world = self.make_world("Odd: Name?", folder_name="Odd")
        self.assertEqual(shortcut_file_name(world), "Odd Name.lnk")
        target, arguments, working_folder = shortcut_command(world)
        self.assertTrue(target.name.lower().startswith("python"))
        self.assertIn("-m worldtorch.gui", arguments)
        self.assertIn(f"--world-id {world.world_id}", arguments)
        self.assertNotIn(str(world.folder), arguments)  # so renaming or moving the folder doesn't break it
        self.assertTrue((working_folder / "worldtorch").is_dir())


@unittest.skipIf(QApplication is None, "PySide6 isn't installed")
class WorldStatusTests(LocalSetupTestCase):
    def setUp(self):
        super().setUp()
        from worldtorch.gui import world_status
        self.world_status = world_status
        self.reader = world_status.WorldStatusReader(stale_after_seconds=180, find_executable=lambda profile: None,
                                                     find_artwork=lambda profile: None)
        self.world = self.make_world()

    def read(self, now=0.0, folder=None):
        return self.reader.read(folder or self.world.folder, self.noel, now, provider_for=lambda name: FakeProvider())

    def write_claim(self, identity, kind=ClaimKind.SESSION, heartbeat_count=0, note=""):
        self.world.write_own_claim(Claim(player_id=identity.player_id, player_name=identity.player_name, kind=kind,
                                         state=ClaimState.ACTIVE, heartbeat_count=heartbeat_count, note=note))

    def test_free_world_offers_play(self):
        status = self.read()
        self.assertIs(status.state, self.world_status.WorldState.FREE)
        self.assertEqual(status.actions[0], self.world_status.PLAY)
        self.assertIn("No save yet", status.summary)

    def test_held_world_offers_join_then_take_over_once_stopped(self):
        self.write_claim(self.chris)
        status = self.read(now=0)
        self.assertIs(status.state, self.world_status.WorldState.HELD_BY_OTHER)
        self.assertEqual(status.actions, (self.world_status.JOIN_HOST,))  # no maintenance while someone has it
        self.assertEqual(status.host_names, ("Chris",))
        self.write_claim(self.chris, heartbeat_count=1)  # still heartbeating
        self.assertIs(self.read(now=200).state, self.world_status.WorldState.HELD_BY_OTHER)
        status = self.read(now=400)  # unchanged for 200 s: stopped
        self.assertIs(status.state, self.world_status.WorldState.STOPPED)
        self.assertEqual(status.actions, (self.world_status.TAKE_OVER,))
        self.assertEqual([claim.player_name for claim in status.stopped_claims], ["Chris"])

    def test_own_unclosed_session_offers_resume_and_put_back(self):
        self.write_claim(self.noel)
        status = self.read()
        self.assertIs(status.state, self.world_status.WorldState.OWN_SESSION_UNCLOSED)
        self.assertEqual(status.actions, (self.world_status.RESUME, self.world_status.PUT_BACK))

    def test_maintenance(self):
        self.write_claim(self.chris, kind=ClaimKind.MAINTENANCE, note="Fixing the portals")
        status = self.read()
        self.assertIs(status.state, self.world_status.WorldState.IN_MAINTENANCE)
        self.assertIn("Fixing the portals", status.details)
        self.world.write_own_claim(Claim(player_id=self.chris.player_id, player_name="Chris",
                                         kind=ClaimKind.MAINTENANCE, state=ClaimState.RELEASED))
        self.write_claim(self.noel, kind=ClaimKind.MAINTENANCE, note="Mine")
        status = self.read()
        self.assertIs(status.state, self.world_status.WorldState.FREE)
        self.assertIn(self.world_status.CLEAR_MAINTENANCE, status.actions)

    def test_unavailable_worlds(self):
        status = self.read(folder=self.root / "nowhere")
        self.assertIs(status.state, self.world_status.WorldState.UNAVAILABLE)

    def test_copies_of_one_world_are_shown_once_and_cant_be_played(self):
        import shutil
        copy = self.root / "Copied World"
        shutil.copytree(self.world.folder, copy)  # the same world ID in a second folder
        other = self.make_world("Other World")
        statuses = [self.read(folder=folder) for folder in (self.world.folder, other.folder, copy)]
        combined = self.world_status.combine_duplicate_copies(statuses)
        self.assertEqual([status.title for status in combined], ["Shared World", "Other World"])
        duplicate = combined[0]
        self.assertIs(duplicate.state, self.world_status.WorldState.PROBLEM)
        self.assertEqual(duplicate.actions, ())
        self.assertEqual(duplicate.duplicate_folders, (self.world.folder, copy))
        self.assertIn("2 copies", duplicate.summary)
        self.assertIn(str(copy), duplicate.details)
        self.assertIs(combined[1], statuses[1])  # a world with one copy is left as it is
        unopened = self.read(folder=self.root / "nowhere")
        self.assertEqual(self.world_status.combine_duplicate_copies([unopened, unopened]), [unopened, unopened])


@unittest.skipIf(QApplication is None, "PySide6 isn't installed")
class AddWorldTests(LocalSetupTestCase):
    def test_create_records_the_games_save_folder(self):
        from worldtorch.gui.setup_dialogs import AddWorldRequest, carry_out_add_world
        lines = []
        other_saves = self.root / "other saves"
        other_saves.mkdir()
        sessions = []

        class FakeSession:
            def __init__(self, *arguments, **options):
                sessions.append(arguments)

            def import_local_world(self):
                return mock.Mock(message="Put the world back (today at 21:40).")

        request = AddWorldRequest(self.root / "New World", other_saves, world_name="New World",
                                  game_profile="valheim", game_world_name="New World", import_local_world=True)
        world = carry_out_add_world(request, self.noel, lines.append, make_session=FakeSession)
        self.assertEqual(world.game_world_name, "New World")
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0][4], other_saves)  # the import uses the folder picked
        self.assertIn("Put the world back (today at 21:40).", lines)
        self.assertEqual(game_save_folder(load_profile("valheim")), other_saves)  # now for every Valheim world


@unittest.skipIf(QApplication is None, "PySide6 isn't installed")
class InstallIfNeededTests(unittest.TestCase):
    """The packaged exe run from outside its install folder (installation is mocked)."""

    def run_install_if_needed(self, replace):
        from worldtorch.gui import app
        installed = Path("C:/Programs/WorldTorch/WorldTorch.exe")
        with mock.patch.object(app.installation, "remove_previous_executable"), \
                mock.patch.object(app.installation, "needs_install", return_value=True), \
                mock.patch.object(app.installation, "should_replace_installed_copy", return_value=replace), \
                mock.patch.object(app.installation, "installed_executable", return_value=installed), \
                mock.patch.object(app.installation, "install_running_copy", return_value=installed) as install, \
                mock.patch.object(app, "create_start_menu_shortcut") as shortcut, \
                mock.patch.object(app.installation, "launch") as launch:
            self.assertTrue(app.install_if_needed(["--world-id", "abc"]))
        launch.assert_called_once_with(installed, ["--world-id", "abc"])
        return install, shortcut

    def test_an_installed_copy_of_the_same_version_or_newer_is_started_not_replaced(self):
        install, shortcut = self.run_install_if_needed(replace=False)
        install.assert_not_called()
        shortcut.assert_not_called()

    def test_a_newer_exe_or_no_installed_copy_installs(self):
        install, shortcut = self.run_install_if_needed(replace=True)
        install.assert_called_once()
        shortcut.assert_called_once()


@unittest.skipIf(QApplication is None, "PySide6 isn't installed")
class WindowSmokeTests(LocalSetupTestCase):
    @classmethod
    def setUpClass(cls):
        from worldtorch.gui.theme import apply_theme
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def test_drawn_banners_are_tinted_teal_and_the_same_every_time(self):
        from worldtorch.gui.artwork import tint_for
        names = [f"World {number}" for number in range(200)]
        hues = {tint_for(name).hsvHue() for name in names}
        self.assertTrue(all(172 <= hue <= 197 for hue in hues), sorted(hues))  # teal, never blue or indigo
        self.assertGreater(len(hues), 10)  # worlds still look a little different
        self.assertEqual(tint_for("Coast").name(), tint_for("Coast").name())

    def test_the_app_icon_is_the_window_and_tray_icon_at_every_size(self):
        from worldtorch.gui import theme
        from worldtorch.gui.main_window import MainWindow
        self.assertTrue(theme.app_icon_path().is_file())
        theme.apply_theme(self.application)
        icon = self.application.windowIcon()
        self.assertFalse(icon.isNull())
        sizes = {size.width() for size in icon.availableSizes()}
        self.assertTrue({16, 32, 48, 256} <= sizes, sizes)
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        if window.tray is not None:
            self.assertEqual({size.width() for size in window.tray.icon().availableSizes()}, sizes)

    def test_updates_are_only_downloaded_without_asking_or_after_a_yes(self):
        from worldtorch import updater
        from worldtorch.app_config import write_config
        from worldtorch.gui import main_window
        window = main_window.MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        release = updater.Release("9.9.0", "https://example.invalid/WorldTorch.exe", "0" * 64, 1)
        build = self.root / "build.exe"

        def update(answer=None):
            """Run an update check that found the release (nothing holding it back) through to the end."""
            with mock.patch.object(main_window.installation, "is_installed_copy", return_value=True), \
                    mock.patch.object(main_window.installation, "launch"), \
                    mock.patch.object(main_window.updater, "prepare_update_for_groups",
                                      return_value=(build, [])) as download, \
                    mock.patch.object(main_window.updater, "install_update", return_value=build) as install, \
                    mock.patch.object(window, "ask_to_update", return_value=answer) as ask, \
                    mock.patch.object(window.tasks, "run",
                                      side_effect=lambda work, done, failed: done(work())), \
                    mock.patch.object(window, "_shut_down"), \
                    mock.patch.object(main_window.QApplication, "quit"):
                window._update_checked((release, True, []))
            return ask.called, download.called, install.called

        self.assertEqual(update(), (False, True, True))  # silent by default: downloaded and installed, no question
        write_config(silent_update=False)
        self.assertEqual(update(answer=False), (True, False, False))  # no: nothing downloaded or shared
        self.assertEqual(update(answer=True), (True, True, True))

    def test_an_update_that_is_held_back_or_not_newer_is_not_asked_about_or_downloaded(self):
        from worldtorch import updater
        from worldtorch.app_config import write_config
        from worldtorch.gui import main_window
        window = main_window.MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        release = updater.Release("9.9.0", "https://example.invalid/WorldTorch.exe", "0" * 64, 1)
        playing = updater.OlderVersionSession(self.root, "Coast", "Chris", "0.0.1")
        write_config(silent_update=False)
        with mock.patch.object(window, "ask_to_update") as ask, \
                mock.patch.object(window, "_download_update") as download:
            window._update_checked((release, False, []))
            window._update_checked((release, True, [playing]))
        ask.assert_not_called()
        download.assert_not_called()

    def test_window_shows_world_cards_and_actions(self):
        from worldtorch.gui.main_window import MainWindow
        from worldtorch.gui.world_status import WorldStatusReader
        world = self.make_world()
        held = self.make_world("Held World")
        held.write_own_claim(Claim(player_id=self.chris.player_id, player_name="Chris", kind=ClaimKind.SESSION,
                                   state=ClaimState.ACTIVE))
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        reader = WorldStatusReader(find_executable=lambda profile: None, find_artwork=lambda profile: None)
        statuses = [reader.read(folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())
                    for folder in (world.folder, held.folder)]
        window._statuses_read(statuses)
        self.assertEqual(window.world_list.count(), 2)
        self.assertEqual(window.world_list.currentRow(), 0)
        self.assertEqual(window.hero.title, "Shared World")
        self.assertEqual(window.world_list.card(0).entry.pill_text, "Ready")
        self.assertEqual([button.text() for button in window.action_buttons], ["PLAY", "Maintenance..."])
        self.assertEqual(window.action_buttons[0].objectName(), "primaryButton")
        self.assertIn("Noel", window.player_button.text())
        window.world_list.setCurrentRow(1)  # picking a card shows that world
        self.assertEqual(window.hero.title, "Held World")
        self.assertEqual(window.world_list.card(1).entry.pill_text, "In use by Chris")
        self.assertEqual(window.action_buttons[0].text(), "JOIN HOST")
        window.log("Something happened")
        self.assertIn("Something happened", window.last_activity_label.text())
        screenshot = os.environ.get("OGS_GUI_SCREENSHOT")
        if screenshot:  # for looking at the layout: set it to a .png path
            window.world_list.setCurrentRow(0)
            window.show()
            self.application.processEvents()
            window.grab().save(screenshot)
            window.hide()

    def test_steam_pictures_show_on_the_card_and_banner(self):
        from PySide6.QtGui import QColor, QImage
        from worldtorch.game_install import SteamArtwork
        from worldtorch.gui.main_window import MainWindow
        from worldtorch.gui.world_status import WorldStatusReader
        pictures = Path(self.enterContext(tempfile.TemporaryDirectory()))
        hero, logo = pictures / "library_hero.jpg", pictures / "logo.png"
        for path, width, height in ((hero, 400, 130), (logo, 200, 80)):
            image = QImage(width, height, QImage.Format.Format_ARGB32)
            image.fill(QColor("#336699"))
            self.assertTrue(image.save(str(path)))
        world = self.make_world()
        reader = WorldStatusReader(find_executable=lambda profile: None,
                                   find_artwork=lambda profile: SteamArtwork(hero=hero, logo=logo))
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        window._statuses_read([reader.read(world.folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())])
        self.assertIsNotNone(window.world_list.card(0).entry.background)
        self.assertIsNotNone(window.hero.background)
        self.assertIsNotNone(window.hero.logo)
        window.show()  # paints with the pictures
        self.application.processEvents()
        window.hide()

    def test_lists_every_world_in_the_shared_root_ready_to_play(self):
        from worldtorch.gui.main_window import MainWindow
        from worldtorch.gui.world_status import PLAY
        from worldtorch.shared_root import prepare_shared_root, world_folder
        shared = prepare_shared_root(self.root / "Shared")
        friend_world = create_world(world_folder(shared, load_profile("valheim"), "Friend World"), "Friend World",
                                    "valheim")
        window = MainWindow(self.noel, auto_refresh=False, shared_root=shared)
        self.addCleanup(window.deleteLater)
        from worldtorch.gui.world_status import WorldStatusReader
        reader = WorldStatusReader(find_executable=lambda profile: None, find_artwork=lambda profile: None)
        real_read = reader.read  # the test's folder isn't in OneDrive: read it through the fake provider
        reader.read = lambda folder, identity, now: real_read(folder, identity, now,
                                                              provider_for=lambda name: FakeProvider())
        window.status_reader = reader
        with mock.patch("worldtorch.gui.main_window.TaskRunner.run",
                        lambda runner, function, on_success=None, on_failure=None: on_success(function())):
            window.refresh()
        self.assertEqual([status.folder for status in window.statuses], [friend_world.folder])
        self.assertEqual(window.statuses[0].actions[0], PLAY)  # a friend's world needs nothing set up per world
        self.assertEqual(window.action_buttons[0].text(), "PLAY")

    def test_play_asks_for_the_games_save_folder_once_if_its_not_known(self):
        from worldtorch.gui import main_window
        from worldtorch.gui.main_window import MainWindow
        from worldtorch.gui.world_status import WorldStatusReader
        from worldtorch.session import SessionError
        world = self.make_world()
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        reader = WorldStatusReader(find_executable=lambda profile: None, find_artwork=lambda profile: None)
        status = reader.read(world.folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())
        with mock.patch.object(main_window, "ask_save_folder") as ask:
            session = window._new_session(status)  # known: no question
        ask.assert_not_called()
        self.assertEqual(session.save_folder, self.saves)
        with mock.patch.object(main_window, "game_save_folder", return_value=None), \
                mock.patch.object(main_window, "ask_save_folder", return_value=self.saves) as ask:
            session = window._new_session(status)
        ask.assert_called_once_with(window, status.profile)
        self.assertEqual(session.save_folder, self.saves)
        with mock.patch.object(main_window, "game_save_folder", return_value=None), \
                mock.patch.object(main_window, "ask_save_folder", return_value=None):
            with self.assertRaises(SessionError):  # cancelled
                window._new_session(status)

    def test_closing_with_no_session_exits(self):
        from PySide6.QtGui import QCloseEvent
        from worldtorch.gui.main_window import MainWindow
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        event = QCloseEvent()
        with mock.patch("worldtorch.gui.main_window.QApplication.quit") as quit_application:
            window.closeEvent(event)
        self.assertTrue(event.isAccepted())
        quit_application.assert_called_once()

    def test_closing_during_a_session_hides_to_the_tray(self):
        from PySide6.QtGui import QCloseEvent
        from worldtorch.gui.main_window import PLAYING, MainWindow
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        window.tray = mock.Mock()  # off screen there's no real tray
        window.phase = PLAYING
        window.show()
        event = QCloseEvent()
        window.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertFalse(window.isVisible())
        window.phase = "idle"
        window.tray = None

    def test_closing_never_stops_a_session_even_without_a_tray(self):
        from PySide6.QtGui import QCloseEvent
        from worldtorch.gui.main_window import IDLE, PLAYING, PUTTING_BACK, STARTING, MainWindow
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        window.tray = None
        for phase in (STARTING, PLAYING, PUTTING_BACK):
            window.phase = phase
            event = QCloseEvent()
            with mock.patch("worldtorch.gui.main_window.os._exit") as exit_process, \
                    mock.patch.object(window, "showMinimized") as minimize, \
                    mock.patch("worldtorch.gui.main_window.QMessageBox.warning") as warning:
                window.closeEvent(event)
            self.assertFalse(event.isAccepted())  # the session carries on
            exit_process.assert_not_called()
            warning.assert_not_called()
            minimize.assert_called_once()  # no tray to hide to, so it's minimized
        window.phase = IDLE

    def test_the_lock_flow_shows_in_the_window(self):
        from worldtorch.gui.main_window import IDLE, PLAYING, PUTTING_BACK, STARTING, MainWindow
        from worldtorch.gui.world_status import WorldStatusReader
        world = self.make_world()
        other = self.make_world("Other World")
        reader = WorldStatusReader(find_executable=lambda profile: None, find_artwork=lambda profile: None)
        statuses = [reader.read(folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())
                    for folder in (other.folder, world.folder)]
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        window.tray = mock.Mock()  # off screen there's no real tray
        window._statuses_read(statuses)
        window.show()
        session = mock.Mock()
        with mock.patch.object(window, "_new_session", return_value=session), \
                mock.patch.object(window.tasks, "run") as run:
            window.start_session(statuses[1])
        run.assert_called_once()
        # Taking the world: the window stays up, with a progress bar, and the world's card says so.
        self.assertTrue(window.isVisible())
        self.assertEqual(window.phase, STARTING)
        self.assertFalse(window.progress_panel.isHidden())
        self.assertIn("Taking", window.progress_label.text())
        window.tray.showMessage.assert_not_called()  # no toast
        self.assertEqual(window.world_list.card(1).entry.pill_text, "Starting")  # not the picked card
        self.assertEqual(window.world_list.card(0).entry.pill_text, "Ready")
        # The game is running: the window steps aside.
        window._game_started()
        self.assertEqual(window.phase, PLAYING)
        self.assertFalse(window.isVisible())
        self.assertEqual(window.world_list.card(1).entry.pill_text, "Playing")
        # The game closed: the window comes back and shows the world being put back.
        window._set_phase(PUTTING_BACK)
        self.assertTrue(window.isVisible())
        self.assertFalse(window.progress_panel.isHidden())
        self.assertIn("Putting \"Shared World\" back", window.progress_label.text())
        self.assertEqual(window.world_list.card(1).entry.pill_text, "Putting back")
        window._set_phase(IDLE)
        self.assertTrue(window.progress_panel.isHidden())
        self.assertEqual(window.world_list.card(1).entry.pill_text, "Ready")
        window.hide()
        window.tray = None

    def test_a_slow_game_start_offers_to_put_the_world_back(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QMessageBox
        from worldtorch.gui.main_window import GameStartQuestion, MainWindow
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        seen = []

        def click(text):
            def answer():
                box = next(widget for widget in self.application.topLevelWidgets()
                           if isinstance(widget, QMessageBox) and widget.isVisible())
                seen.append([button.text() for button in box.buttons()])
                next(button for button in box.buttons() if button.text() == text).click()
            return answer

        for text, keep_waiting in (("Put the world back", False), ("Keep waiting", True)):
            question = GameStartQuestion()
            QTimer.singleShot(0, click(text))
            window._ask_about_slow_game_start(question)
            self.assertEqual(question.wait(), keep_waiting)
        self.assertEqual(set(seen[0]), {"Put the world back", "Keep waiting"})
        window.hide()

    def test_a_put_back_that_worked_shows_no_popup(self):
        from worldtorch.gui.main_window import MainWindow
        from worldtorch.save_manifest import SaveManifest
        from worldtorch.saves import PutBackResult
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        status = mock.Mock()
        status.world.world_name = "Coast"
        status.world.storage_provider = "onedrive"
        status.world.save_folder = self.root / "save"
        status.world.folder = self.root / "Valheim" / "Coast"
        for upload_confirmed in (True, False):
            result = PutBackResult(SaveManifest(1, ()), True, None, upload_confirmed,
                                   "Put the world back (today at 21:40).")
            with mock.patch("worldtorch.gui.main_window.QMessageBox.information") as information, \
                    mock.patch("worldtorch.gui.main_window.QMessageBox.warning") as warning, \
                    mock.patch.object(window, "refresh"):
                window._session_finished(status, True, result)
            information.assert_not_called()
            warning.assert_not_called()  # not even when it hasn't finished uploading: the card says Syncing
            self.assertIn("Put the world back", window.last_activity_label.text())  # still in the activity log
        window.hide()

    def test_a_world_still_uploading_shows_syncing_until_it_is_synced(self):
        from worldtorch.gui import theme
        from worldtorch.gui.main_window import IDLE, PUTTING_BACK, SYNCING, MainWindow
        from worldtorch.gui.world_status import WorldStatusReader
        from worldtorch.save_manifest import SaveManifest, SavedFile
        from worldtorch.saves import PutBackResult
        world = self.make_world()
        reader = WorldStatusReader(find_executable=lambda profile: None, find_artwork=lambda profile: None)
        statuses = [reader.read(world.folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())]
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        window._statuses_read(statuses)
        # During the put-back: Putting back, then Syncing (yellow) while the upload is awaited.
        window.session_world_folder = str(world.folder).lower()
        window._set_phase(PUTTING_BACK)
        window._set_phase(SYNCING)
        self.assertEqual((window.world_list.card(0).entry.pill_text, window.world_list.card(0).entry.pill_colour),
                         ("Syncing", theme.STATUS_YELLOW))
        self.assertIn("finish uploading", window.progress_label.text())
        # Released before the upload finished: the card stays on Syncing, with no popup.
        result = PutBackResult(SaveManifest(1, (SavedFile("Shared/_main.2.db2", 1, "0" * 64),)), True, None, False,
                               "Put the world back (today at 21:40).")
        with mock.patch("worldtorch.gui.main_window.QMessageBox.warning") as warning, \
                mock.patch.object(window, "refresh"):
            window._session_finished(statuses[0], True, result)
        warning.assert_not_called()
        self.assertEqual(window.phase, IDLE)
        self.assertEqual(window.world_list.card(0).entry.pill_text, "Syncing")
        self.assertEqual(window.summary_label.text(), "Syncing.")
        window._statuses_read(statuses, still_syncing={str(world.folder).lower()})  # a refresh: still uploading
        self.assertEqual(window.world_list.card(0).entry.pill_text, "Syncing")
        window._statuses_read(statuses, still_syncing=set())  # a refresh: synced
        self.assertEqual(window.world_list.card(0).entry.pill_text, "Ready")
        window.hide()

    def test_a_world_put_back_early_is_released_silently_and_the_card_says_why(self):
        from worldtorch.gui.main_window import IDLE, PUT_BACK_EARLY, MainWindow
        from worldtorch.gui.world_status import WorldStatusReader
        from worldtorch.save_manifest import SaveManifest
        from worldtorch.saves import PutBackResult
        world = self.make_world()
        reader = WorldStatusReader(find_executable=lambda profile: None, find_artwork=lambda profile: None)
        statuses = [reader.read(world.folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())]
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        window.tray = mock.Mock()  # off screen there's no real tray
        window._statuses_read(statuses)
        window.show()
        session = mock.Mock()
        session.play.return_value = False  # the game loaded a different world: released while it runs on
        session.released_during_play = PutBackResult(SaveManifest(2, ()), True, None, True,
                                                     "Put the world back (today at 21:40).")
        session.released_during_play_reason = "Valheim loaded a different world."
        lock_result = mock.Mock(acquired=True, message="Claimed.")
        with mock.patch.object(window, "_new_session", return_value=session), \
                mock.patch.object(window.tasks, "run") as run:
            window.start_session(statuses[0])
            window._session_started(statuses[0], session, lock_result)
        play_and_finish = run.call_args[0][0]
        window._reminder_dialog.close()
        window._game_started()
        self.assertFalse(window.isVisible())
        with mock.patch("worldtorch.gui.main_window.QMessageBox.information") as information, \
                mock.patch("worldtorch.gui.main_window.QMessageBox.warning") as warning, \
                mock.patch("worldtorch.gui.main_window.QApplication.alert") as alert, \
                mock.patch.object(window, "show_from_tray") as show:
            outcome = play_and_finish()  # as the session's thread would
            # Put back early: nothing takes focus from the game, and the session goes on until it closes.
            session.wait_for_game_to_close.assert_called_once()
            self.assertEqual(outcome, (False, session.released_during_play))
            self.assertEqual(window.phase, PUT_BACK_EARLY)
            self.assertFalse(window.isVisible())
            show.assert_not_called()
            information.assert_not_called()
            warning.assert_not_called()
            alert.assert_not_called()
            window.tray.showMessage.assert_not_called()
            self.assertEqual(window.world_list.card(0).entry.summary,
                             "Put back early: Valheim loaded a different world.")
        # The game closed: the window comes back as usual, with no popup, and the card says why.
        with mock.patch("worldtorch.gui.main_window.QMessageBox.information") as information, \
                mock.patch.object(window, "refresh"):
            window._session_finished(statuses[0], *outcome)
        information.assert_not_called()
        self.assertEqual(window.phase, IDLE)
        self.assertTrue(window.isVisible())
        self.assertEqual(window.world_list.card(0).entry.pill_text, "Ready")
        self.assertEqual(window.summary_label.text(), "Put back early: Valheim loaded a different world.")
        # The next session of the world no longer says so.
        with mock.patch.object(window, "_new_session", return_value=session), \
                mock.patch.object(window.tasks, "run"):
            window.start_session(statuses[0])
        self.assertEqual(window.world_list.card(0).entry.summary, "You're taking it.")
        window.phase = IDLE
        window.hide()
        window.tray = None

    def test_files_synced_asks_the_sync_service_about_every_file(self):
        from worldtorch.gui.main_window import files_synced
        provider = mock.Mock()
        provider.file_sync_state.side_effect = lambda path: (FileSyncState.SYNCED if path.name == "done"
                                                             else FileSyncState.NOT_SYNCED)
        self.assertTrue(files_synced(provider, [Path("done")]))
        self.assertFalse(files_synced(provider, [Path("done"), Path("busy")]))
        provider.file_sync_state.side_effect = OSError("can't tell")
        self.assertFalse(files_synced(provider, [Path("done")]))

    def test_a_free_world_says_when_it_was_saved_not_its_version(self):
        from worldtorch.gui.world_status import WorldStatusReader
        from worldtorch.save_manifest import SaveManifest, utc_now_text
        world = self.make_world()
        reader = WorldStatusReader(find_executable=lambda profile: None, find_artwork=lambda profile: None)
        status = reader.read(world.folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())
        self.assertIn("No save yet.", status.summary)
        world.write_own_claim(Claim(player_id=self.chris.player_id, player_name="Chris", kind=ClaimKind.SESSION,
                                    state=ClaimState.RELEASED,
                                    save_manifest=SaveManifest(9, (), saved_at_utc=utc_now_text(),
                                                               saved_by_player_name="Chris")))
        status = reader.read(world.folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())
        self.assertRegex(status.summary, r"^Free to play\. Saved today at \d\d:\d\d by Chris\.$")
        world.write_own_claim(Claim(player_id=self.chris.player_id, player_name="Chris", kind=ClaimKind.SESSION,
                                    state=ClaimState.RELEASED,
                                    save_manifest=SaveManifest(9, (), saved_at_utc=utc_now_text())))
        status = reader.read(world.folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())
        self.assertRegex(status.summary, r"^Free to play\. Saved today at \d\d:\d\d\.$")  # name not recorded
        world.write_own_claim(Claim(player_id=self.chris.player_id, player_name="Chris", kind=ClaimKind.SESSION,
                                    state=ClaimState.RELEASED, save_manifest=SaveManifest(9, ())))
        status = reader.read(world.folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())
        self.assertEqual(status.summary, "Free to play.")  # put back before save times were recorded

    def test_play_tells_when_the_game_starts_and_asks_before_giving_up_on_it(self):
        from worldtorch.session import PlaySession, SessionError, SessionTimings
        world = self.make_world()
        profile = load_profile("valheim")
        session = PlaySession(world, self.noel, FakeProvider(), profile, self.saves, report=lambda text: None,
                              session_timings=SessionTimings(game_start_timeout_seconds=120))
        started, asked = [], []
        with mock.patch("worldtorch.session.launch_game", return_value=True), \
                mock.patch("worldtorch.session.wait_for_game_start", side_effect=[[], ["game"]]), \
                mock.patch("worldtorch.session.wait_for_game_exit", return_value=True):
            self.assertTrue(session.play(watch_log=False, on_game_started=lambda: started.append(True),
                                         keep_waiting_for_game=lambda: asked.append(True) or True))
        self.assertEqual((asked, started), ([True], [True]))  # asked once, then the game was seen
        with mock.patch("worldtorch.session.launch_game", return_value=True), \
                mock.patch("worldtorch.session.wait_for_game_start", return_value=[]):
            with self.assertRaises(SessionError):  # put back instead
                session.play(watch_log=False, on_game_started=lambda: started.append(True),
                             keep_waiting_for_game=lambda: False)
        self.assertEqual(started, [True])

    def test_empty_window(self):
        from worldtorch.gui.main_window import MainWindow
        window = MainWindow(self.noel, auto_refresh=False)
        self.addCleanup(window.deleteLater)
        window._statuses_read([])
        self.assertEqual(window.hero.title, "No shared worlds yet")
        self.assertEqual(window.action_buttons, [])

    def test_add_world_wizard_builds(self):
        from worldtorch.gui.setup_dialogs import AddWorldWizard
        wizard = AddWorldWizard()
        self.addCleanup(wizard.deleteLater)
        self.assertGreater(wizard.create_page.game_combo.count(), 0)
        self.assertEqual(wizard.create_page.game_combo.currentData(), "valheim")

    def test_wizard_puts_new_worlds_under_the_shared_root(self):
        from worldtorch.gui.setup_dialogs import AddWorldWizard
        wizard = AddWorldWizard(shared_root=self.root / "Shared")
        self.addCleanup(wizard.deleteLater)
        wizard.create_page.world_name_edit.setText("Viking Coast")
        self.assertEqual(wizard.create_page.target_folder(), self.root / "Shared" / "Valheim" / "Viking Coast")

    def test_wizard_puts_new_worlds_in_the_picked_group(self):
        from worldtorch.app_config import SharedGroup
        from worldtorch.gui.setup_dialogs import AddWorldWizard
        family = SharedGroup("Our Family", self.root / "WorldTorch (Our Family)")
        friends = SharedGroup("Work Friends", self.root / "WorldTorch (Work Friends)")
        wizard = AddWorldWizard(groups=[family, friends])
        self.addCleanup(wizard.deleteLater)
        page = wizard.create_page
        self.assertTrue(page.group_combo.isEnabled())
        page.world_name_edit.setText("Viking Coast")
        self.assertEqual(page.target_folder(), family.path / "Valheim" / "Viking Coast")
        page.group_combo.setCurrentIndex(1)
        self.assertEqual(page.target_folder(), friends.path / "Valheim" / "Viking Coast")
        self.assertIn("Work Friends", page.result_label.text())

    def test_new_group_dialog_names_the_folder_after_the_group(self):
        from worldtorch.gui.setup_dialogs import NewGroupDialog
        dialog = NewGroupDialog()
        self.addCleanup(dialog.deleteLater)
        dialog.location_edit.setText(str(self.root))
        dialog.name_edit.setText("Our Family")
        self.assertEqual(dialog.target_folder(), self.root / "WorldTorch (Our Family)")
        self.assertIn("WorldTorch (Our Family)", dialog.result_label.text())
        dialog.name_edit.setText("  ")
        self.assertIsNone(dialog.target_folder())

    def test_a_shared_group_is_named_from_its_marker(self):
        from worldtorch.app_config import SharedGroup
        from worldtorch.gui.setup_dialogs import shared_group_from_folder
        from worldtorch.shared_root import prepare_shared_root
        folder = prepare_shared_root(self.root / "WorldTorch (Our Family)", "Our Family")
        self.assertEqual(shared_group_from_folder(folder), SharedGroup("Our Family", folder))
        with self.assertRaises(ValueError):  # already one of the player's groups
            shared_group_from_folder(folder, [SharedGroup("Family", folder)])
        plain = self.root / "Just a folder"
        plain.mkdir()
        with self.assertRaises(ValueError):  # not a group's shared folder
            shared_group_from_folder(plain)
        older = prepare_shared_root(self.root / "WorldTorch (Shared)")  # made before groups: no name in it
        self.assertEqual(shared_group_from_folder(older).name, "Shared")

    def test_window_lists_worlds_from_every_group_with_their_group(self):
        from worldtorch.app_config import SharedGroup
        from worldtorch.gui.main_window import MainWindow
        from worldtorch.gui.world_status import WorldStatusReader
        from worldtorch.profiles import load_profile
        from worldtorch.shared_root import prepare_shared_root, world_folder
        valheim = load_profile("valheim")
        groups = []
        for name in ("Work Friends", "Our Family"):
            folder = prepare_shared_root(self.root / f"WorldTorch ({name})", name)
            create_world(world_folder(folder, valheim, "Viking Coast"), "Viking Coast", "valheim")
            groups.append(SharedGroup(name, folder))
        window = MainWindow(self.noel, auto_refresh=False, groups=groups)
        self.addCleanup(window.deleteLater)
        window.status_reader = WorldStatusReader(find_executable=lambda profile: None,
                                                 find_artwork=lambda profile: None)
        with mock.patch("worldtorch.gui.main_window.TaskRunner.run",
                        lambda runner, function, on_success=None, on_failure=None: on_success(function())):
            window.refresh()
        # Same world name in both groups: both listed, told apart by the group at the bottom of the card.
        self.assertEqual([window.world_list.card(row).entry.group_name for row in range(2)],
                         ["Our Family", "Work Friends"])
        self.assertEqual({window.world_list.card(row).entry.title for row in range(2)}, {"Viking Coast"})
        card = window.world_list.card(0)
        self.assertEqual(card.height(), card.HEIGHT + card.GROUP_LINE_HEIGHT)
        self.assertIn("Our Family", window.hero.subtitle)
        window.show()  # paints the group line
        self.application.processEvents()
        window.hide()

    def test_a_world_copied_into_two_groups_is_listed_once_as_a_problem(self):
        import shutil
        from worldtorch.app_config import SharedGroup
        from worldtorch.gui.main_window import MainWindow
        from worldtorch.gui.world_status import WorldStatusReader
        from worldtorch.profiles import load_profile
        from worldtorch.shared_root import prepare_shared_root, world_folder
        family = prepare_shared_root(self.root / "WorldTorch (Our Family)", "Our Family")
        friends = prepare_shared_root(self.root / "WorldTorch (Work Friends)", "Work Friends")
        world = create_world(world_folder(family, load_profile("valheim"), "Coast"), "Coast", "valheim")
        shutil.copytree(world.folder, world_folder(friends, load_profile("valheim"), "Coast"))
        window = MainWindow(self.noel, auto_refresh=False,
                            groups=[SharedGroup("Our Family", family), SharedGroup("Work Friends", friends)])
        self.addCleanup(window.deleteLater)
        window.status_reader = WorldStatusReader(find_executable=lambda profile: None,
                                                 find_artwork=lambda profile: None)
        with mock.patch("worldtorch.gui.main_window.TaskRunner.run",
                        lambda runner, function, on_success=None, on_failure=None: on_success(function())):
            window.refresh()
        self.assertEqual(window.world_list.count(), 1)
        self.assertEqual(len(window.statuses[0].duplicate_folders), 2)
        self.assertEqual(window.action_buttons, [])  # nothing to play until one copy is left

    def test_a_desktop_shortcut_finds_its_world_by_id_wherever_it_is(self):
        from worldtorch.gui.main_window import MainWindow
        from worldtorch.gui.world_status import WorldStatusReader
        world = self.make_world()
        other = self.make_world("Other World")
        moved = self.root / "Renamed Group" / "Shared World"
        moved.parent.mkdir()
        world.folder.rename(moved)  # the shortcut was made before this
        reader = WorldStatusReader(find_executable=lambda profile: None, find_artwork=lambda profile: None)
        statuses = [reader.read(folder, self.noel, 0.0, provider_for=lambda name: FakeProvider())
                    for folder in (other.folder, moved)]
        window = MainWindow(self.noel, auto_refresh=False, open_world_id=world.world_id)
        self.addCleanup(window.deleteLater)
        with mock.patch.object(window, "_run_main_action") as play:
            window._statuses_read(statuses)
        self.assertEqual(window.world_list.currentRow(), 1)
        play.assert_called_once()  # it's free, so it's played
        window = MainWindow(self.noel, auto_refresh=False, open_world_id=uuid.uuid4().hex)
        self.addCleanup(window.deleteLater)
        with mock.patch("worldtorch.gui.main_window.QMessageBox.information") as information:
            window._statuses_read(statuses)
        information.assert_called_once()  # a world that isn't there is said so

    def test_add_world_without_groups_asks_for_a_group_first(self):
        from worldtorch.gui.main_window import MainWindow
        window = MainWindow(self.noel, auto_refresh=False, groups=[])
        self.addCleanup(window.deleteLater)
        with mock.patch("worldtorch.gui.main_window.QMessageBox.information") as information, \
                mock.patch("worldtorch.gui.main_window.AddWorldWizard") as wizard:
            window.add_world()
        information.assert_called_once()
        wizard.assert_not_called()

    def test_forget_a_group_on_this_pc(self):
        from worldtorch.app_config import add_group, load_groups
        from PySide6.QtWidgets import QMessageBox
        from worldtorch.gui.main_window import PLAYING, MainWindow
        from worldtorch.profiles import load_profile
        from worldtorch.shared_root import prepare_shared_root, world_folder
        family = prepare_shared_root(self.root / "WorldTorch (Our Family)", "Our Family")
        create_world(world_folder(family, load_profile("valheim"), "Coast"), "Coast", "valheim")
        friends = prepare_shared_root(self.root / "WorldTorch (Work Friends)", "Work Friends")
        add_group("Our Family", family)
        groups = add_group("Work Friends", friends)
        window = MainWindow(self.noel, auto_refresh=False, groups=groups)
        self.addCleanup(window.deleteLater)
        # Settings holds App settings and Groups: each group (its settings window), a divider, then create and join.
        self.assertEqual([action.text() for action in window.settings_menu.actions()], ["App settings...", "Groups"])
        window._fill_groups_menu()
        actions = window.groups_menu.actions()
        self.assertEqual([action.text() for action in actions],
                         ["Our Family", "Work Friends", "", "Create new group...", "Join a group..."])
        self.assertTrue(actions[2].isSeparator())
        with mock.patch.object(window, "open_group_settings") as open_settings:
            actions[1].trigger()
        open_settings.assert_called_once_with(groups[1])

        with mock.patch("worldtorch.gui.main_window.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.No):
            self.assertFalse(window.forget_group(groups[0]))  # asked first; No keeps it
        self.assertEqual(len(load_groups()), 2)
        window.phase = PLAYING
        with mock.patch("worldtorch.gui.main_window.QMessageBox.information") as information:
            self.assertFalse(window.forget_group(groups[0], confirm=False))  # not during a session
        information.assert_called_once()
        window.phase = "idle"
        with mock.patch.object(window, "refresh"):
            self.assertTrue(window.forget_group(groups[0], confirm=False))
        self.assertEqual([group.name for group in window.groups], ["Work Friends"])
        self.assertEqual(load_groups(), window.groups)
        self.assertTrue((family / "Valheim" / "Coast" / "world.json").is_file())  # nothing in it is touched

    def test_a_missing_group_folder_is_only_dropped_when_the_player_says(self):
        from worldtorch.app_config import SharedGroup, add_group, load_groups
        from worldtorch.gui import app
        from worldtorch.shared_root import prepare_shared_root
        here = prepare_shared_root(self.root / "WorldTorch (Here)", "Here")
        add_group("Here", here)
        add_group("Gone", self.root / "WorldTorch (Gone)")
        add_group("Moved", self.root / "WorldTorch (Moved)")
        moved_to = prepare_shared_root(self.root / "Elsewhere" / "WorldTorch (Moved)", "Moved")

        # Not now: every group is kept, nothing saved differently.
        groups = app.choose_groups(ask_missing=lambda group, others: group)
        self.assertEqual([group.name for group in groups], ["Here", "Gone", "Moved"])
        self.assertEqual(load_groups(), groups)

        # Remove one, find the other.
        answers = {"Gone": None, "Moved": SharedGroup("Moved", moved_to)}
        groups = app.choose_groups(ask_missing=lambda group, others: answers[group.name])
        self.assertEqual(groups, [SharedGroup("Here", here), SharedGroup("Moved", moved_to)])
        self.assertEqual(load_groups(), groups)

    def test_a_missing_group_folder_never_takes_another_groups_folder(self):
        from PySide6.QtWidgets import QMessageBox
        from worldtorch.app_config import SharedGroup, add_group, load_groups
        from worldtorch.gui import app
        from worldtorch.shared_root import prepare_shared_root
        alfa = prepare_shared_root(self.root / "WorldTorch (AlfaSquad)", "AlfaSquad")
        add_group("AlfaSquad", alfa)
        add_group("TestGroup2", self.root / "WorldTorch (TestGroup2)")  # its folder was deleted

        # The missing group is told about the other groups, whose folders it can't take.
        seen = []
        app.choose_groups(ask_missing=lambda group, others: seen.append((group.name, others)) or group)
        self.assertEqual(seen, [("TestGroup2", [SharedGroup("AlfaSquad", alfa)])])

        # Find it on the other group's folder: refused, and asked again (here: cancelled).
        missing = load_groups()[1]
        with mock.patch("worldtorch.gui.app.QFileDialog.getExistingDirectory", side_effect=[str(alfa), ""]), \
                mock.patch("worldtorch.gui.app.QMessageBox.warning") as warning:
            self.assertIsNone(app.pick_moved_group_folder(missing, [SharedGroup("AlfaSquad", alfa)]))
        warning.assert_called_once()
        self.assertIn("AlfaSquad", warning.call_args.args[2])

        # A folder no group of this PC uses, but whose marker names another group: only if the player says.
        other = prepare_shared_root(self.root / "WorldTorch (Someone Else)", "Someone Else")
        with mock.patch("worldtorch.gui.app.QFileDialog.getExistingDirectory", side_effect=[str(other), ""]), \
                mock.patch("worldtorch.gui.app.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            self.assertIsNone(app.pick_moved_group_folder(missing, [SharedGroup("AlfaSquad", alfa)]))
        with mock.patch("worldtorch.gui.app.QFileDialog.getExistingDirectory", return_value=str(other)), \
                mock.patch("worldtorch.gui.app.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            self.assertEqual(app.pick_moved_group_folder(missing, [SharedGroup("AlfaSquad", alfa)]),
                             SharedGroup("Someone Else", other))  # renamed for everyone: it takes the new name
        self.assertEqual(load_groups(), [SharedGroup("AlfaSquad", alfa), missing])  # nothing saved by picking

    def test_a_groups_nickname_and_player_name_are_set_on_this_pc(self):
        from types import SimpleNamespace
        from worldtorch.app_config import SharedGroup, add_group, load_groups
        from worldtorch.gui.main_window import PLAYING, MainWindow
        from worldtorch.shared_root import prepare_shared_root, read_group_name
        shared = prepare_shared_root(self.root / "WorldTorch (Shared)", "Shared")
        friends = prepare_shared_root(self.root / "WorldTorch (Work Friends)", "Work Friends")
        add_group("Shared", shared)
        groups = add_group("Work Friends", friends)
        window = MainWindow(self.noel, auto_refresh=False, groups=groups)
        self.addCleanup(window.deleteLater)

        # The name is unchanged, so nothing is renamed for everyone: only this PC's nickname and player name change.
        with mock.patch("worldtorch.gui.main_window.ask_about_renaming_group_folder") as ask, \
                mock.patch.object(window, "refresh"):
            self.assertTrue(window.apply_group_settings(groups[0], "Shared", "Shared", "Our lot", "Noel S"))
        ask.assert_not_called()
        self.assertEqual(load_groups(), [SharedGroup("Shared", shared, "Our lot", "Noel S"),
                                         SharedGroup("Work Friends", friends)])  # same folders, same order
        self.assertEqual(window.groups, load_groups())
        self.assertEqual(read_group_name(shared), "Shared")  # nothing changes for anyone else
        window._fill_groups_menu()
        self.assertEqual(window.groups_menu.actions()[0].text(), "Our lot")
        in_shared = window._identity_for(SimpleNamespace(folder=shared / "Valheim" / "Coast"))
        self.assertEqual((in_shared.player_id, in_shared.player_name), (self.noel.player_id, "Noel S"))
        self.assertEqual(window._identity_for(SimpleNamespace(folder=friends / "Valheim" / "Coast")), self.noel)

        with mock.patch("worldtorch.gui.main_window.QMessageBox.warning") as warning:  # names here stay unique
            self.assertFalse(window.apply_group_settings(window.groups[1], "Work Friends", "Work Friends", "our lot",
                                                         ""))
        warning.assert_called_once()
        window.phase = PLAYING
        with mock.patch("worldtorch.gui.main_window.QMessageBox.information") as information:
            self.assertFalse(window.apply_group_settings(window.groups[1], "Work Friends", "Work Friends", "",
                                                         "Other"))  # not during a session
        information.assert_called_once()
        self.assertEqual(load_groups()[1], SharedGroup("Work Friends", friends))

    def test_the_settings_windows_show_and_collect_the_settings(self):
        from PySide6.QtWidgets import QDialog
        from worldtorch.app_config import SharedGroup, game_start_timeout_minutes, silent_update
        from worldtorch.gui.main_window import MainWindow
        from worldtorch.gui.settings_windows import AppSettings, AppSettingsDialog, GroupSettingsDialog
        from worldtorch.identity import create_identity
        from worldtorch.shared_root import prepare_shared_root
        identity = create_identity("Noel")
        window = MainWindow(identity, auto_refresh=False, groups=[])
        self.addCleanup(window.deleteLater)
        with mock.patch.object(window, "open_app_settings") as open_app_settings:
            window.player_button.click()  # the name at the top is a shortcut to App settings
        open_app_settings.assert_called_once_with()

        current = AppSettings("Noel", True, 2, "0.2.0.dev2", self.root / "not installed", self.root,
                              self.root / "worldtorch.log")
        opened = []
        dialog = AppSettingsDialog(None, current, open_path=opened.append)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.uninstall_button.isEnabled())  # running from source: nothing to uninstall
        self.assertFalse(dialog.install_folder_button.isEnabled())  # not installed here
        self.assertFalse(dialog.log_button.isEnabled())  # no log file yet
        dialog.settings_folder_button.click()
        self.assertEqual(opened, [str(self.root)])
        self.assertEqual(dialog.chosen(), current)  # nothing changed yet
        dialog.player_name_edit.setText(" Noel B ")
        dialog.silent_update_check.setChecked(False)
        dialog.timeout_spin.setValue(5)
        with mock.patch.object(window, "refresh"):
            window.apply_app_settings(current, dialog.chosen())
        self.assertFalse(silent_update())
        self.assertEqual(game_start_timeout_minutes(), 5)
        self.assertEqual(window.identity.player_name, "Noel B")
        self.assertIn("Noel B", window.player_button.text())

        installed = AppSettings("Noel", True, 2, "0.2.0.dev3", self.root, self.root, self.root / "worldtorch.log",
                                uninstall_available=True)
        dialog = AppSettingsDialog(None, installed, open_path=opened.append)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.uninstall_button.isEnabled())
        dialog.uninstall_button.click()  # closes the window and leaves it to the main window
        self.assertTrue(dialog.uninstall_requested)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

        old = prepare_shared_root(self.root / "WorldTorch (Old)", "Old")
        group = SharedGroup("Old", old, player_name="Noel O")
        moved = SharedGroup("New", self.root / "WorldTorch (New)", player_name="Noel O")
        forget = mock.Mock(return_value=True)
        dialog = GroupSettingsDialog(None, group, "Old", "Noel B", change_folder=lambda chosen: moved, forget=forget,
                                     open_path=opened.append)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.chosen(), ("Old", "", "Noel O"))
        self.assertIn("Noel B", dialog.player_name_edit.placeholderText())  # the default name, if left empty
        dialog.open_folder_button.click()
        self.assertEqual(opened[-1], str(old))
        dialog._change_group_folder()  # found under its new name: the unedited name follows it
        self.assertEqual((dialog.group, dialog.group_name, dialog.chosen()[0]), (moved, "New", "New"))
        self.assertFalse(dialog.open_folder_button.isEnabled())  # its new folder isn't there in this test
        dialog._forget_group()
        forget.assert_called_once_with(moved)
        self.assertTrue(dialog.forgotten)

    def test_renaming_a_group_for_everyone_renames_its_marker_and_folder(self):
        from worldtorch.app_config import add_group, load_groups
        from worldtorch.gui import main_window
        from worldtorch.app_config import rename_group
        from worldtorch.gui.main_window import PLAYING, RENAME_FOR_EVERYONE, MainWindow
        from worldtorch.profiles import load_profile
        from worldtorch.shared_root import find_world_folders, prepare_shared_root, read_group_name, world_folder
        old = prepare_shared_root(self.root / "WorldTorch (Old)", "Old")
        create_world(world_folder(old, load_profile("valheim"), "Coast"), "Coast", "valheim")
        friends = prepare_shared_root(self.root / "WorldTorch (Work Friends)", "Work Friends")
        add_group("Old", old)
        groups = add_group("Work Friends", friends)
        window = MainWindow(self.noel, auto_refresh=False, groups=groups)
        self.addCleanup(window.deleteLater)

        # Cancelled: nothing changes.
        with mock.patch.object(main_window, "ask_about_renaming_group_folder", return_value=None) as ask:
            self.assertFalse(window.rename_group(window.groups[0], "Crew"))
        ask.assert_called_once()
        self.assertIn("WorldTorch (Crew)", ask.call_args.args)
        self.assertEqual(load_groups()[0].name, "Old")
        self.assertEqual(read_group_name(old), "Old")

        # Not to another group's name, nor a name no folder can have, nor during a session, nor once cancelled.
        with mock.patch("worldtorch.gui.main_window.QMessageBox.warning") as warning:
            self.assertFalse(window.rename_group(window.groups[0], "work friends"))
            self.assertFalse(window.rename_group(window.groups[0], "???"))
        self.assertEqual(warning.call_count, 2)
        with mock.patch("worldtorch.gui.main_window.QInputDialog.getText", return_value=("Crew", False)):
            self.assertFalse(window.rename_group(window.groups[0]))
        window.phase = PLAYING
        with mock.patch("worldtorch.gui.main_window.QMessageBox.information") as information:
            self.assertFalse(window.rename_group(window.groups[0], "Crew"))
        information.assert_called_once()
        window.phase = "idle"
        self.assertEqual([group.name for group in load_groups()], ["Old", "Work Friends"])

        # For everyone: the marker gets the name and the folder is renamed to WorldTorch (<name>); this PC follows.
        with mock.patch.object(main_window, "ask_about_renaming_group_folder", return_value=RENAME_FOR_EVERYONE), \
                mock.patch.object(window, "refresh"):
            self.assertTrue(window.rename_group(window.groups[0], "Crew"))
        renamed = self.root / "WorldTorch (Crew)"
        self.assertEqual([(group.name, group.path) for group in load_groups()],
                         [("Crew", renamed), ("Work Friends", friends)])
        self.assertEqual(window.groups, load_groups())
        self.assertFalse(old.exists())
        self.assertEqual(read_group_name(renamed), "Crew")
        self.assertEqual(len(find_world_folders(renamed)), 1)  # its world is found in the renamed folder

        # This PC's record differs from the name its folder and marker already have: it's corrected, no question.
        window.groups = rename_group(renamed, "Other")
        with mock.patch.object(main_window, "ask_about_renaming_group_folder") as ask, \
                mock.patch.object(window, "refresh"):
            self.assertTrue(window.rename_group(window.groups[0], "Crew"))
            self.assertFalse(window.rename_group(window.groups[0], "Crew"))  # nothing left to rename
        ask.assert_not_called()
        self.assertEqual([(group.name, group.path) for group in load_groups()],
                         [("Crew", renamed), ("Work Friends", friends)])

    def test_the_starting_game_message_stays_on_top(self):
        from PySide6.QtCore import Qt
        from worldtorch.gui.main_window import APPLICATION_NAME, ReminderDialog
        dialog = ReminderDialog(None, "Starting Valheim: Coast", ["Copied in the latest save."],
                                ["Pick the local world \"Coast\"."], "The launcher waits in the tray.")
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertEqual(APPLICATION_NAME, "WorldTorch")

    def test_the_rename_question_says_who_must_reconnect(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QMessageBox
        from worldtorch.app_config import SharedGroup
        from worldtorch.gui.main_window import RENAME_FOR_EVERYONE, ask_about_renaming_group_folder
        seen = []

        def answer_for_everyone():
            box = next(widget for widget in self.application.topLevelWidgets()
                       if isinstance(widget, QMessageBox) and widget.isVisible())
            seen.append((box.informativeText(), [button.text() for button in box.buttons()]))
            next(button for button in box.buttons() if button.text() == "Rename for everyone").click()

        for folder in ("WorldTorch (Old)", "WorldTorch (Crew)"):
            QTimer.singleShot(0, answer_for_everyone)
            self.assertEqual(ask_about_renaming_group_folder(
                None, SharedGroup("Old", self.root / folder), "Crew", "WorldTorch (Crew)"), RENAME_FOR_EVERYONE)
        (renaming, renaming_buttons), (marker_only, _) = seen
        self.assertEqual(renaming_buttons, ["Rename for everyone", "Cancel"])  # a nickname is for this PC only
        self.assertIn("local nickname", renaming)
        self.assertIn("every other member of the group will need to reconnect", renaming)
        self.assertNotIn("reconnect theirs", marker_only)  # the folder keeps its name: nobody reconnects
        self.assertIn("nobody needs to reconnect", marker_only)

    def test_a_found_group_folder_keeps_the_groups_own_name(self):
        from worldtorch.app_config import SharedGroup
        from worldtorch.gui import app
        from worldtorch.shared_root import prepare_shared_root
        unnamed = prepare_shared_root(self.root / "WorldTorch (Shared)")  # a marker without a name
        named = prepare_shared_root(self.root / "WorldTorch (Family)", "Our Family")
        # A name only guessed from the old folder is guessed again from the new one.
        self.assertEqual(app.name_for_moved_group(
            SharedGroup("WorkTorch (Shared)", self.root / "WorkTorch (Shared)"), unnamed), "Shared")
        # A name the player gave is kept.
        self.assertEqual(app.name_for_moved_group(
            SharedGroup("Our Group", self.root / "WorkTorch (Shared)"), unnamed), "Our Group")
        # The folder's marker names the group: that's its own name.
        self.assertEqual(app.name_for_moved_group(
            SharedGroup("WorkTorch (Family)", self.root / "WorkTorch (Family)"), named), "Our Family")
        with mock.patch("worldtorch.gui.app.QFileDialog.getExistingDirectory", return_value=str(unnamed)):
            self.assertEqual(app.pick_moved_group_folder(SharedGroup("WorkTorch (Shared)",
                                                                     self.root / "WorkTorch (Shared)")),
                             SharedGroup("Shared", unnamed))


if __name__ == "__main__":
    unittest.main()
