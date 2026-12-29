"""The launcher's look: a deep teal theme, a little darker than the app
icon's teal (true teal #0E7C86 fading to deep teal #0B5F68), with orange
accents, a dark wood brown on card borders, and green only on status
indicators (ready, online).

Colours are named here once and used by the stylesheet and by the widgets
that paint themselves (cards and banners). apply_theme sets the Fusion
style, a matching palette (for dialogs and anything the stylesheet doesn't
reach), the stylesheet and the app's icon (assets/WorldTorch.ico, for every
window's title bar and taskbar button) on the whole application.
"""

import sys
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPalette

APP_ICON_FILE_NAME = "WorldTorch.ico"
CHECKMARK_FILE_NAME = "checkmark.svg"  # the tick in a checked checkbox

BACKGROUND = "#07393f"       # the window
SURFACE = "#0a454c"          # panels
SURFACE_RAISED = "#0d525a"   # cards, inputs: just darker than the icon's deep teal
SURFACE_HOVER = "#11606a"
BORDER = "#1a727c"
TEXT = "#e8f6f6"
TEXT_MUTED = "#8fbcbf"
TEXT_FAINT = "#5e8f93"
ACCENT = "#ff8a1f"           # orange: the main action, selection, focus
ACCENT_HOVER = "#ffa24d"
ACCENT_PRESSED = "#e07000"
ACCENT_TEXT = "#1a0d00"      # text on orange
# Dark wood, darker than the orange: used sparingly, only on card borders.
WOOD = "#4e3220"
WOOD_HOVER = "#6b4429"

# Status colours (pills and dots). Green is kept for "ready" and "online"
# indicators only, never for decoration.
STATUS_GREEN = "#3ddc84"
STATUS_AMBER = "#ffc247"
STATUS_YELLOW = "#ffe45c"  # still uploading after a put-back
STATUS_RED = "#ff5c5c"
STATUS_BLUE = "#5aa9ff"
STATUS_PURPLE = "#b48cff"
STATUS_GRAY = "#7c8aa5"

# Headings use Bahnschrift (comes with Windows 10 and 11) when it's there.
HEADING_FAMILIES = ("Bahnschrift", "Segoe UI")
BODY_FAMILY = "Segoe UI"


def heading_family():
    available = set(QFontDatabase.families())
    return next((family for family in HEADING_FAMILIES if family in available), BODY_FAMILY)


def heading_font(point_size, weight=QFont.Weight.Bold):
    font = QFont(heading_family())
    font.setPointSizeF(point_size)
    font.setWeight(weight)
    return font


def _stylesheet():
    return f"""
QWidget {{
    color: {TEXT};
    font-family: "{BODY_FAMILY}";
    font-size: 10pt;
}}
QMainWindow, QDialog, QWizard, QMessageBox {{
    background: {BACKGROUND};
}}
QWizard QWidget, QMessageBox QWidget {{
    background: transparent;
}}
QLabel {{
    background: transparent;
}}
QLabel#mutedText {{
    color: {TEXT_MUTED};
}}
QLabel#wordmark {{
    font-family: "{heading_family()}";
    font-size: 15pt;
    font-weight: 700;
    letter-spacing: 2px;
}}
QLabel#sectionTitle {{
    color: {TEXT_MUTED};
    font-family: "{heading_family()}";
    font-size: 9pt;
    font-weight: 700;
    letter-spacing: 1px;
}}
QLabel#dialogTitle {{
    font-family: "{heading_family()}";
    font-size: 16pt;
    font-weight: 700;
}}
QLabel#summaryText {{
    font-size: 12pt;
    font-weight: 600;
}}
QFrame#topBar, QFrame#footerBar {{
    background: {SURFACE};
    border: none;
}}
QFrame#topBar {{
    border-bottom: 1px solid {BORDER};
}}
QFrame#footerBar {{
    border-top: 1px solid {BORDER};
}}
QFrame#sidePanel {{
    background: {SURFACE};
    border-right: 1px solid {BORDER};
}}
QScrollArea, QScrollArea > QWidget > QWidget {{
    background: transparent;
    border: none;
}}

QPushButton {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 7px 16px;
    font-weight: 600;
}}
QPushButton:hover {{
    background: {SURFACE_HOVER};
    border-color: {ACCENT};
}}
QPushButton:pressed {{
    background: {SURFACE};
}}
QPushButton:disabled {{
    color: {TEXT_FAINT};
    background: {SURFACE};
    border-color: {SURFACE_RAISED};
}}
QPushButton:focus {{
    outline: none;
}}
QPushButton#primaryButton {{
    background: {ACCENT};
    color: {ACCENT_TEXT};
    border: none;
    border-radius: 8px;
    padding: 12px 44px;
    font-family: "{heading_family()}";
    font-size: 16pt;
    font-weight: 700;
    letter-spacing: 2px;
}}
QPushButton#primaryButton:hover {{
    background: {ACCENT_HOVER};
}}
QPushButton#primaryButton:pressed {{
    background: {ACCENT_PRESSED};
}}
QPushButton#primaryButton:disabled {{
    background: #5a4a3a;
    color: #2a2015;
}}
QPushButton#accentOutlineButton {{
    background: transparent;
    color: {ACCENT};
    border: 1px solid {ACCENT};
}}
QPushButton#accentOutlineButton:hover {{
    background: rgba(255, 138, 31, 0.12);
}}
QPushButton#linkButton, QPushButton#chipButton {{
    background: transparent;
    border: none;
    color: {TEXT_MUTED};
    padding: 4px 8px;
    font-weight: 500;
}}
QPushButton#linkButton:hover, QPushButton#chipButton:hover {{
    color: {TEXT};
    text-decoration: underline;
}}
QPushButton#chipButton {{
    background: {SURFACE_RAISED};
    border-radius: 14px;
    padding: 5px 14px;
    color: {TEXT};
}}
QPushButton#chipButton:hover {{
    text-decoration: none;
    background: {SURFACE_HOVER};
}}
QPushButton#footerToggle {{
    background: transparent;
    border: none;
    color: {TEXT_MUTED};
    padding: 2px 6px;
    font-weight: 600;
}}
QPushButton#footerToggle:hover {{
    color: {TEXT};
}}

QLineEdit, QComboBox, QPlainTextEdit {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    border-radius: 5px;
    padding: 6px 8px;
    selection-background-color: {ACCENT};
    selection-color: {ACCENT_TEXT};
}}
QLineEdit:focus, QComboBox:focus {{
    border-color: {ACCENT};
}}
QLineEdit:read-only {{
    color: {TEXT_MUTED};
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox QAbstractItemView {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT};
    selection-color: {ACCENT_TEXT};
}}
QPlainTextEdit#activityLog {{
    background: {BACKGROUND};
    border: none;
    border-radius: 0;
    color: {TEXT_MUTED};
    font-family: "Consolas";
    font-size: 9pt;
}}
QProgressBar {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    border-radius: 4px;
    max-height: 8px;
}}
QProgressBar::chunk {{
    background: {ACCENT};
    border-radius: 3px;
}}
QRadioButton, QCheckBox {{
    spacing: 8px;
    background: transparent;
}}
QRadioButton::indicator:checked {{
    background: {ACCENT};
    border: 3px solid {SURFACE_RAISED};
    border-radius: 7px;
}}
/* A checkbox's box always shows, outlined and filled (the native one blends
   into the dark background). Checked adds a tick (assets/checkmark.svg);
   the outline turns orange only while hovered. */
QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    background: {SURFACE_RAISED};
    border: 2px solid {TEXT_MUTED};
    border-radius: 3px;
}}
QCheckBox::indicator:hover {{
    border-color: {ACCENT};
}}
QCheckBox::indicator:checked {{
    image: url("{_asset_path(CHECKMARK_FILE_NAME).as_posix()}");
}}
QCheckBox::indicator:disabled {{
    background: {SURFACE};
    border-color: {TEXT_FAINT};
}}

QMenuBar {{
    background: {SURFACE};
}}
QMenuBar::item:selected, QMenu::item:selected {{
    background: {ACCENT};
    color: {ACCENT_TEXT};
}}
QMenu {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 22px;
    border-radius: 4px;
}}
QToolTip {{
    background: {SURFACE_RAISED};
    color: {TEXT};
    border: 1px solid {ACCENT};
    padding: 5px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {BORDER};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{
    background: {ACCENT};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0;
}}
"""


def _palette():
    palette = QPalette()
    colours = {
        QPalette.ColorRole.Window: BACKGROUND,
        QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: SURFACE_RAISED,
        QPalette.ColorRole.AlternateBase: SURFACE,
        QPalette.ColorRole.Text: TEXT,
        QPalette.ColorRole.Button: SURFACE_RAISED,
        QPalette.ColorRole.ButtonText: TEXT,
        QPalette.ColorRole.Highlight: ACCENT,
        QPalette.ColorRole.HighlightedText: ACCENT_TEXT,
        QPalette.ColorRole.ToolTipBase: SURFACE_RAISED,
        QPalette.ColorRole.ToolTipText: TEXT,
        QPalette.ColorRole.PlaceholderText: TEXT_FAINT,
        QPalette.ColorRole.Link: ACCENT,
    }
    for role, colour in colours.items():
        palette.setColor(role, QColor(colour))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(TEXT_FAINT))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(TEXT_FAINT))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(TEXT_FAINT))
    return palette


def _asset_path(file_name):
    """A file in assets/. In a packaged exe it's bundled under
    sys._MEIPASS; running from source, assets/ sits at the repo root,
    beside src/."""
    bundle_root = getattr(sys, "_MEIPASS", None)
    root = Path(bundle_root) if bundle_root else Path(__file__).resolve().parents[3]
    return root / "assets" / file_name


def app_icon_path():
    """The app's icon file (see _asset_path)."""
    return _asset_path(APP_ICON_FILE_NAME)


def app_icon():
    """The app's icon, with every size in the .ico. A null QIcon if the file
    is missing."""
    path = app_icon_path()
    return QIcon(str(path)) if path.is_file() else QIcon()


def apply_theme(application):
    application.setStyle("Fusion")
    application.setPalette(_palette())
    application.setStyleSheet(_stylesheet())
    icon = app_icon()
    if not icon.isNull():
        application.setWindowIcon(icon)  # every window's title bar and taskbar button
