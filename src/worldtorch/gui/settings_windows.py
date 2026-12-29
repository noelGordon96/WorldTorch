"""The settings windows, opened from the main window's Settings menu.

AppSettingsDialog (Settings > App settings): the player's default name (used
in every group without a name of its own), whether updates install without
asking, how long the window waits for the game to start, buttons that open
the install folder, the settings folder and the log file, the version, and
an Uninstall button (only for the installed app: it closes the window and
asks the main window to close WorldTorch and open the uninstaller).

GroupSettingsDialog (Settings > Groups > a group): the group's name (renamed
for everyone), its nickname on this PC, the player's name in it, its shared
folder (which can be changed), and buttons to open that folder or forget the
group on this PC.

Both only collect what the player changes: the main window carries it out
(MainWindow.open_app_settings, open_group_settings), so the same checks run
as anywhere else (not during a session, no two groups called the same...).
Opening a folder or changing or forgetting the group happen straight away,
through the callables the window passes in.
"""

import os
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from ..app_config import MAXIMUM_GAME_START_TIMEOUT_MINUTES, MINIMUM_GAME_START_TIMEOUT_MINUTES

UNINSTALL_TIP = "Close WorldTorch and open the uninstaller."
UNINSTALL_NOT_INSTALLED_TIP = "Only the installed app can be uninstalled (this one is running from source)."


@dataclass(frozen=True)
class AppSettings:
    """What the App settings window shows; the first three can be changed there."""
    default_player_name: str
    silent_update: bool
    game_start_timeout_minutes: int
    version: str
    install_folder: Path
    settings_folder: Path
    log_file: Path
    uninstall_available: bool = False  # only the installed app can be uninstalled


def _heading(text):
    label = QLabel(text)
    label.setObjectName("dialogTitle")
    return label


def _note(text):
    label = QLabel(text)
    label.setObjectName("mutedText")
    label.setWordWrap(True)
    return label


def _row(*widgets):
    """Widgets side by side, the first one taking the spare room."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    for index, widget in enumerate(widgets):
        layout.addWidget(widget, 1 if index == 0 else 0)
    return row


def _open_path(parent, path, opener):
    """Open a folder or file in Windows (opener: os.startfile), saying so if it can't be."""
    try:
        opener(str(path))
    except OSError as error:
        QMessageBox.warning(parent, "Open", f"Couldn't open {path}: {error}")


class AppSettingsDialog(QDialog):
    """Settings for the whole app on this PC. chosen() gives the settings
    as the player left them."""

    def __init__(self, parent, settings, open_path=os.startfile):
        super().__init__(parent)
        self.settings = settings
        self._open_with = open_path
        self.setWindowTitle("App settings")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(10)
        layout.addWidget(_heading("App settings"))

        self.player_name_edit = QLineEdit(settings.default_player_name)
        self.silent_update_check = QCheckBox("Install updates without asking")
        self.silent_update_check.setChecked(settings.silent_update)
        self.silent_update_check.setToolTip("Off: you're asked before each update is downloaded.")
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(MINIMUM_GAME_START_TIMEOUT_MINUTES, MAXIMUM_GAME_START_TIMEOUT_MINUTES)
        self.timeout_spin.setSuffix(" min")
        self.timeout_spin.setValue(settings.game_start_timeout_minutes)
        self.timeout_spin.setToolTip("How long the launcher waits for the game to start before offering to put the "
                                     "world back.")
        form = QFormLayout()
        form.addRow("Default player name:", self.player_name_edit)
        form.addRow("", _note("Used in every group that has no name of its own for you (Group settings)."))
        form.addRow("Updates:", self.silent_update_check)
        form.addRow("Game launch timeout:", self.timeout_spin)
        layout.addLayout(form)

        self.install_folder_button = self._open_button("Open install folder", settings.install_folder,
                                                       settings.install_folder.is_dir(),
                                                       "Not installed on this PC (running from source).")
        self.settings_folder_button = self._open_button("Open settings folder", settings.settings_folder,
                                                        settings.settings_folder.is_dir(),
                                                        "The settings folder hasn't been made yet.")
        self.log_button = self._open_button("Open log", settings.log_file, settings.log_file.is_file(),
                                            "There's no log file yet.")
        folders = QHBoxLayout()
        for button in (self.install_folder_button, self.settings_folder_button, self.log_button):
            folders.addWidget(button)
        folders.addStretch(1)
        layout.addLayout(folders)
        layout.addWidget(_note("Send the log file in when something goes wrong: it says what the launcher did."))

        self.uninstall_requested = False
        self.uninstall_button = QPushButton("Uninstall...")
        self.uninstall_button.setEnabled(settings.uninstall_available)
        self.uninstall_button.setToolTip(UNINSTALL_TIP if settings.uninstall_available else UNINSTALL_NOT_INSTALLED_TIP)
        self.uninstall_button.clicked.connect(self._request_uninstall)
        version_label = QLabel(f"Version {settings.version}")
        version_label.setObjectName("mutedText")
        version_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bottom = QHBoxLayout()
        bottom.addWidget(version_label)
        bottom.addStretch(1)
        bottom.addWidget(self.uninstall_button)
        layout.addLayout(bottom)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept_settings)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(560, self.sizeHint().height())

    def _open_button(self, text, path, available, unavailable_tip):
        button = QPushButton(text)
        button.setEnabled(available)
        button.setToolTip(str(path) if available else unavailable_tip)
        button.clicked.connect(lambda: _open_path(self, path, self._open_with))
        return button

    def chosen(self):
        """The settings as the player left them."""
        return replace(self.settings, default_player_name=self.player_name_edit.text().strip(),
                       silent_update=self.silent_update_check.isChecked(),
                       game_start_timeout_minutes=self.timeout_spin.value())

    def _request_uninstall(self):
        """Close the window (unsaved changes are dropped) and leave the
        uninstall to the main window: uninstall_requested."""
        self.uninstall_requested = True
        self.reject()

    def _accept_settings(self):
        if not self.player_name_edit.text().strip():
            QMessageBox.warning(self, "App settings", "Your default player name can't be empty.")
            return
        self.accept()


class GroupSettingsDialog(QDialog):
    """One group's settings. chosen() gives its name, nickname and the
    player's name in it as the player left them. change_folder(group) asks
    where the group's folder is now and returns the group as it is then (or
    None if nothing changed); forget(group) forgets the group on this PC and
    returns whether it did, which closes the window."""

    def __init__(self, parent, group, group_name, default_player_name, change_folder, forget,
                 open_path=os.startfile):
        super().__init__(parent)
        self.group = group
        self.group_name = group_name
        self.forgotten = False
        self._change_folder = change_folder
        self._forget = forget
        self._open_with = open_path
        self.setWindowTitle("Group settings")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(10)
        self.heading = _heading(group.display_name)
        layout.addWidget(self.heading)

        self.name_edit = QLineEdit(group_name)
        self.nickname_edit = QLineEdit(group.nickname)
        self.nickname_edit.setPlaceholderText("None: it's called by its group name")
        self.player_name_edit = QLineEdit(group.player_name)
        self.player_name_edit.setPlaceholderText(f"{default_player_name} (your default name)")
        self.folder_label = QLabel()
        self.folder_label.setWordWrap(True)
        self.folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        change_button = QPushButton("Change...")
        change_button.setToolTip("Point this group at where its shared folder is now (say, after it moved).")
        change_button.clicked.connect(self._change_group_folder)
        form = QFormLayout()
        form.addRow("Group name:", self.name_edit)
        form.addRow("", _note("Renamed for everyone in the group."))
        form.addRow("Local nickname:", self.nickname_edit)
        form.addRow("", _note("What it's called on this PC only."))
        form.addRow("Your player name:", self.player_name_edit)
        form.addRow("", _note("What the others see in this group's worlds. Empty: your default name."))
        form.addRow("Group folder:", _row(self.folder_label, change_button))
        layout.addLayout(form)

        self.open_folder_button = QPushButton("Open group folder")
        self.open_folder_button.clicked.connect(lambda: _open_path(self, self.group.path, self._open_with))
        forget_button = QPushButton("Forget group on this PC...")
        forget_button.setToolTip("Its worlds stop showing here. Its shared folder and worlds aren't touched.")
        forget_button.clicked.connect(self._forget_group)
        actions = QHBoxLayout()
        actions.addWidget(self.open_folder_button)
        actions.addStretch(1)
        actions.addWidget(forget_button)
        layout.addLayout(actions)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept_settings)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._show_folder()
        self.resize(600, self.sizeHint().height())

    def _show_folder(self):
        found = self.group.path.is_dir()
        self.folder_label.setText(str(self.group.path) if found else f"{self.group.path} (not found)")
        self.open_folder_button.setEnabled(found)

    def _change_group_folder(self):
        changed = self._change_folder(self.group)
        if changed is None:
            return
        # A folder found under a new name (renamed for everyone) brings its name; an unedited name follows it.
        if self.name_edit.text().strip() == self.group_name:
            self.name_edit.setText(changed.name)
        self.group, self.group_name = changed, changed.name
        self.heading.setText(changed.display_name)
        self._show_folder()

    def _forget_group(self):
        if self._forget(self.group):
            self.forgotten = True
            self.reject()

    def chosen(self):
        """(group name, nickname, player name) as the player left them."""
        return (self.name_edit.text().strip(), self.nickname_edit.text().strip(),
                self.player_name_edit.text().strip())

    def _accept_settings(self):
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Group settings", "The group needs a name.")
            return
        self.accept()
