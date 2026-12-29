"""The launcher's main window: pick a shared world, then play it.

Top: the app's name, Settings, Add world, and the player's default name
(click it to open App settings). Settings holds App settings (settings_windows.py: the
default player name, silent update, the game launch timeout, the install and
settings folders, the log file, the version, and Uninstall, which closes
WorldTorch and opens the uninstaller) and Groups: each group, opening its settings
window (its name, renamed for everyone, its nickname on this PC, the
player's name in it, and its folder: change it, open it, or forget the group
on this PC), then a divider, then Create new group and Join a group (one a
friend shared). A group's own player name is the one its claims and logs
carry (identity.identity_for_world).
Left: a card for each shared world in all the player's groups together, each
group's worlds coming from its own shared folder (shared root), with who has
it and, at the bottom, the group's name (two groups can have worlds with the
same name). Every world of a game uses the one save folder set for that
game on this PC; if none is known yet, Play asks for it once.
Right: the picked world's banner, what's going on, and a big Play button
(or whatever the main action is right now), with the other actions beside.
Bottom: the latest thing the launcher did; open it for the whole activity log.

Pick before launch: the world is taken and copied in before the game
starts, then a reminder says what was loaded and what to pick in the game.
When someone else has the world, Join host starts the game without taking
it. When the game exits, the world is put back; a popup only follows if
that failed (the result is in the activity log).

Play and Resume keep the window up while the world is taken and copied in,
with a progress bar under the actions, and the world's card shows each step
(Starting, Playing, Putting back, Syncing). Once the game is seen running,
the window hides to the system tray, which shows the app is running. If the
game isn't seen within the game launch timeout (2 minutes unless changed in
App settings), the window comes back and offers to put the
world back. When the game closes, the window comes back and shows the world
being put back, then Syncing (yellow) while the sync service uploads it,
then Ready. If the upload isn't done when the world is released, the card
stays on Syncing until each refresh finds it synced. If the game loads a
different world mid-session, the world is put back and released silently
(no popup, tray message or showing the window, which would take focus from
a full-screen game) and the session goes on until the game closes; then
the window comes back as usual, and the card says why ("Put back early:
Valheim loaded a different world."). Closing the window with no
session running exits the app; during a session it only hides (to the tray,
or minimized without one), and the session carries on until the world is put
back and released.

Only one session runs at a time. Statuses refresh in the background about
every 15 seconds; another player's stopped session is only recognised
after watching their claim not change for the stale time. At startup the
app checks GitHub for a new build (updater.py). Unless a friend in any
group is playing on an older version, it gets the build, copies it into
every group's folder and, with no session running, installs it and restarts.
That's without asking, unless the silent_update setting is false: then the
player is asked first, and no means nothing is downloaded or copied.
"""

import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from .. import __version__, installation, updater
from ..activity_log import app_log_path, log_line
from ..app_config import (
    DEFAULT_GAME_START_TIMEOUT_MINUTES, SharedGroup, add_group, app_home_folder, game_save_folder,
    game_start_timeout_minutes, move_group_folder, remove_group, rename_group, same_folder,
    set_game_start_timeout_minutes, set_group_nickname, set_group_player_name, set_silent_update, silent_update,
)
from ..claims import STALE_AFTER_SECONDS
from ..game import find_game_processes, launch_game
from ..identity import identity_for_world, rename_player
from ..lock import LockOutcome, clear_maintenance, set_maintenance
from ..saves import SaveError, read_snapshot
from ..session import PlaySession, SessionError, SessionTimings
from ..shared_root import (
    GroupFolderRenameError, find_world_folders, group_folder_name, group_name_from_folder, read_group_name,
    rename_shared_root,
)
from ..shortcuts import ShortcutError, create_desktop_shortcut
from ..storage import FileSyncState, get_provider
from . import theme
from .artwork import GameIcons, GamePictures
from .settings_windows import AppSettings, AppSettingsDialog, GroupSettingsDialog
from .setup_dialogs import AddWorldWizard, ask_new_group, ask_save_folder, ask_shared_group, carry_out_add_world
from .tasks import LineReporter, TaskRunner
from .widgets import STATUS_PILLS, CardEntry, HeroBanner, WorldCardList
from .world_status import (
    CLEAR_MAINTENANCE, JOIN_HOST, PLAY, PUT_BACK, RESUME, SET_MAINTENANCE, TAKE_OVER, WorldState,
    WorldStatusReader, combine_duplicate_copies,
)

RENAME_FOR_EVERYONE = "rename for everyone"


def ask_about_renaming_group_folder(parent, group, new_name, new_folder_name):
    """When a group is renamed (for everyone: the name goes into its shared
    folder's marker file, and the folder is renamed to new_folder_name to
    match), confirm it. If the folder's name changes, with a warning that
    every other member has to reconnect theirs. To call the group something
    else on this PC only, it gets a nickname instead (Group settings).
    Returns RENAME_FOR_EVERYONE, or None if cancelled."""
    folder_changes = group.path.name != new_folder_name
    box = QMessageBox(parent)
    box.setWindowTitle("Rename group")
    box.setIcon(QMessageBox.Icon.Warning if folder_changes else QMessageBox.Icon.Question)
    box.setText(f"Rename the group to \"{new_name}\" for everyone?")
    if folder_changes:
        everyone = (f"The new name goes into the group's shared folder, and the folder is renamed from "
                    f"\"{group.path.name}\" to \"{new_folder_name}\" to match.\n\n"
                    "Warning: every other member of the group will need to reconnect theirs. Their app will say the "
                    "group's folder is missing; they pick Find it... and choose the renamed folder. Desktop "
                    "shortcuts to the group's worlds need making again, and nobody can have one of its worlds "
                    "while the folder is renamed.")
    else:
        everyone = (f"The new name goes into the group's shared folder. The folder is already named "
                    f"\"{new_folder_name}\", so nobody needs to reconnect.")
    box.setInformativeText(
        f"{everyone}\n\nTo call the group something else on this PC only, give it a local nickname instead.")
    folder_button = box.addButton("Rename for everyone", QMessageBox.ButtonRole.AcceptRole)
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel_button)
    box.setEscapeButton(cancel_button)
    box.exec()
    return RENAME_FOR_EVERYONE if box.clickedButton() is folder_button else None


REFRESH_INTERVAL_MILLISECONDS = 15_000
ACTIVITY_LOG_HEIGHT = 170
# How long the window waits for the game to start is the game launch timeout in App settings
# (app_config.game_start_timeout_minutes).
GAME_START_POLL_MILLISECONDS = 2000  # while that offer is up, how often to look for the game again

ACTION_LABELS = {
    PLAY: "Play",
    RESUME: "Resume",
    PUT_BACK: "Put back",
    JOIN_HOST: "Join host",
    TAKE_OVER: "Take over",
    SET_MAINTENANCE: "Maintenance...",
    CLEAR_MAINTENANCE: "Clear maintenance",
}
APPLICATION_NAME = "WorldTorch"

# Session phases: only while playing may the launcher be quit anyway. Starting
# lasts until the game is seen running. Syncing: the world is back in the
# shared folder, waiting for the sync service to upload it before it's released.
# Put back early: the world was put back and released while the game runs on (it
# loaded a different world); the session lasts until the game closes.
IDLE, STARTING, PLAYING, PUTTING_BACK, SYNCING = "idle", "starting", "playing", "putting back", "syncing"
PUT_BACK_EARLY = "put back early"

# What the world's summary and details say during this player's own session.
SESSION_PHASE_TEXT = {
    STARTING: ("You're taking it.", "The launcher is taking the world, copying it in and starting the game. "
               "The window steps aside once the game is running."),
    PLAYING: ("You're playing.", "The world is yours while the game runs. When the game closes, the window comes "
              "back and puts the world back."),
    PUTTING_BACK: ("You're putting it back.", "The launcher is putting the world back and releasing it. Closing "
                   "the window doesn't stop this: it finishes in the background."),
    SYNCING: ("Syncing.", "The world is back in the shared folder, waiting for it to finish uploading. Then it's "
              "released. Closing the window doesn't stop this: it finishes in the background."),
    PUT_BACK_EARLY: ("Put back early.", "The world was put back and released while the game keeps running, so "
                     "other players can have it. Don't go back into it in this run of the game: close the game "
                     "and play it from the launcher. The window comes back when the game closes."),
}
# A world put back early, after the game closed: its card says why, and that it's free.
PUT_BACK_EARLY_DETAILS = "The world was put back and released while the game was still running. It's free to play."
# A world put back and released whose files hadn't finished uploading: shown until the sync service says they have.
STILL_SYNCING_TEXT = ("Syncing.", "The world was put back and released, but it hasn't finished uploading yet. Keep "
                      "this PC on and online until this says Ready.")


def put_back_early_text(reason):
    """The summary of a world put back early, e.g. "Put back early: Valheim loaded a different world."."""
    return f"Put back early: {reason}" if reason else SESSION_PHASE_TEXT[PUT_BACK_EARLY][0]


def describe_heartbeat_problems(report):
    """Lines for a heartbeat that wasn't all clear (empty if it was)."""
    lines = []
    if report.connection_lagging:
        lines.append("The last heartbeat hasn't uploaded yet. This PC may be offline.")
    for claim in report.competing_claims:
        lines.append(f"Another session is running: {claim.player_name}.")
    for claim in report.taken_over_by:
        lines.append(f"{claim.player_name} took over your session (they judged it stopped).")
    for path in report.conflicted_copies:
        lines.append(f"Conflicted copy in the shared folder: {path.name}")
    for problem in report.unreadable_files:
        lines.append(f"Unreadable claim: {problem}")
    return lines


def files_synced(provider, paths):
    """Whether the sync service has finished uploading every one of these files (False if it can't be told)."""
    try:
        return all(provider.file_sync_state(path) is FileSyncState.SYNCED for path in paths)
    except OSError:
        return False


def blank_tray_icon():
    """A plain placeholder for the tray if the app's icon file is missing: a
    blank rounded tile in the theme's colours (a fully clear icon couldn't be
    seen or clicked)."""
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(theme.BORDER))
    painter.setBrush(QColor(theme.SURFACE_RAISED))
    painter.drawRoundedRect(QRectF(2.5, 2.5, 27, 27), 6, 6)
    painter.end()
    return QIcon(pixmap)


class SessionSignals(QObject):
    """Tells the window, from the session's thread, which phase it's in, that
    the game is running, when the game is slow to start (with the
    GameStartQuestion the session waits on), and that the world was put back
    early while the game runs on (with why)."""
    phase = Signal(str)
    game_started = Signal()
    game_start_slow = Signal(object)
    put_back_early = Signal(str)


class GameStartQuestion:
    """The game hasn't started in time: the session's thread waits here
    (wait()) until the window answers (answer()) whether to keep waiting for
    the game or put the world back."""

    def __init__(self):
        self._answered = threading.Event()
        self.keep_waiting = False

    def answer(self, keep_waiting):
        self.keep_waiting = keep_waiting
        self._answered.set()

    def wait(self):
        self._answered.wait()
        return self.keep_waiting


class ReminderDialog(QDialog):
    """Shown as the game starts: what came from the shared world, and what to
    pick in the game (the launcher starts the game, not the world). It stays
    on top of other windows, so the starting game doesn't cover it before
    it's read."""

    def __init__(self, parent, title, loaded_lines, reminder_lines, footer):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(10)
        heading = QLabel(title)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        if loaded_lines:
            layout.addWidget(self._section("FROM THE SHARED WORLD"))
            layout.addWidget(self._text("\n".join(loaded_lines), muted=True))
        if reminder_lines:
            layout.addWidget(self._section("IN THE GAME"))
            numbered = "\n".join(f"{number}.  {line}" for number, line in enumerate(reminder_lines, start=1))
            layout.addWidget(self._text(numbered))
        if footer:
            layout.addSpacing(4)
            layout.addWidget(self._text(footer, muted=True))
        buttons = QDialogButtonBox()
        ok_button = buttons.addButton("Got it", QDialogButtonBox.ButtonRole.AcceptRole)
        ok_button.setObjectName("accentOutlineButton")
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self.resize(580, self.sizeHint().height())

    @staticmethod
    def _section(text):
        label = QLabel(text)
        label.setObjectName("sectionTitle")
        return label

    @staticmethod
    def _text(text, muted=False):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if muted:
            label.setObjectName("mutedText")
        return label


class MainWindow(QMainWindow):
    def __init__(self, identity, open_world_folder=None, auto_refresh=True, shared_root=None, groups=None,
                 open_world_id=None):
        super().__init__()
        self.identity = identity
        # The player's groups, each with its own shared folder. A lone shared_root counts as one group.
        # Without either (tests), no worlds are listed.
        if groups is None and shared_root is not None:
            groups = [SharedGroup(group_name_from_folder(shared_root), Path(shared_root))]
        self.groups = list(groups) if groups is not None else None
        self.group_names = {}  # world folder (lower case) -> its group's name, from the last refresh
        self.tasks = TaskRunner(self)
        self.reporter = LineReporter(self)
        self.reporter.line.connect(self.log)
        # A session's lines: the session writes them to the log files itself, tagged with its world.
        self.session_reporter = LineReporter(self)
        self.session_reporter.line.connect(self._show_line)
        self.session_signals = SessionSignals(self)
        self.session_signals.phase.connect(self._set_phase)
        self.session_signals.game_started.connect(self._game_started)
        self.session_signals.game_start_slow.connect(self._ask_about_slow_game_start)
        self.session_signals.put_back_early.connect(self._put_back_early)
        self.status_reader = WorldStatusReader()
        self.icons = GameIcons()
        self.pictures = GamePictures()
        self.statuses = []
        self.phase = IDLE
        self.session_world_folder = None
        self._refreshing = False
        # --world-id (desktop shortcuts) or --world (shortcuts made before world IDs): the world to open.
        self._pending_world_id = open_world_id or None
        self._pending_world_folder = Path(open_world_folder) if open_world_folder else None
        self._collected_lines = None  # lines reported while a session starts, for the reminder
        self._auto_play_row = None  # --world-id or --world: the row to play once the statuses are read
        self._world_task_running = False  # adding a world or changing maintenance
        self._closing = False  # set as the app shuts down; background waits check it
        # Worlds put back whose files hadn't finished uploading: world folder (lower case) -> (provider, the
        # shared save's file paths). Each refresh checks them; a world leaves once all its files are synced.
        self._syncing_worlds = {}
        # Worlds this player's session put back early (the game loaded a different world): world folder (lower
        # case) -> why. Its card says so while it stays free, until the next session of it starts.
        self._put_back_early_reasons = {}
        # The game launch timeout of the running session (App settings), read as each session starts.
        self._game_start_timeout_minutes = DEFAULT_GAME_START_TIMEOUT_MINUTES
        # Which build, for whoever reads the log file later.
        log_line(f"{APPLICATION_NAME} {__version__} started (player {self.identity.player_name}).")

        self.setWindowTitle(APPLICATION_NAME)
        self.resize(1180, 760)
        self.setMinimumSize(900, 600)
        self._build_widgets()
        self._build_shortcuts()
        self.session_reporter.line.connect(self._collect_line)
        self._reminder_dialog = None
        self._build_tray()
        self._show_player()

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(REFRESH_INTERVAL_MILLISECONDS)
        self.refresh_timer.timeout.connect(self.refresh)
        if auto_refresh:
            self.refresh_timer.start()
            QTimer.singleShot(0, self.refresh)

    # --- Layout --------------------------------------------------------------------------

    def _build_shortcuts(self):
        QShortcut(QKeySequence("F5"), self, activated=self.refresh)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.add_world)

    def _build_tray(self):
        """The tray icon, where the window waits while the game runs. None
        where Windows has no tray (then the window stays on screen)."""
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = theme.app_icon()
        self.tray = QSystemTrayIcon(blank_tray_icon() if icon.isNull() else icon, self)
        self.tray.setToolTip(APPLICATION_NAME)
        menu = QMenu(self)
        menu.addAction("Show launcher", self.show_from_tray)
        menu.addSeparator()
        menu.addAction("Quit", self.quit_from_tray)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_from_tray()

    def hide_to_tray(self, message=""):
        """Hide the window to the tray; without a tray, minimize it instead
        (it can't be hidden with nothing to bring it back from)."""
        if self.tray is None:
            self.showMinimized()
            return
        self.hide()
        if message:
            self.tray.showMessage(APPLICATION_NAME, message, QSystemTrayIcon.MessageIcon.Information, 5000)

    def show_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_from_tray(self):
        if self.phase == IDLE:
            self.close()
        elif self._confirm_quit_during_session():
            os._exit(0)  # see _confirm_quit_during_session

    def _build_widgets(self):
        # Top bar: name, Add world, player.
        top_bar = QFrame()
        top_bar.setObjectName("topBar")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(20, 10, 16, 10)
        accent_bar = QFrame()
        accent_bar.setFixedSize(4, 24)
        accent_bar.setStyleSheet(f"background: {theme.ACCENT}; border-radius: 2px;")
        wordmark = QLabel("OFFLINE GAME SERVER")
        wordmark.setObjectName("wordmark")
        top_layout.addWidget(accent_bar)
        top_layout.addSpacing(8)
        top_layout.addWidget(wordmark)
        top_layout.addStretch(1)
        self.session_chip = QLabel()
        self.session_chip.setStyleSheet(
            f"color: {theme.ACCENT_TEXT}; background: {theme.ACCENT}; border-radius: 11px; padding: 3px 12px;"
            "font-weight: 700;")
        self.session_chip.hide()
        top_layout.addWidget(self.session_chip)
        top_layout.addSpacing(8)
        self.settings_button = QPushButton("Settings")  # Qt adds the menu's arrow
        self.settings_button.setObjectName("chipButton")
        self.settings_button.setToolTip("App settings, and your groups: each group's settings, creating a new "
                                        "group, or joining one a friend shared with you.")
        self.settings_menu = QMenu(self)
        self.settings_menu.addAction("App settings...", self.open_app_settings)
        self.groups_menu = self.settings_menu.addMenu("Groups")
        self.groups_menu.setToolTipsVisible(True)
        self.groups_menu.aboutToShow.connect(self._fill_groups_menu)
        self._fill_groups_menu()
        self.settings_button.setMenu(self.settings_menu)
        top_layout.addWidget(self.settings_button)
        top_layout.addSpacing(8)
        add_button = QPushButton("+  Add world")
        add_button.setObjectName("accentOutlineButton")
        add_button.setToolTip("Join a shared world a friend set up, or set up a new one (Ctrl+N).")
        add_button.clicked.connect(self.add_world)
        top_layout.addWidget(add_button)
        top_layout.addSpacing(8)
        self.player_button = QPushButton()
        self.player_button.setObjectName("chipButton")
        self.player_button.setToolTip("Open App settings, where your default player name is (each group can have "
                                      "its own, in its settings)")
        self.player_button.clicked.connect(lambda: self.open_app_settings())  # clicked passes checked: dropped
        top_layout.addWidget(self.player_button)

        # Left: the world cards.
        side_panel = QFrame()
        side_panel.setObjectName("sidePanel")
        side_panel.setFixedWidth(360)
        side_layout = QVBoxLayout(side_panel)
        side_layout.setContentsMargins(0, 14, 0, 0)
        side_layout.setSpacing(0)
        library_title = QLabel("   SHARED WORLDS")
        library_title.setObjectName("sectionTitle")
        side_layout.addWidget(library_title)
        self.world_list = WorldCardList()
        self.world_list.currentRowChanged.connect(self._show_selected)
        self.world_list.activated.connect(lambda _row: self._run_main_action())
        side_layout.addWidget(self.world_list, 1)

        # Right: banner, details, actions.
        self.hero = HeroBanner()
        self.summary_label = QLabel()
        self.summary_label.setObjectName("summaryText")
        self.summary_label.setWordWrap(True)
        self.details_label = QLabel()
        self.details_label.setObjectName("mutedText")
        self.details_label.setWordWrap(True)
        self.details_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.details_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)

        self.action_row = QHBoxLayout()
        self.action_row.setContentsMargins(0, 0, 0, 0)
        self.action_row.setSpacing(12)
        self.action_row.addStretch(1)  # action buttons go in before it
        self.action_buttons = []

        # While the world is being taken or put back: what's happening, and a progress bar (no countdown,
        # so the timing behind it can change).
        self.progress_panel = QWidget()
        progress_layout = QVBoxLayout(self.progress_panel)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_layout.setSpacing(6)
        self.progress_label = QLabel()
        self.progress_label.setWordWrap(True)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # busy: no promise of how long
        self.progress_bar.setTextVisible(False)
        progress_layout.addWidget(self.progress_label)
        progress_layout.addWidget(self.progress_bar)
        self.progress_panel.hide()

        self.shortcut_button = QPushButton("Desktop shortcut")
        self.shortcut_button.setToolTip("A shortcut that opens the launcher straight to this world and plays it.")
        self.shortcut_button.clicked.connect(self.make_shortcut)
        self.open_folder_button = QPushButton("Open folder")
        self.open_folder_button.clicked.connect(self.open_world_folder)
        link_row = QHBoxLayout()
        link_row.setContentsMargins(0, 0, 0, 0)
        for button in (self.shortcut_button, self.open_folder_button):
            button.setObjectName("linkButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            link_row.addWidget(button)
        link_row.addStretch(1)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(28, 22, 28, 18)
        content_layout.setSpacing(12)
        content_layout.addWidget(self.hero)
        content_layout.addSpacing(8)
        content_layout.addLayout(self.action_row)
        content_layout.addWidget(self.progress_panel)
        content_layout.addSpacing(10)
        content_layout.addWidget(self.summary_label)
        content_layout.addWidget(self.details_label, 1)
        content_layout.addLayout(link_row)

        middle = QWidget()
        middle_layout = QHBoxLayout(middle)
        middle_layout.setContentsMargins(0, 0, 0, 0)
        middle_layout.setSpacing(0)
        middle_layout.addWidget(side_panel)
        middle_layout.addWidget(content, 1)

        # Bottom: latest activity, and the whole log when opened.
        footer = QFrame()
        footer.setObjectName("footerBar")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(16, 5, 12, 5)
        self.activity_toggle = QPushButton("Activity  ▴")
        self.activity_toggle.setObjectName("footerToggle")
        self.activity_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.activity_toggle.clicked.connect(self._toggle_activity_log)
        self.last_activity_label = QLabel()
        self.last_activity_label.setObjectName("mutedText")
        footer_layout.addWidget(self.activity_toggle)
        footer_layout.addSpacing(6)
        footer_layout.addWidget(self.last_activity_label, 1)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("activityLog")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        self.log_view.setFixedHeight(ACTIVITY_LOG_HEIGHT)
        self.log_view.hide()

        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        central_layout.addWidget(top_bar)
        central_layout.addWidget(middle, 1)
        central_layout.addWidget(footer)
        central_layout.addWidget(self.log_view)
        self.setCentralWidget(central)
        self._show_selected(-1)

    def _toggle_activity_log(self):
        showing = not self.log_view.isVisible()
        self.log_view.setVisible(showing)
        self.activity_toggle.setText("Activity  ▾" if showing else "Activity  ▴")

    def _show_player(self):
        self.player_button.setText(f"●  {self.identity.player_name}")
        if self.tray is not None:
            self.tray.setToolTip(APPLICATION_NAME if self.phase == IDLE else f"{APPLICATION_NAME}: {self.phase}")
        if self.phase != IDLE:
            self.session_chip.setText(f"Session: {self.phase}")
            self.session_chip.show()
        else:
            self.session_chip.hide()

    # --- Log -----------------------------------------------------------------------------

    def log(self, text, world=None):
        """A line for the activity log, also kept in the app log file (tagged
        with the world, and copied into this player's log for its group, if
        it's about one; see activity_log.py)."""
        log_line(text, world, self._identity_for(world) if world is not None else self.identity)
        self._show_line(text)

    def _identity_for(self, world):
        """The player as they are in the world's group: the group's own name for them, or their default name."""
        return identity_for_world(self.identity, world.folder, self.groups or [])

    def _show_line(self, text):
        """Show a line in the activity log without writing it to a log file
        (a session's lines are written as they're reported)."""
        stamp = time.strftime('%H:%M:%S')
        self.log_view.appendPlainText(f"{stamp}  {text}")
        self.last_activity_label.setText(f"{stamp}  {text}")

    def _collect_line(self, text):
        if self._collected_lines is not None:
            self._collected_lines.append(text)

    # --- Statuses ------------------------------------------------------------------------

    def refresh(self):
        if self._refreshing:
            return
        self._refreshing = True
        identity = self.identity
        reader = self.status_reader
        groups = list(self.groups) if self.groups is not None else None
        syncing = dict(self._syncing_worlds)

        def read_all():
            # All groups' worlds together, by world name, then group.
            found = [(folder, group.display_name) for group in groups or []
                     for folder in find_world_folders(group.path)]
            found.sort(key=lambda pair: (pair[0].name.lower(), pair[1].lower()))
            statuses = combine_duplicate_copies(
                [reader.read(folder, identity, time.monotonic()) for folder, _group in found])
            still_syncing = {folder for folder, (provider, paths) in syncing.items()
                             if not files_synced(provider, paths)}
            return statuses, {str(folder).lower(): group for folder, group in found}, still_syncing

        self.tasks.run(read_all, lambda result: self._statuses_read(*result), self._refresh_failed)

    def _refresh_failed(self, error):
        self._refreshing = False
        self.log(f"Couldn't refresh the worlds: {error}")

    def _is_session_world(self, status):
        return self.phase != IDLE and self.session_world_folder == str(status.folder).lower()

    def _is_still_syncing(self, status):
        """Put back and released by this player, but not uploaded yet (and nobody else has it now)."""
        return (not self._is_session_world(status) and status.state is WorldState.FREE
                and str(status.folder).lower() in self._syncing_worlds)

    def _pill_for(self, status):
        if self._is_session_world(status):
            return self.phase.capitalize(), theme.STATUS_YELLOW if self.phase == SYNCING else theme.ACCENT
        if self._is_still_syncing(status):
            return "Syncing", theme.STATUS_YELLOW
        text, colour = STATUS_PILLS[status.state]
        if status.state is WorldState.HELD_BY_OTHER and status.host_names:
            text = f"{text} {', '.join(status.host_names)}"
        return text, colour

    def _put_back_early_reason(self, status):
        """Why this player's session put the world back early (None if it didn't, or someone else has it now)."""
        folder = str(status.folder).lower()
        if folder not in self._put_back_early_reasons:
            return None
        if self._is_session_world(status) or status.state is WorldState.FREE:
            return self._put_back_early_reasons[folder]
        return None

    def _summary_for(self, status):
        """The world's one-line summary: during this player's own session, what the session is doing."""
        put_back_early_reason = self._put_back_early_reason(status)
        if put_back_early_reason is not None:
            return put_back_early_text(put_back_early_reason)
        if self._is_session_world(status) and self.phase in SESSION_PHASE_TEXT:
            return SESSION_PHASE_TEXT[self.phase][0]
        if self._is_still_syncing(status):
            return STILL_SYNCING_TEXT[0]
        return status.summary

    def _card_entry(self, status):
        pill_text, pill_colour = self._pill_for(status)
        return CardEntry(
            title=status.title,
            game_name=status.profile.display_name if status.profile else "Unknown game",
            summary=self._summary_for(status),
            pill_text=pill_text,
            pill_colour=pill_colour,
            icon=self.icons.icon(status.game_executable),
            seed=status.world.world_id if status.world else str(status.folder),
            background=self._game_picture(status, "background"),
            group_name=self._group_name(status),
        )

    def _group_name(self, status):
        """The name of the group whose shared folder holds the status's world ("" without groups)."""
        return self.group_names.get(str(status.folder).lower(), "")

    def _game_picture(self, status, kind):
        """One of Steam's cached pictures of the status's game ("background" or "logo"), or None."""
        artwork = status.game_artwork
        return self.pictures.picture(getattr(artwork, kind)) if artwork is not None else None

    def _statuses_read(self, statuses, group_names=None, still_syncing=None):
        self._refreshing = False
        if still_syncing is not None:  # worlds whose files have finished uploading stop showing Syncing
            self._syncing_worlds = {folder: watched for folder, watched in self._syncing_worlds.items()
                                    if folder in still_syncing}
        # Once someone has a world put back early, its card stops saying why.
        self._put_back_early_reasons = {
            str(status.folder).lower(): self._put_back_early_reasons[str(status.folder).lower()]
            for status in statuses if str(status.folder).lower() in self._put_back_early_reasons
            and (status.state is WorldState.FREE or self._is_session_world(status))}
        selected = self.selected_status()
        selected_folder = str(selected.folder).lower() if selected else None
        self.statuses = statuses
        self.group_names = dict(group_names or {})
        row_to_select = 0 if statuses else -1
        for row, status in enumerate(statuses):
            if str(status.folder).lower() == selected_folder:
                row_to_select = row
        self.world_list.blockSignals(True)
        self.world_list.set_entries([self._card_entry(status) for status in statuses])
        self.world_list.blockSignals(False)
        if self._pending_world_id is not None or self._pending_world_folder is not None:
            row_to_select = self._take_pending_world_row(row_to_select)
        self.world_list.blockSignals(True)
        self.world_list.setCurrentRow(row_to_select)
        self.world_list.blockSignals(False)
        self._show_selected(row_to_select)
        if self._auto_play_row is not None:
            row, self._auto_play_row = self._auto_play_row, None
            if row == self.world_list.currentRow():
                self._run_main_action()

    def _take_pending_world_row(self, default_row):
        """--world-id or --world: pick that world (and play it if it's free).
        By ID, the world is found wherever its folder is now."""
        world_id, folder = self._pending_world_id, self._pending_world_folder
        self._pending_world_id = self._pending_world_folder = None
        wanted = str(folder).lower().rstrip("\\/") if folder is not None else None
        for row, status in enumerate(self.statuses):
            if world_id is not None:
                found = status.world is not None and status.world.world_id == world_id
            else:
                found = str(status.folder).lower().rstrip("\\/") == wanted
            if found:
                if status.state in (WorldState.FREE, WorldState.OWN_SESSION_UNCLOSED):
                    self._auto_play_row = row
                return row
        if world_id is not None:
            QMessageBox.information(self, "Shared world", "The world this desktop shortcut opens isn't in any of "
                                    "your groups' shared folders. It may have been deleted, or be in a group this "
                                    "PC doesn't have.")
        else:
            QMessageBox.information(self, "Shared world", f"{folder} isn't in any of your groups' shared folders. "
                                    "Its desktop shortcut may be from before the world moved: make a new one.")
        return default_row

    def selected_status(self):
        row = self.world_list.currentRow()
        return self.statuses[row] if 0 <= row < len(self.statuses) else None

    def _show_selected(self, _row):
        status = self.selected_status()
        for button in self.action_buttons:
            self.action_row.removeWidget(button)
            button.hide()  # it stays drawn until Qt gets round to deleting it
            button.deleteLater()
        self.action_buttons = []
        has_world = status is not None and status.world is not None
        self.shortcut_button.setEnabled(has_world)
        self.open_folder_button.setEnabled(status is not None)
        if status is None:
            if self.statuses:
                self.hero.set_world("", "", "", None, None)
                self.summary_label.setText("Pick a world.")
                self.details_label.setText("")
            else:
                self.hero.set_world("No shared worlds yet", "Add one to get started", "", None, None)
                self.summary_label.setText("Add world sets up a new shared world in one of your groups. Worlds "
                                           "friends set up show here by themselves.")
                self.details_label.setText("Each group's shared worlds live in its own OneDrive folder that its "
                                           "friends sync; use Settings > Groups to create a new group or join one "
                                           "a friend shared. Whoever plays takes the world, and it's put back when "
                                           "they're done.")
            return
        # Keep the card's pill in step with the session phase.
        row = self.world_list.currentRow()
        if 0 <= row < self.world_list.count():
            self.world_list.card(row).set_entry(self._card_entry(status))
        game_name = status.profile.display_name if status.profile else str(status.folder)
        group_name = self._group_name(status)
        subtitle = f"{game_name}   ·   {group_name}" if group_name else game_name
        self.hero.set_world(status.title, subtitle, status.world.world_id if status.world else str(status.folder),
                            self.icons.icon(status.game_executable), self._pill_for(status),
                            background=self._game_picture(status, "background"),
                            logo=self._game_picture(status, "logo"))
        self.summary_label.setText(self._summary_for(status))
        details = status.details
        if self._is_session_world(status):
            details = SESSION_PHASE_TEXT.get(self.phase, ("", f"Your session is {self.phase}."))[1]
        elif self._is_still_syncing(status):
            details = STILL_SYNCING_TEXT[1]
        elif self._put_back_early_reason(status) is not None:
            details = PUT_BACK_EARLY_DETAILS
        self.details_label.setText(details)
        enabled = self.phase == IDLE and not self.tasks_busy_with_world()
        for index, action in enumerate(status.actions):
            primary = index == 0
            button = QPushButton(ACTION_LABELS[action].upper() if primary else ACTION_LABELS[action])
            button.setObjectName("primaryButton" if primary else "")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            if primary:
                button.setDefault(True)
                button.setMinimumHeight(56)
                button.setMinimumWidth(220)
            else:
                button.setMinimumHeight(40)
            button.setEnabled(enabled)
            button.clicked.connect(lambda _checked=False, chosen=action: self.run_action(chosen))
            self.action_row.insertWidget(len(self.action_buttons), button,
                                         alignment=Qt.AlignmentFlag.AlignVCenter)
            self.action_buttons.append(button)

    def tasks_busy_with_world(self):
        return self._world_task_running

    def _set_world_task_running(self, running):
        self._world_task_running = running
        self._show_selected(self.world_list.currentRow())

    # --- Actions -------------------------------------------------------------------------

    def _run_main_action(self):
        status = self.selected_status()
        if status is not None and status.actions and self.phase == IDLE and not self.tasks_busy_with_world():
            self.run_action(status.actions[0])

    def run_action(self, action):
        status = self.selected_status()
        if status is None or status.world is None:
            return
        handlers = {
            PLAY: lambda: self.start_session(status),
            RESUME: lambda: self.start_session(status, resume_own=True),
            TAKE_OVER: lambda: self.take_over(status),
            PUT_BACK: lambda: self.put_back(status),
            JOIN_HOST: lambda: self.join_host(status),
            SET_MAINTENANCE: lambda: self.set_maintenance(status),
            CLEAR_MAINTENANCE: lambda: self.clear_maintenance(status),
        }
        handlers[action]()

    def _new_session(self, status):
        """A session for the world, in its game's save folder on this PC. If
        that isn't known yet, the player is asked once for the game."""
        world, profile = status.world, status.profile
        save_folder = game_save_folder(profile) or ask_save_folder(self, profile)
        if save_folder is None:
            raise SessionError(f"The launcher needs to know where {profile.display_name} saves on this PC before "
                               f"it can copy \"{world.world_name}\" in.")
        try:
            self._game_start_timeout_minutes = game_start_timeout_minutes()
        except (OSError, ValueError):
            self._game_start_timeout_minutes = DEFAULT_GAME_START_TIMEOUT_MINUTES
        timings = SessionTimings(game_start_timeout_seconds=self._game_start_timeout_minutes * 60)
        return PlaySession(world, self._identity_for(world), get_provider(world.storage_provider), status.profile,
                           save_folder, report=self.session_reporter, session_timings=timings)

    def _set_phase(self, phase):
        self.phase = phase
        if phase == IDLE:
            self.session_world_folder = None
            self.progress_panel.hide()
        elif phase == PUTTING_BACK:
            # The step where silence is worst: the window comes back to show it.
            self._show_progress(f"Putting \"{self._session_world_name()}\" back and releasing it...")
            self.show_from_tray()
        elif phase == SYNCING:
            self._show_progress(f"Waiting for \"{self._session_world_name()}\" to finish uploading...")
        self._show_player()
        self._show_session_cards()
        self._show_selected(self.world_list.currentRow())

    def _session_world_name(self):
        status = next((status for status in self.statuses if self._is_session_world(status)), None)
        return status.world.world_name if status is not None and status.world is not None else "the world"

    def _show_progress(self, text):
        self.progress_label.setText(text)
        self.progress_panel.show()

    def _show_session_cards(self):
        """Keep every card's pill and summary in step with the session phase, not only the picked one."""
        for row, status in enumerate(self.statuses):
            if row < self.world_list.count():
                self.world_list.card(row).set_entry(self._card_entry(status))

    def start_session(self, status, resume_own=False, take_over=(), restore_snapshot_from=None):
        """Take the world and copy it in (off the window's thread), showing
        it in the window, then show the reminder and play. The window stays
        up until the game is running."""
        try:
            session = self._new_session(status)
        except SessionError as error:
            QMessageBox.warning(self, "Play", str(error))
            return
        self.session_world_folder = str(status.folder).lower()
        self._put_back_early_reasons.pop(self.session_world_folder, None)
        self._collected_lines = []
        self._set_phase(STARTING)
        self._show_progress(f"Taking \"{status.world.world_name}\" and copying it in...")
        self.log(f"Claiming \"{status.world.world_name}\"...", status.world)

        def start():
            return session.start(take_over=take_over, resume_own=resume_own,
                                 restore_snapshot_from=restore_snapshot_from)

        self.tasks.run(start, lambda result: self._session_started(status, session, result),
                       lambda error: self._session_failed(error, "Couldn't start the session", status.world))

    def _session_started(self, status, session, result):
        loaded_lines, self._collected_lines = self._collected_lines or [], None
        self.log(result.message, status.world)
        if not result.acquired:
            self._set_phase(IDLE)
            self.show_from_tray()
            self._show_start_refusal(status, result)
            self.refresh()
            return
        profile = status.profile
        self._show_progress(f"Starting {profile.display_name}... The window steps aside once it's running.")
        reminders = profile.play_reminders(status.world.game_world_name)
        # Its own window (no parent), so it stays up while the main window is in the tray.
        dialog = ReminderDialog(
            None, f"Starting {profile.display_name}: {status.world.world_name}", loaded_lines, reminders,
            "The launcher waits in the system tray while you play. It keeps the world yours, and puts it back "
            "when the game closes.")
        self._reminder_dialog = dialog
        dialog.show()
        signals = self.session_signals

        def keep_waiting_for_game():
            question = GameStartQuestion()
            signals.game_start_slow.emit(question)
            return question.wait()

        def play_and_finish():
            def on_tick(report):
                for line in describe_heartbeat_problems(report):
                    session.report(line)
            try:
                exited = session.play(on_tick=on_tick, on_game_started=signals.game_started.emit,
                                      keep_waiting_for_game=keep_waiting_for_game)
            except SessionError:
                # The game never started, so the world copied in is unchanged:
                # put it back so it isn't left held.
                if session.lock is not None:
                    signals.phase.emit(PUTTING_BACK)
                    session.report("The game didn't start, so the world is being put back.")
                    session.finish(on_uploading=lambda: signals.phase.emit(SYNCING))
                raise
            if not exited:
                # Put back and released while the game runs on (it loaded a different world): quietly, with
                # nothing to take focus from the game, and the session goes on until the game closes.
                signals.put_back_early.emit(session.released_during_play_reason)
                session.wait_for_game_to_close()
                return False, session.released_during_play
            signals.phase.emit(PUTTING_BACK)
            session.report("Putting the world back...")
            return True, session.finish(on_uploading=lambda: signals.phase.emit(SYNCING))

        self.tasks.run(play_and_finish, lambda outcome: self._session_finished(status, *outcome),
                       lambda error: self._session_failed(error, "The session stopped", status.world))

    def _game_started(self):
        """The game is running: the window gets out of the way until it closes."""
        self.progress_panel.hide()
        self._set_phase(PLAYING)
        self.hide_to_tray()

    def _put_back_early(self, reason):
        """The world was put back and released while the game runs on: only
        the cards change. No popup, tray message, flash or showing the
        window, since any of those would take focus from a full-screen game."""
        if self.session_world_folder is not None:
            self._put_back_early_reasons[self.session_world_folder] = reason
        self._set_phase(PUT_BACK_EARLY)

    def _ask_about_slow_game_start(self, question):
        """The game wasn't seen within the game launch timeout (Steam
        hangs, the launch failed): bring the window back and offer to put the
        world back, so it isn't left held with nothing running, or to keep
        waiting. If the game turns up while this is asked, it keeps waiting
        by itself. The answer goes to the session's thread (question)."""
        status = next((status for status in self.statuses if self._is_session_world(status)), None)
        game = status.profile.display_name if status is not None and status.profile else "The game"
        process_name = status.profile.process_name if status is not None and status.profile else None
        self.show_from_tray()
        self._show_progress(f"Waiting for {game} to start...")
        box = QMessageBox(self)
        box.setWindowTitle(APPLICATION_NAME)
        box.setIcon(QMessageBox.Icon.Question)
        minutes = self._game_start_timeout_minutes
        box.setText(f"{game} hasn't started after {minutes} minute{'s' if minutes != 1 else ''}.")
        box.setInformativeText("If Steam is stuck or the game failed to start, put the world back so it isn't "
                               "left held with nothing running. If it's still loading, keep waiting.")
        put_back_button = box.addButton("Put the world back", QMessageBox.ButtonRole.DestructiveRole)
        keep_waiting_button = box.addButton("Keep waiting", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(put_back_button)
        box.setEscapeButton(keep_waiting_button)

        def look_for_game():
            if process_name and find_game_processes(process_name):
                keep_waiting_button.click()  # it started after all

        watch = QTimer(box)
        watch.setInterval(GAME_START_POLL_MILLISECONDS)
        watch.timeout.connect(look_for_game)
        watch.start()
        box.exec()
        watch.stop()
        keep_waiting = box.clickedButton() is not put_back_button
        self.log(f"Still waiting for {game} to start." if keep_waiting
                 else f"{game} didn't start, so the world is put back.", status.world if status is not None else None)
        question.answer(keep_waiting)

    def _show_start_refusal(self, status, result):
        box = QMessageBox(self)
        box.setWindowTitle(status.world.world_name)
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(result.message)
        details = [f"Conflicted copy: {path.name}" for path in result.conflicted_copies]
        details += [f"Unreadable: {problem}" for problem in result.unreadable_files]
        if details:
            box.setDetailedText("\n".join(details))
        join_button = None
        if result.outcome in (LockOutcome.HELD_BY_OTHER, LockOutcome.CONTESTED) and result.blocking_claims:
            join_button = box.addButton("Join host", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if join_button is not None and box.clickedButton() is join_button:
            hosts = tuple(claim.player_name for claim in result.blocking_claims)
            self._join(status, hosts)

    def _session_finished(self, status, exited, result):
        if result is not None and result.changed and result.manifest is not None and not result.upload_confirmed:
            # Not uploaded yet: the card goes on showing Syncing (no popup) until the sync service says it's
            # done. Noted before the phase ends, so the card never shows Ready in between.
            world = status.world
            self._syncing_worlds[str(status.folder).lower()] = (
                get_provider(world.storage_provider), [world.save_folder / item.name for item in result.manifest.files])
        self._set_phase(IDLE)
        self.show_from_tray()
        if result is None:
            self.refresh()
            return
        if result.backup_folder:
            self.log(f"The previous version is kept in {result.backup_folder}", status.world)
        self.log(result.message, status.world)
        # A put-back that worked needs no popup: the card going back to Ready shows it (or, put back early,
        # says why). Failures come through _session_failed, which still shows one.
        self.refresh()

    def _session_failed(self, error, heading, world=None):
        self._collected_lines = None
        self._set_phase(IDLE)
        self.show_from_tray()
        if isinstance(error, (SessionError, SaveError, OSError, ValueError)):
            self.log(f"{heading}: {error}", world)
            QMessageBox.warning(self, heading, str(error))
        else:
            self.log(f"{heading}: unexpected error: {error!r}", world)
            QMessageBox.critical(self, heading, f"Unexpected error: {error!r}")
        self.refresh()

    def take_over(self, status):
        names = ", ".join(claim.player_name for claim in status.stopped_claims)
        snapshots = [read_snapshot(status.world, status.profile, claim.player_id) for claim in status.stopped_claims]
        snapshots = [item for item in snapshots if item is not None]
        box = QMessageBox(self)
        box.setWindowTitle("Take over")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"{names}'s session seems to have stopped. Take over the world from them?")
        box.setInformativeText("Only do this if they really aren't playing: ask them first if you can. They're "
                               "told you took over when they come back.")
        restore_button = None
        if snapshots:
            restore_button = box.addButton(f"Take over, continue from {snapshots[0].player_name}'s snapshot",
                                           QMessageBox.ButtonRole.AcceptRole)
            box.setDetailedText(f"{snapshots[0].player_name} left a snapshot from "
                                f"{snapshots[0].taken_at_local_clock}. It holds progress from their session that "
                                "was never put back. Without it, you start from the last save put back.")
        plain_button = box.addButton("Take over, from the last save" if snapshots else "Take over",
                                     QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is restore_button and restore_button is not None:
            self.start_session(status, take_over=status.stopped_claims, restore_snapshot_from=snapshots[0])
        elif clicked is plain_button:
            self.start_session(status, take_over=status.stopped_claims)

    def put_back(self, status):
        try:
            session = self._new_session(status)
            problem = session.upload_problem()
        except (SessionError, OSError, ValueError) as error:
            QMessageBox.warning(self, "Put back", str(error))
            return
        if problem:
            QMessageBox.warning(self, "Put back", problem)
            return
        if find_game_processes(status.profile.process_name):
            QMessageBox.warning(self, "Put back", f"Close {status.profile.display_name} first.")
            return
        self.session_world_folder = str(status.folder).lower()
        self._set_phase(PUTTING_BACK)
        self.log(f"Putting \"{status.world.world_name}\" back from your unclosed session...", status.world)

        def upload():
            result = session.start(resume_own=True)
            if not result.acquired:
                return result, None
            return result, session.finish(on_uploading=lambda: self.session_signals.phase.emit(SYNCING))

        def done(outcome):
            lock_result, put_back_result = outcome
            if put_back_result is None:
                self._set_phase(IDLE)
                self.log(lock_result.message, status.world)
                QMessageBox.warning(self, "Put back", lock_result.message)
                self.refresh()
                return
            self._session_finished(status, True, put_back_result)

        self.tasks.run(upload, done,
                       lambda error: self._session_failed(error, "Couldn't put the world back", status.world))

    def join_host(self, status):
        self._join(status, status.host_names)

    def _join(self, status, host_names):
        """Start the game without taking the world, to join the host's session."""
        profile = status.profile
        host = ", ".join(host_names) or "the host"
        running = bool(find_game_processes(profile.process_name))
        if not running:
            if launch_game(profile):
                self.log(f"Starting {profile.display_name} to join {host}...", status.world)
            else:
                self.log(f"Start {profile.display_name} now to join {host}.", status.world)
        reminders = profile.join_reminders(status.world.game_world_name, host)
        dialog = ReminderDialog(
            self, f"Join {host}: {status.world.world_name}", [], reminders,
            f"You don't take the world when you join, so the launcher doesn't need to stay open. {host} "
            "needs to have started the world as a server.")
        dialog.show()

    def set_maintenance(self, status):
        note, accepted = QInputDialog.getText(
            self, "Maintenance", "Put the world in maintenance, so nobody starts playing it.\n"
            "What's going on (shown to the other players)?")
        if not accepted or not note.strip():
            return
        world, identity = status.world, self._identity_for(status.world)
        self._set_world_task_running(True)
        self.log("Setting maintenance...", world)

        def work():
            return set_maintenance(world, identity, get_provider(world.storage_provider), note)

        def done(result):
            self._set_world_task_running(False)
            self.log(result.message, world)
            for claim in result.active_sessions:
                self.log(f"Note: {claim.player_name} is playing right now.", world)
            if result.blocked:  # someone has the world: maintenance can't be set over them
                QMessageBox.warning(self, "Maintenance", result.message)
            self.refresh()

        self.tasks.run(work, done, lambda error: self._world_task_failed(error, "Maintenance", world))

    def clear_maintenance(self, status):
        world, identity = status.world, self._identity_for(status.world)
        self._set_world_task_running(True)
        self.log("Clearing maintenance...", world)

        def done(result):
            self._set_world_task_running(False)
            self.log(result.message, world)
            self.refresh()

        self.tasks.run(lambda: clear_maintenance(world, identity, get_provider(world.storage_provider)), done,
                       lambda error: self._world_task_failed(error, "Maintenance", world))

    def _world_task_failed(self, error, heading, world=None):
        self._set_world_task_running(False)
        self.log(f"{heading}: {error}", world)
        QMessageBox.warning(self, heading, str(error))
        self.refresh()

    def make_shortcut(self):
        status = self.selected_status()
        if status is None or status.world is None:
            return
        world = status.world
        icon_file = status.game_executable  # the shortcut shows the game's own icon, if it was found

        def done(path):
            self.log(f"Made a desktop shortcut: {path}")
            QMessageBox.information(self, "Desktop shortcut", f"Made {Path(path).name} on your desktop. It opens "
                                    f"the launcher straight to \"{world.world_name}\" and plays it.")

        def failed(error):
            message = str(error) if isinstance(error, ShortcutError) else repr(error)
            self.log(message)
            QMessageBox.warning(self, "Desktop shortcut", message)

        self.tasks.run(lambda: create_desktop_shortcut(world, icon_file=icon_file), done, failed)

    def open_world_folder(self):
        status = self.selected_status()
        if status is None:
            return
        try:
            os.startfile(status.folder)
        except OSError as error:
            QMessageBox.warning(self, "Open folder", str(error))

    def add_world(self):
        if self.groups is not None and not self.groups:
            QMessageBox.information(self, "Add world", "A shared world lives in a group's shared folder. Create a "
                                    "group first, or join one a friend shared with you (Settings > Groups).")
            return
        wizard = AddWorldWizard(self, groups=self.groups)
        if wizard.exec() != QDialog.DialogCode.Accepted:
            return
        request = wizard.request()
        identity = identity_for_world(self.identity, request.folder, self.groups or [])  # importing claims it
        self._set_world_task_running(True)

        def done(world):
            self._set_world_task_running(False)
            self._pending_world_id = self._pending_world_folder = None
            self.refresh()

        def failed(error):
            self._set_world_task_running(False)
            self.log(f"Adding the world failed: {error}")
            extra = ""
            if (request.folder / "world.json").exists():
                extra = ("\n\nThe shared world was created, but nothing was imported. It's in the list; you can "
                         "play it, or remove its folder and add it again once that's fixed.")
            QMessageBox.warning(self, "Add world", f"{error}{extra}")
            self.refresh()

        self.tasks.run(lambda: carry_out_add_world(request, identity, self.reporter), done, failed)

    # --- Settings ------------------------------------------------------------------------

    def open_app_settings(self):
        """Settings > App settings: the default player name, silent update,
        the game launch timeout, the install and settings folders, the log
        file, the version, and Uninstall (only for the installed app:
        start_uninstall)."""
        try:
            silent, minutes = silent_update(), game_start_timeout_minutes()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "App settings", f"Couldn't read the settings: {error}")
            return
        current = AppSettings(self.identity.player_name, silent, minutes, __version__, installation.install_folder(),
                              app_home_folder(), app_log_path(), uninstall_available=installation.is_installed_copy())
        dialog = AppSettingsDialog(self, current, open_path=self._open_folder)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.apply_app_settings(current, dialog.chosen())
        elif dialog.uninstall_requested:
            self.start_uninstall()

    def start_uninstall(self):
        """App settings > Uninstall: open the uninstaller (installation.
        uninstaller_executable, refreshed first) and close WorldTorch, since
        it can't be removed while it runs. The uninstaller waits for it to
        close, then does its own checks. Not while a session or world task
        runs. Returns True if the uninstaller was started."""
        if self.phase != IDLE or self.tasks_busy_with_world():
            QMessageBox.information(self, "Uninstall", "Uninstall once the launcher is done with what it's doing (a "
                                    "session, or setting up a world).")
            return False
        uninstaller = installation.uninstaller_executable()
        if not installation.refresh_uninstaller():
            QMessageBox.warning(self, "Uninstall", f"Couldn't set up the uninstaller at {uninstaller}.")
            return False
        try:
            installation.launch(uninstaller, ["--from-app"])
        except OSError as error:
            QMessageBox.warning(self, "Uninstall", f"Couldn't open the uninstaller: {error}")
            return False
        self.log("Closing WorldTorch to uninstall it.")
        self._shut_down()
        QApplication.quit()
        return True

    def apply_app_settings(self, current, chosen):
        """Save what changed between the App settings as they were (current)
        and as the player left them (chosen)."""
        try:
            if chosen.silent_update != current.silent_update:
                set_silent_update(chosen.silent_update)
                self.log("Updates now install without asking." if chosen.silent_update
                         else "You're now asked before each update is downloaded.")
            if chosen.game_start_timeout_minutes != current.game_start_timeout_minutes:
                set_game_start_timeout_minutes(chosen.game_start_timeout_minutes)
                self.log(f"The game launch timeout is now {chosen.game_start_timeout_minutes} minutes (from the "
                         "next session).")
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "App settings", f"Couldn't save the settings: {error}")
            return
        if chosen.default_player_name != current.default_player_name:
            self.rename_player(chosen.default_player_name)

    def _fill_groups_menu(self):
        """Settings > Groups: each group (opening its settings window), then a
        divider, then Create new group and Join a group."""
        menu = self.groups_menu
        menu.clear()
        for group in self.groups or []:
            missing = "" if group.path.is_dir() else "  (folder not found)"
            action = menu.addAction(f"{group.display_name}{missing}",
                                    lambda folder=group.path: self.open_group_settings(self._group_at(folder)))
            action.setToolTip(str(group.path))
        if self.groups:
            menu.addSeparator()
        menu.addAction("Create new group...", self.new_group)
        menu.addAction("Join a group...", self.add_shared_group)

    def _group_at(self, folder):
        """The player's group whose shared folder is folder, as it is now (None if there's none)."""
        return next((group for group in self.groups or [] if same_folder(group.path, folder)), None)

    def open_group_settings(self, group):
        """A group's settings window: its name (for everyone), nickname,
        the player's name in it, and its folder (change it, open it), or
        forget it on this PC."""
        if group is None:
            return
        dialog = GroupSettingsDialog(self, group, read_group_name(group.path) or group.name, self.identity.player_name,
                                     change_folder=self.change_group_folder, forget=self.forget_group,
                                     open_path=self._open_folder)
        if dialog.exec() == QDialog.DialogCode.Accepted and not dialog.forgotten:
            self.apply_group_settings(dialog.group, dialog.group_name, *dialog.chosen())

    def apply_group_settings(self, group, current_name, name, nickname, player_name):
        """Save what changed in a group's settings: its nickname and the
        player's name in it (on this PC), then its name, if it's not
        current_name any more (for everyone: rename_group). Returns True if
        anything changed."""
        changed = False
        if nickname != group.nickname:
            try:
                self.groups = set_group_nickname(group.path, nickname)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "Group settings", f"Couldn't change the nickname: {error}")
                return changed
            self.log(f"The group \"{group.name}\" is called \"{nickname}\" on this PC." if nickname
                     else f"The group \"{group.name}\" is called by its name again on this PC.")
            group, changed = self._group_at(group.path), True
        if player_name != group.player_name:
            if self.phase != IDLE:
                QMessageBox.information(self, "Group settings", "Change your name in a group after this session.")
            else:
                try:
                    self.groups = set_group_player_name(group.path, player_name)
                except (OSError, ValueError) as error:
                    QMessageBox.warning(self, "Group settings", f"Couldn't change your name in the group: {error}")
                    return changed
                shown = player_name or f"{self.identity.player_name} (your default name)"
                self.log(f"Your name in the group \"{group.display_name}\" is now {shown}. Others see it from your "
                         "next claim in its worlds.")
                group, changed = self._group_at(group.path), True
        if name != current_name:
            changed = self.rename_group(group, name) or changed
        if changed:
            self.refresh()
        return changed

    def change_group_folder(self, group):
        """Point a group at where its shared folder is now (the player picks
        it, as when it's missing at startup: app.pick_moved_group_folder).
        Returns the group at its new folder, or None if nothing changed. Not
        while a session or world task runs."""
        if self.phase != IDLE or self.tasks_busy_with_world():
            QMessageBox.information(self, "Group folder", "Change a group's folder once the launcher is done with "
                                    "what it's doing (a session, or setting up a world).")
            return None
        from .app import pick_moved_group_folder  # imported here: app imports this module
        others = [other for other in self.groups or [] if not same_folder(other.path, group.path)]
        found = pick_moved_group_folder(group, others, parent=self)
        if found is None or same_folder(found.path, group.path):
            return None
        try:
            self.groups = move_group_folder(group.path, found.path)
            if found.name != group.name:
                self.groups = rename_group(found.path, found.name)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Group folder", f"Couldn't change the group's folder: {error}")
            return None
        self.log(f"The group \"{found.display_name}\" now uses the shared folder {found.path}.")
        self.refresh()
        return self._group_at(found.path)

    def _open_folder(self, folder):
        try:
            os.startfile(folder)
        except OSError as error:
            QMessageBox.warning(self, "Open folder", f"Couldn't open {folder}: {error}")

    def new_group(self):
        """Create a new group: its name and where its shared folder goes."""
        self._keep_group(ask_new_group(self, self.groups or []), "Created the group")

    def add_shared_group(self):
        """Join a group a friend shared: pick its folder."""
        self._keep_group(ask_shared_group(self, self.groups or []), "Joined the group")

    def _keep_group(self, group, verb):
        if group is None:
            return
        try:
            self.groups = add_group(group.name, group.path, group.nickname)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Groups", f"Couldn't save the group: {error}")
            return
        self.log(f"{verb} \"{group.display_name}\" ({group.path}). Its worlds show here once its folder has synced.")
        self.refresh()

    def rename_group(self, group, new_name=None):
        """Rename a group for everyone (asks for the name unless new_name is
        given): the name goes into its shared folder's marker file, and the
        folder is renamed to WorldTorch (<new name>) to match
        (rename_shared_root), once the player confirms, with a warning that
        every other member has to reconnect theirs if the folder is renamed
        (ask_about_renaming_group_folder). If the folder already carries the
        name, only this PC's record of it changes. To call a group something
        else on this PC only, it gets a nickname (apply_group_settings). Not
        while a session or world task runs. Returns True if anything was
        renamed."""
        if self.phase != IDLE or self.tasks_busy_with_world():
            QMessageBox.information(self, "Rename group", "Rename a group once the launcher is done with what it's "
                                    "doing (a session, or setting up a world).")
            return False
        if new_name is None:
            new_name, accepted = QInputDialog.getText(self, "Rename group", "The group's name, for everyone:",
                                                      text=read_group_name(group.path) or group.name)
            if not accepted:
                return False
        new_name = new_name.strip()
        if not new_name:
            return False
        if not group.nickname and any(other.display_name.casefold() == new_name.casefold()
                                      and not same_folder(other.path, group.path) for other in self.groups or []):
            QMessageBox.warning(self, "Groups", f"Couldn't rename the group: you already have a group called "
                                f"\"{new_name}\". Give one of them a nickname first.")
            return False
        try:
            new_folder_name = group_folder_name(new_name)
        except ValueError:
            QMessageBox.warning(self, "Rename group", f"\"{new_name}\" can't be a folder's name, so the group can't "
                                "be renamed to it. To call it that on this PC, give it a nickname instead.")
            return False
        if not group.path.is_dir():
            QMessageBox.warning(self, "Rename group", f"The group's shared folder isn't at {group.path}, so it can't "
                                "be renamed for everyone. Change its folder first.")
            return False
        renames_shared_folder = group.path.name != new_folder_name or read_group_name(group.path) != new_name
        if not renames_shared_folder and new_name == group.name:
            return False
        folder = group.path
        if renames_shared_folder:
            if ask_about_renaming_group_folder(self, group, new_name, new_folder_name) != RENAME_FOR_EVERYONE:
                return False
            try:
                folder = rename_shared_root(group.path, new_name)
                self.groups = move_group_folder(group.path, folder)
            except (GroupFolderRenameError, OSError, ValueError) as error:
                QMessageBox.warning(self, "Rename group", str(error))
                return False
        try:
            self.groups = rename_group(folder, new_name)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Groups", f"Couldn't rename the group: {error}")
            return False
        if str(folder) != str(group.path):
            self.log(f"Renamed the group \"{group.name}\" to \"{new_name}\" for everyone, and its shared folder to "
                     f"{folder}. Every other member needs to reconnect theirs: when their app says the folder is "
                     "missing, they pick Find it... and choose the renamed folder.")
        elif renames_shared_folder:
            self.log(f"Renamed the group \"{group.name}\" to \"{new_name}\" for everyone. Its shared folder was "
                     "already named to match.")
        else:
            self.log(f"The group \"{group.name}\" is now \"{new_name}\" on this PC too, as its shared folder already "
                     "says.")
        self.refresh()
        return True

    def forget_group(self, group, confirm=True):
        """Forget a group on this PC, once the player confirms: it leaves the
        list and its worlds stop showing. Its shared folder and its worlds
        aren't touched, so adding the group again brings it all back. Not while a session or world task runs."""
        if self.phase != IDLE or self.tasks_busy_with_world():
            QMessageBox.information(self, "Forget group", "Forget a group once the launcher is done with what it's "
                                    "doing (a session, or setting up a world).")
            return False
        if confirm:
            answer = QMessageBox.question(
                self, "Forget group",
                f"Forget the group \"{group.display_name}\" on this PC? Its worlds stop showing here.\n\nIts shared "
                f"folder ({group.path}) and its worlds aren't touched, and the other players keep the group. You can "
                "join it again later with Settings > Groups > Join a group.")
            if answer != QMessageBox.StandardButton.Yes:
                return False
        try:
            self.groups = remove_group(group.path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Groups", f"Couldn't forget the group: {error}")
            return False
        self.log(f"Forgot the group \"{group.display_name}\" on this PC. Its shared folder wasn't touched.")
        self.refresh()
        return True

    def rename_player(self, name):
        """Change the player's default name (from App settings): their name
        in every group without one of its own."""
        if not name.strip() or name.strip() == self.identity.player_name:
            return
        if self.phase != IDLE:
            QMessageBox.information(self, "Player name", "Change your name after this session.")
            return
        try:
            self.identity = rename_player(name)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Player name", str(error))
            return
        self.log(f"Your default player name is now {self.identity.player_name}. Others see it from your next claim "
                 "(in groups where you haven't set a name of your own).")
        self._show_player()

    # --- Closing -----------------------------------------------------------------------------

    def closeEvent(self, event):
        if self.phase == IDLE:
            # No game running: exit fully (the app doesn't quit by itself
            # when its last window closes, since it can wait in the tray).
            self._shut_down()
            event.accept()
            QApplication.quit()
            return
        # A session is running: closing the window never stops it, so a lock
        # is never stranded. The app carries on (from the tray, or minimized
        # without one) until the world is put back and released.
        event.ignore()
        self.hide_to_tray("Still running in the tray. Closing the window doesn't stop the session: the world is "
                          "still put back and released.")

    def _shut_down(self):
        self._closing = True  # stops the update check's watching, so waiting for tasks doesn't hang
        self.refresh_timer.stop()
        self.tasks.wait_for_all()
        if self.tray is not None:
            self.tray.hide()

    def _confirm_quit_during_session(self):
        """Ask whether to quit while a session runs. True means quit now: the
        session thread is waiting on the game, so the caller ends the process
        like a crash. The claim stays active, and Resume or Put back recovers it.
        Once the world was put back early, there's nothing left to lose: True."""
        if self.phase == PUT_BACK_EARLY:
            return True
        if self.phase != PLAYING:
            QMessageBox.warning(self, APPLICATION_NAME, f"The launcher is {self.phase} the world. Wait until "
                                "it's done, so the world isn't left half copied.")
            return False
        box = QMessageBox(self)
        box.setWindowTitle(APPLICATION_NAME)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("You're playing the shared world. Close the game first: the launcher puts the world back "
                    "when the game closes.")
        box.setInformativeText("If you close the launcher anyway, the world stays yours and other players can't "
                               "play it until you open the launcher again and use Resume or Put back. After "
                               f"about {round(STALE_AFTER_SECONDS / 60)} minutes they can take it over.")
        close_anyway = box.addButton("Close anyway", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Keep playing", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is close_anyway

    # --- Updates -------------------------------------------------------------------------

    def check_for_updates(self):
        """Ask GitHub for a newer build off the window's thread. Hold it back
        while a friend in any group plays on an older version (watching their
        claims for up to the stale time). Otherwise, if silent_update is true
        (the default) or the player says yes (_update_wanted), get a verified
        copy (from any group's folder if a friend already fetched it), copy it
        into every group's folder, then install it and restart if no session
        is running. If the player says no, nothing is downloaded or copied."""
        if not updater.is_configured():
            self.log("Update check skipped: no GitHub repository is set for updates yet.")
            return
        shared_roots = [group.path for group in self.groups or [] if group.path.is_dir()]
        player_id = self.identity.player_id

        def work():
            release = updater.fetch_latest_release()
            if not updater.is_newer(release.version, __version__):
                return release, False, []
            held_back_by = updater.find_older_version_sessions(shared_roots, release.version, player_id,
                                                               should_stop=lambda: self._closing)
            return release, True, held_back_by

        self.tasks.run(work, self._update_checked, lambda error: self.log(f"Update check: {error}"))

    def _update_checked(self, outcome):
        release, newer, held_back_by = outcome
        if not newer:
            self.log(f"Up to date (version {__version__}).")
            return
        if held_back_by:
            group_names = {str(group.path).lower(): group.display_name for group in self.groups or []}
            playing = "; ".join(
                f"{item.player_name} in \"{item.world_name}\" ({group_names.get(str(item.group_root).lower(), '')}, "
                f"version {item.app_version or 'older'})" for item in held_back_by)
            self.log(f"Version {release.version} is available, but held back: a friend is playing on an older "
                     f"version ({playing}). It's tried again the next time you open the launcher.")
            return
        if self._update_wanted(release):
            self._download_update(release)

    def _update_wanted(self, release):
        """Whether to get the release: always when silent_update is true;
        otherwise only if the player says yes (ask_to_update). They aren't
        asked while a world is busy, or when running from source (nothing
        would be installed); the update then waits for the next start."""
        try:
            silent = silent_update()
        except (OSError, ValueError) as error:
            self.log(f"Couldn't read the silent_update setting ({error}), so you're asked.")
            silent = False
        if silent:
            return True
        if not installation.is_installed_copy():
            self.log(f"Version {release.version} is available (running from source, so it isn't asked about or "
                     "downloaded).")
            return False
        if self.phase != IDLE or self.tasks_busy_with_world():
            self.log(f"Version {release.version} is available. You're asked about it the next time you open the "
                     "launcher.")
            return False
        if not self.ask_to_update(release):
            self.log(f"Staying on version {__version__} for now; version {release.version} wasn't downloaded. "
                     "You're asked again the next time you open the launcher.")
            return False
        return True

    def _download_update(self, release):
        """Get a verified copy of the release's build and copy it into every
        group's folder (off the window's thread), then install it (_update_ready)."""
        shared_roots = [group.path for group in self.groups or [] if group.path.is_dir()]
        group_names = {str(group.path).lower(): group.display_name for group in self.groups or []}
        player_name = self.identity.player_name

        def work():
            build, not_copied = updater.prepare_update_for_groups(release, player_name, shared_roots)
            for root in not_copied:
                self.reporter(f"Couldn't copy version {release.version} into the group "
                              f"\"{group_names.get(str(root).lower(), root.name)}\"; its players download it "
                              "themselves.")
            return release, build

        self.tasks.run(work, self._update_ready, lambda error: self.log(f"Update check: {error}"))

    def ask_to_update(self, release):
        """Asked before downloading an update when silent_update is false.
        True if the player wants to update now."""
        box = QMessageBox(self)
        box.setWindowTitle("Update")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Version {release.version} is available. Update now?")
        box.setInformativeText(f"You have version {__version__}. If you say no, you stay on it, and you're asked "
                               "again the next time you open the launcher.")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.Yes)
        box.setEscapeButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def _update_ready(self, outcome):
        release, build = outcome
        if not installation.is_installed_copy():
            self.log(f"Version {release.version} is available (running from source, so it isn't installed).")
            return
        if self.phase != IDLE or self.tasks_busy_with_world():
            self.log(f"Version {release.version} is ready. It's tried again the next time you open the launcher.")
            return
        try:
            installed = updater.install_update(build, release)
        except (OSError, updater.UpdateError) as error:
            self.log(f"Couldn't install version {release.version}: {error}")
            return
        self.log(f"Updated to version {release.version}. Restarting...")
        if self.tray is not None:
            self.tray.showMessage(APPLICATION_NAME, f"Updated to version {release.version}. Restarting...",
                                  QSystemTrayIcon.MessageIcon.Information, 3000)
        self._shut_down()
        installation.launch(installed, QApplication.arguments()[1:])
        QApplication.quit()
