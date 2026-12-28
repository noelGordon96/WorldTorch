"""Tests for the log files kept after the app closes: the app log, each
world's log and each player's log in a group folder."""

import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from worldtorch import activity_log
from worldtorch.activity_log import (
    app_log_path, log_line, log_world_event, player_log_path, world_log_path,
)
from worldtorch.identity import APP_HOME_ENVIRONMENT_VARIABLE, Identity
from worldtorch.shared_root import prepare_shared_root, world_folder
from worldtorch.profiles import load_profile
from worldtorch.world import create_world


class ActivityLogTests(unittest.TestCase):
    def setUp(self):
        self.temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_folder.cleanup)
        self.root = Path(self.temporary_folder.name)
        environment = mock.patch.dict(os.environ, {APP_HOME_ENVIRONMENT_VARIABLE: str(self.root / "app_home")})
        environment.start()
        self.addCleanup(environment.stop)
        self.group = prepare_shared_root(self.root / "WorldTorch (Crew)", "Crew")
        self.world = create_world(world_folder(self.group, load_profile("valheim"), "Shared World"), "Shared World",
                                  "valheim", game_world_name="Shared")
        self.noel = Identity(uuid.uuid4().hex, "Noel")

    def read_lines(self, path):
        return Path(path).read_text(encoding="utf-8").splitlines()

    def test_a_line_goes_in_the_app_log_tagged_with_its_world_and_in_the_players_log(self):
        log_line("Couldn't refresh the worlds.")
        log_line("Claiming \"Shared World\"...", self.world, self.noel)
        app_lines = self.read_lines(app_log_path())
        self.assertTrue(app_lines[0].endswith("  Couldn't refresh the worlds."))
        self.assertTrue(app_lines[1].endswith("  [Shared World]  Claiming \"Shared World\"..."))
        player_lines = self.read_lines(player_log_path(self.group, self.noel.player_id))
        self.assertEqual(len(player_lines), 1)  # only the group's worlds' lines
        self.assertTrue(player_lines[0].endswith("  Noel  [Shared World]  Claiming \"Shared World\"..."))
        self.assertFalse(world_log_path(self.world).exists())  # not a world event

    def test_a_world_event_goes_in_the_world_log_too(self):
        log_world_event(self.world, self.noel, "Took the world.\nTwo lines become one.")
        (world_line,) = self.read_lines(world_log_path(self.world))
        self.assertTrue(world_line.endswith("  Noel  Took the world. Two lines become one."))
        self.assertTrue(self.read_lines(app_log_path())[0].endswith("  [Shared World]  Took the world. Two lines "
                                                                    "become one."))
        self.assertEqual(len(self.read_lines(player_log_path(self.group, self.noel.player_id))), 1)

    def test_a_world_outside_a_group_folder_has_no_players_log(self):
        loose = create_world(self.root / "loose" / "World", "Loose", "valheim")
        log_line("Hello.", loose, self.noel)
        self.assertFalse((self.root / "loose" / activity_log.PLAYER_LOGS_FOLDER_NAME).exists())
        self.assertTrue(self.read_lines(app_log_path())[0].endswith("  [Loose]  Hello."))

    def test_a_world_log_that_cant_be_written_is_noted_in_the_app_log(self):
        blocker = self.root / "a file, not a folder"
        blocker.write_text("")
        with mock.patch("worldtorch.activity_log.world_log_path", return_value=blocker / "world.log"):
            log_world_event(self.world, self.noel, "Took the world.")
        self.assertIn("Couldn't write this to the world log: Took the world.", self.read_lines(app_log_path())[0])

    def test_a_log_that_grows_too_big_is_moved_aside(self):
        with mock.patch.object(activity_log, "MAXIMUM_LOG_BYTES", 100):
            for number in range(5):
                log_line(f"Line {number} " + "x" * 40)
        old_lines = self.read_lines(app_log_path().with_name("worldtorch.old.log"))
        new_lines = self.read_lines(app_log_path())
        self.assertTrue(new_lines[-1].startswith(old_lines[0][:4]))  # both have time stamps
        self.assertIn("Line 4 ", new_lines[-1])
        self.assertLess(len(new_lines), 5)

    def test_time_stamps_carry_the_utc_offset(self):
        self.assertRegex(activity_log.time_stamp(), r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d[+-]\d\d:\d\d$")


if __name__ == "__main__":
    unittest.main()
