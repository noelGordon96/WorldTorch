"""Tests for game profile loading and validation.

Run from the repo folder:  python -m unittest discover tests
"""

import copy
import re
import tempfile
import unittest
from pathlib import Path

from worldtorch.profiles import (
    ProfileError, _profile_from_data, available_profiles, check_game_world_name, load_profile,
)

VALID = {
    "format_version": 1,
    "name": "Example Game",
    "save": {
        "default_folder": "%USERPROFILE%\\AppData\\LocalLow\\Example\\saves",
        "files": ["{world}.sav", "{world}\\region.dat"],
        "settle_seconds": 5,
    },
    "launch": {"process_name": "example.exe", "steam_app_id": 123},
}


VALID_FOLDER = {
    "format_version": 1,
    "name": "Folder Game",
    "save": {
        "default_folder": "%USERPROFILE%\\AppData\\LocalLow\\Example\\worlds",
        "world_folder": "{world}",
        "ignore": ["cache*"],
        "finished_save": ["_main.*.ok"],
        "steam_cloud_folder": "worlds/{world}",
    },
    "launch": {"process_name": "example.exe", "steam_app_id": 123},
    "log": {
        "file": "%USERPROFILE%\\AppData\\LocalLow\\Example\\Player.log",
        "world_loaded": r"LoadWorld: (?P<world>.+)",
    },
}


def changed(section, key, value, base=VALID):
    data = copy.deepcopy(base)
    (data if section is None else data[section])[key] = value
    return data


def removed(section, key, base=VALID_FOLDER):
    data = copy.deepcopy(base)
    del (data if section is None else data[section])[key]
    return data


class ProfileTests(unittest.TestCase):
    def test_every_bundled_profile_loads(self):
        for name in available_profiles():
            with self.subTest(profile=name):
                load_profile(name)

    def test_valheim(self):
        profile = load_profile("valheim")
        self.assertEqual(profile.process_name, "valheim.exe")
        self.assertEqual(profile.steam_app_id, 892970)
        self.assertTrue(profile.world_is_folder)
        self.assertEqual(profile.world_folder_name("CommunityWorld"), "CommunityWorld")
        self.assertEqual(profile.steam_cloud_folder_name("CommunityWorld"), "worlds/CommunityWorld")
        self.assertTrue(profile.is_ignored_file("cacheMinimapHeight"))
        self.assertFalse(profile.is_ignored_file("_main.2.db2"))
        line = "12/24/2026 08:59:34: ZNet.LoadWorld: Northern Highlands (Northern Highlands), save number 0"
        self.assertEqual(re.search(profile.world_loaded_pattern, line).group("world"), "Northern Highlands")
        self.assertTrue(re.search(profile.world_closed_pattern, "12/24/2026 13:05:19: ZNet Shutdown"))
        self.assertFalse(re.search(profile.world_closed_pattern, "12/24/2026 13:05:20: ZNet OnDestroy"))

    def test_valid_example(self):
        profile = _profile_from_data("example", VALID)
        self.assertEqual(profile.save_file_names("Home"), ["Home.sav", "Home\\region.dat"])
        self.assertEqual(profile.world_file_names(None, "Home"), ["Home.sav", "Home/region.dat"])
        self.assertTrue(profile.is_world_file_name("Home/region.dat", "Home"))
        self.assertFalse(profile.is_world_file_name("Home/other.dat", "Home"))
        self.assertEqual(profile.settle_seconds, 5.0)
        self.assertIsNone(profile.log_file)

    def test_valid_folder_example(self):
        profile = _profile_from_data("example", VALID_FOLDER)
        with self.assertRaises(ProfileError):
            profile.save_file_names("Home")
        with tempfile.TemporaryDirectory() as folder:
            world = Path(folder) / "Home"
            world.mkdir()
            for name in ["_main.3.db2", "_main.3.ok", "a.chunk", "cacheBiome", ".a.chunk.ogs-tmp"]:
                (world / name).write_bytes(b"x")
            self.assertEqual(profile.world_file_names(folder, "Home"),
                             ["Home/_main.3.db2", "Home/_main.3.ok", "Home/a.chunk"])
            self.assertIsNone(profile.unfinished_save_reason(folder, "Home"))
            self.assertEqual(profile.find_local_worlds(folder), ["Home"])
            (world / "_main.4.ok").write_bytes(b"x")
            self.assertIsNotNone(profile.unfinished_save_reason(folder, "Home"))
            self.assertEqual(profile.find_local_worlds(folder), [])
        self.assertEqual(profile.world_file_names("C:\\nowhere-at-all", "Home"), [])
        for name in ["Home/x", "Home/sub/x"]:
            self.assertTrue(profile.is_world_file_name(name, "Home"), name)
        for name in ["Other/x", "Home/../x", "Home\\x", "/Home/x", "C:/Home/x", "Home/cacheBiome", "Home//x", "Home"]:
            self.assertFalse(profile.is_world_file_name(name, "Home"), name)

    def test_rejects_bad_profiles(self):
        bad = {
            "file without {world}": changed("save", "files", ["settings.ini"]),
            "wildcard": changed("save", "files", ["{world}*.sav"]),
            "parent folder": changed("save", "files", ["..\\{world}.sav"]),
            "absolute file": changed("save", "files", ["C:\\{world}.sav"]),
            "unknown placeholder": changed("save", "files", ["{world}{slot}.sav"]),
            "duplicate file": changed("save", "files", ["{world}.sav", "{world}.sav"]),
            "relative folder": changed("save", "default_folder", "saves"),
            "drive root folder": changed("save", "default_folder", "C:\\"),
            "settle too long": changed("save", "settle_seconds", 600),
            "process with path": changed("launch", "process_name", "bin\\example.exe"),
            "process not exe": changed("launch", "process_name", "example"),
            "steam id text": changed("launch", "steam_app_id", "123"),
            "unknown key": changed("save", "folder", "x"),
            "wrong version": changed(None, "format_version", 2),
            "files and folder": changed("save", "world_folder", "{world}"),
            "neither files nor folder": removed("save", "world_folder"),
            "ignore without folder": changed("save", "ignore", ["x*"]),
            "folder without {world}": changed("save", "world_folder", "worlds", VALID_FOLDER),
            "folder leaving": changed("save", "world_folder", "..\\{world}", VALID_FOLDER),
            "absolute folder": changed("save", "world_folder", "C:\\{world}", VALID_FOLDER),
            "ignore with path": changed("save", "ignore", ["sub\\cache*"], VALID_FOLDER),
            "finished not a list": changed("save", "finished_save", "_main.*.ok", VALID_FOLDER),
            "cloud folder leaving": changed("save", "steam_cloud_folder", "../{world}", VALID_FOLDER),
            "cloud folder without steam": changed("launch", "steam_app_id", None, VALID_FOLDER),
            "log relative": changed("log", "file", "Player.log", VALID_FOLDER),
            "log pattern broken": changed("log", "world_loaded", "LoadWorld: (", VALID_FOLDER),
            "log pattern without world": changed("log", "world_loaded", "LoadWorld: (.+)", VALID_FOLDER),
            "log without pattern": removed("log", "world_loaded"),
            "log closed pattern broken": changed("log", "world_closed", "Shutdown (", VALID_FOLDER),
            "log closed pattern empty": changed("log", "world_closed", "", VALID_FOLDER),
            "log unknown key": changed("log", "path", "x", VALID_FOLDER),
            "reminders not a list": changed("launch", "play_reminders", "Load {world}"),
            "reminder empty": changed("launch", "play_reminders", ["  "]),
            "play reminder with host": changed("launch", "play_reminders", ["Tell {host}"]),
            "join reminder unknown placeholder": changed("launch", "join_reminders", ["Join {server}"]),
        }
        for reason, data in bad.items():
            with self.subTest(reason=reason), self.assertRaises(ProfileError):
                _profile_from_data("example", data)

    def test_launch_reminders(self):
        self.assertEqual(_profile_from_data("example", VALID).play_reminders("Home"), [])
        data = changed("launch", "play_reminders", ["Load {world}.", "Tick Start server."])
        data["launch"]["join_reminders"] = ["Join {host}'s {world}."]
        profile = _profile_from_data("example", data)
        self.assertEqual(profile.play_reminders("Home"), ["Load Home.", "Tick Start server."])
        self.assertEqual(profile.join_reminders("Home", "Noel"), ["Join Noel's Home."])
        valheim = load_profile("valheim")
        self.assertTrue(any("Start server" in line for line in valheim.play_reminders("Home")))
        self.assertTrue(all("{" not in line for line in valheim.join_reminders("Home", "Noel")))

    def test_world_names_that_could_escape_are_refused(self):
        for name in ["", "..", "a\\b", "a/b", "C:x", "name.", " name", "a*b"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                check_game_world_name(name)
        check_game_world_name("Northern Highlands")


if __name__ == "__main__":
    unittest.main()
