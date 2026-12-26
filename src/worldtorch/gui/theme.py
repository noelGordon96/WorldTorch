"""The launcher's look: a deep blue theme with orange accents, a dark wood
brown on card borders, and green only on status indicators (ready, online).

Colours are named here once and used by the stylesheet and by the widgets
that paint themselves (cards and banners). apply_theme sets the Fusion
style, a matching palette (for dialogs and anything the stylesheet doesn't
reach) and the stylesheet on the whole application.
"""

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

BACKGROUND = "#0a1630"       # the window
SURFACE = "#0f2147"          # panels
SURFACE_RAISED = "#16305f"   # cards, inputs
SURFACE_HOVER = "#1c3a72"
BORDER = "#24457f"
TEXT = "#e9effc"
TEXT_MUTED = "#8ea3c9"
TEXT_FAINT = "#5f76a0"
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
QRadioButton, QCheckBox {{
    spacing: 8px;
    background: transparent;
}}
QRadioButton::indicator:checked {{
    background: {ACCENT};
    border: 3px solid {SURFACE_RAISED};
    border-radius: 7px;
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


def apply_theme(application):
    application.setStyle("Fusion")
    application.setPalette(_palette())
    application.setStyleSheet(_stylesheet())
