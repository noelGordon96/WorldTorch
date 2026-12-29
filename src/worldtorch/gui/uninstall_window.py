"""The uninstaller's windows: the app's exe run as "Uninstall WorldTorch.exe"
(installation.is_uninstaller), or with --uninstall, opens these instead of
the main window. The work itself is in uninstall.py.

1. If WorldTorch is running, it won't go on: it says so, with Try again
   and Cancel. Started by the app's Uninstall button (--from-app), it first
   waits a little for the app to finish closing.
2. If anything on this PC isn't in good standing (uninstall.
   find_uninstall_blockers), it lists the worlds holding it up and offers
   to open WorldTorch, where locks are released and worlds put back. It
   never releases a lock itself.
3. Otherwise UninstallDialog says plainly that only this PC is affected and
   shared worlds have to be removed by hand, with a checkbox to also clear
   this PC's settings. Both checks run again when the player confirms.
4. Once it's done it says what was removed (and anything that couldn't
   be), and the uninstaller deletes itself after it closes.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QMessageBox, QVBoxLayout

from .. import installation, uninstall
from ..activity_log import log_line
from ..app_config import app_home_folder, load_groups
from ..identity import load_identity

UNINSTALL_TITLE = "Uninstall WorldTorch"
SHARED_WORLDS_NOTE = ("Shared group folders and shared worlds aren't touched: they belong to the whole group. To "
                      "remove a shared world, delete its folder by hand (check first that nobody in the group still "
                      "plays it).")


def _label(text, object_name=None):
    label = QLabel(text)
    label.setWordWrap(True)
    if object_name:
        label.setObjectName(object_name)
    return label


class UninstallDialog(QDialog):
    """Confirms the uninstall. clear_settings() says whether the player also
    chose to clear this PC's settings."""

    def __init__(self, parent=None, settings_folder=None):
        super().__init__(parent)
        settings_folder = app_home_folder() if settings_folder is None else settings_folder
        self.setWindowTitle(UNINSTALL_TITLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(10)
        layout.addWidget(_label(UNINSTALL_TITLE, "dialogTitle"))
        layout.addWidget(_label("This removes WorldTorch from this PC only: the app, its installed version, and the "
                                "shortcuts it made (on the desktop and in the Start menu)."))
        self.shared_worlds_label = _label(SHARED_WORLDS_NOTE)
        self.shared_worlds_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.shared_worlds_label)
        self.clear_settings_check = QCheckBox("Also clear this PC's settings")
        layout.addWidget(self.clear_settings_check)
        layout.addWidget(_label(f"Your player name and ID, your groups, where each game saves, local backups and the "
                                f"log, in {settings_folder}. Leave it unticked to pick up where you left off if you "
                                "install WorldTorch again.", "mutedText"))
        buttons = QDialogButtonBox()
        self.uninstall_button = buttons.addButton("Uninstall", QDialogButtonBox.ButtonRole.DestructiveRole)
        cancel_button = buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        cancel_button.setDefault(True)
        self.uninstall_button.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(560, self.sizeHint().height())

    def clear_settings(self):
        return self.clear_settings_check.isChecked()


def ask_to_close_running_app(parent=None, find=uninstall.find_running_apps):
    """While WorldTorch is running, say it has to be closed first, with Try
    again and Cancel. True once it isn't running; False if cancelled."""
    while find():
        box = QMessageBox(parent)
        box.setWindowTitle(UNINSTALL_TITLE)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("WorldTorch is running, so it can't be uninstalled.")
        box.setInformativeText("Close it first (if it's in the system tray, right-click its icon and choose Quit), "
                               "then choose Try again.")
        retry_button = box.addButton("Try again", QMessageBox.ButtonRole.AcceptRole)
        cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(retry_button)
        box.setEscapeButton(cancel_button)
        box.exec()
        if box.clickedButton() is not retry_button:
            return False
    return True


def show_blockers(blockers, parent=None, launch_app=None):
    """Say the uninstall is held up, listing the blockers, and offer to open
    WorldTorch (launch_app) to sort them out. Returns whether it was opened."""
    launch_app = launch_app or (lambda: installation.launch(installation.installed_executable()))
    box = QMessageBox(parent)
    box.setWindowTitle(UNINSTALL_TITLE)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText("WorldTorch can't be uninstalled until these are sorted out:")
    listed = "\n".join(f"• {blocker.place}: {blocker.reason}" for blocker in blockers)
    box.setInformativeText(f"{listed}\n\nUninstalling now would leave a lock stranded for the rest of the group. "
                           "Open WorldTorch, release or put back what's listed, then run the uninstaller again.")
    open_button = box.addButton("Open WorldTorch", QMessageBox.ButtonRole.AcceptRole)
    close_button = box.addButton(QMessageBox.StandardButton.Close)
    open_button.setEnabled(installation.installed_executable().is_file())
    box.setDefaultButton(open_button if open_button.isEnabled() else close_button)
    box.setEscapeButton(close_button)
    box.exec()
    if box.clickedButton() is not open_button:
        return False
    try:
        launch_app()
    except OSError as error:
        QMessageBox.warning(parent, UNINSTALL_TITLE, f"Couldn't open WorldTorch: {error}")
        return False
    return True


def _check_good_standing(parent=None):
    """Whether everything on this PC is in good standing; if not, the blockers
    are shown (show_blockers). Settings that can't be read count as not."""
    QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        identity = load_identity()
        blockers = uninstall.find_uninstall_blockers(identity, load_groups())
    except (OSError, ValueError, KeyError) as error:
        QGuiApplication.restoreOverrideCursor()
        QMessageBox.critical(parent, UNINSTALL_TITLE, f"Couldn't read this PC's WorldTorch settings, so the worlds "
                             f"can't be checked and it isn't uninstalled: {error}")
        return False
    QGuiApplication.restoreOverrideCursor()
    if blockers:
        show_blockers(blockers, parent)
        return False
    return True


def run_uninstaller(from_app=False):
    """The uninstaller, from its first check to the last message. Returns
    the process's exit code."""
    if from_app:
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        uninstall.wait_for_app_to_close()
        QGuiApplication.restoreOverrideCursor()
    if not ask_to_close_running_app() or not _check_good_standing():
        return 0
    dialog = UninstallDialog()
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return 0
    # Checked again: the app may have been opened, or a world taken, while the window was up.
    if not ask_to_close_running_app() or not _check_good_standing():
        return 0
    clear_settings = dialog.clear_settings()
    if not clear_settings:
        log_line("Uninstalled WorldTorch from this PC (settings kept).")
    result = uninstall.uninstall(clear_settings)
    if installation.is_uninstaller():
        try:
            uninstall.schedule_self_delete(installation.running_executable(), installation.install_folder())
        except OSError as error:
            result.problems.append(f"The uninstaller couldn't arrange to delete itself ({error}); delete "
                                   f"{installation.running_executable()} by hand.")
    show_result(result, clear_settings)
    return 0 if result.succeeded else 1


def show_result(result, clear_settings, parent=None):
    """Say the uninstall is done, and what couldn't be removed, if anything."""
    kept = "" if clear_settings else (f"\n\nYour settings were kept in {app_home_folder()}, so installing WorldTorch "
                                      "again picks up where you left off.")
    if result.succeeded:
        QMessageBox.information(parent, UNINSTALL_TITLE,
                                f"WorldTorch was removed from this PC.\n\n{SHARED_WORLDS_NOTE}{kept}")
        return
    problems = "\n".join(f"• {problem}" for problem in result.problems)
    QMessageBox.warning(parent, UNINSTALL_TITLE,
                        f"WorldTorch was uninstalled, but some of it couldn't be removed:\n{problems}\n\n"
                        f"{SHARED_WORLDS_NOTE}{kept}")
