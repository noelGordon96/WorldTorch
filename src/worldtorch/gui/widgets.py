"""The launcher's own widgets: world cards, the card list and the hero
banner. They paint themselves, using the colours in theme.py and the art in
artwork.py.

Card borders are dark wood; the picked card's border turns orange. Status
pills use green only for a world that's ready to play.
"""

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from . import artwork, theme
from .world_status import WorldState

# Short status words for pills, and their colours. "In use by" is followed
# by the names of the friends who have the world (see the main window).
STATUS_PILLS = {
    WorldState.FREE: ("Ready", theme.STATUS_GREEN),
    WorldState.HELD_BY_OTHER: ("In use by", theme.STATUS_AMBER),
    WorldState.STOPPED: ("Stopped", theme.STATUS_RED),
    WorldState.OWN_SESSION_UNCLOSED: ("Unclosed", theme.STATUS_BLUE),
    WorldState.OWN_PUT_BACK_FAILED: ("Put back failed", theme.STATUS_RED),
    WorldState.PUT_BACK_FAILED: ("Blocked", theme.STATUS_RED),
    WorldState.IN_MAINTENANCE: ("Maintenance", theme.STATUS_PURPLE),
    WorldState.PROBLEM: ("Problem", theme.STATUS_RED),
    WorldState.UNAVAILABLE: ("Unavailable", theme.STATUS_GRAY),
}


@dataclass
class CardEntry:
    """What one card shows."""
    title: str
    game_name: str
    summary: str
    pill_text: str
    pill_colour: str
    icon: object = None        # QPixmap of the game's icon, or None
    seed: str = ""             # picks the banner's tint
    background: object = None  # QPixmap of the game's wide picture from Steam, or None
    group_name: str = ""       # the group whose shared folder holds the world, shown at the bottom


def draw_pill(painter, right, top, text, colour, font):
    """A status pill (dot and word) whose right edge is at `right`. Returns its rectangle."""
    metrics = QFontMetrics(font)
    height = metrics.height() + 8
    width = metrics.horizontalAdvance(text) + height + 10
    rectangle = QRectF(right - width, top, width, height)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(5, 12, 28, 190))
    painter.drawRoundedRect(rectangle, height / 2, height / 2)
    dot = QColor(colour)
    painter.setBrush(dot)
    radius = height * 0.18
    painter.drawEllipse(QPointF(rectangle.left() + height / 2, rectangle.center().y()), radius, radius)
    painter.setPen(dot)
    painter.setFont(font)
    painter.drawText(rectangle.adjusted(height * 0.85, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, text)
    painter.restore()
    return rectangle


class WorldCard(QWidget):
    clicked = Signal()
    double_clicked = Signal()

    ART_HEIGHT = 104
    HEIGHT = 176
    GROUP_LINE_HEIGHT = 24  # added below the summary when the card shows its group
    RADIUS = 10.0
    ICON = 60

    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.selected = False
        self._hovered = False
        self.setFixedHeight(self._height_for(entry))
        self.setMinimumWidth(260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def _height_for(self, entry):
        return self.HEIGHT + (self.GROUP_LINE_HEIGHT if entry.group_name else 0)

    def set_entry(self, entry):
        self.entry = entry
        self.setFixedHeight(self._height_for(entry))
        self.setToolTip(entry.summary)
        self.update()

    def set_selected(self, selected):
        self.selected = selected
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, _event):
        entry = self.entry
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        card = QPainterPath()
        card.addRoundedRect(outer, self.RADIUS, self.RADIUS)
        painter.fillPath(card, QColor(theme.SURFACE_HOVER if self._hovered else theme.SURFACE_RAISED))

        painter.save()
        painter.setClipPath(card)
        art = QRectF(outer.left(), outer.top(), outer.width(), self.ART_HEIGHT)
        artwork.paint_banner(painter, art, entry.seed or entry.title, entry.icon, background=entry.background)
        painter.restore()

        # The game's icon, crisp, on the art's lower edge.
        icon_rectangle = QRectF(outer.left() + 14, art.bottom() - self.ICON * 0.55, self.ICON, self.ICON)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(5, 12, 28, 200))
        painter.drawRoundedRect(icon_rectangle.adjusted(-3, -3, 3, 3), 10, 10)
        icon = entry.icon if entry.icon is not None else artwork.letter_icon(entry.game_name, self.ICON * 2)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(icon_rectangle, icon, QRectF(icon.rect()))

        pill_font = theme.heading_font(8.5)
        draw_pill(painter, outer.right() - 10, outer.top() + 10, entry.pill_text, entry.pill_colour, pill_font)

        text_left = icon_rectangle.right() + 14
        text_width = outer.right() - 12 - text_left
        title_font = theme.heading_font(13)
        painter.setFont(title_font)
        painter.setPen(QColor(theme.TEXT))
        title = QFontMetrics(title_font).elidedText(entry.title, Qt.TextElideMode.ElideRight, int(text_width))
        painter.drawText(QRectF(text_left, art.bottom() + 4, text_width, 24),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        small_font = self.font()
        small_font.setPointSizeF(9)
        painter.setFont(small_font)
        painter.setPen(QColor(theme.TEXT_MUTED))
        painter.drawText(QRectF(text_left, art.bottom() + 26, text_width, 18),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, entry.game_name)
        summary_width = outer.width() - 28
        group_space = self.GROUP_LINE_HEIGHT if entry.group_name else 0
        summary = QFontMetrics(small_font).elidedText(entry.summary, Qt.TextElideMode.ElideRight, int(summary_width))
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(QRectF(outer.left() + 14, outer.bottom() - 26 - group_space, summary_width, 20),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, summary)

        # The group, under a thin divider: two groups can have worlds with the same name.
        if entry.group_name:
            divider_y = outer.bottom() - self.GROUP_LINE_HEIGHT - 2
            painter.setPen(QPen(QColor(theme.BORDER), 1))
            painter.drawLine(QPointF(outer.left() + 14, divider_y), QPointF(outer.right() - 14, divider_y))
            label_font = theme.heading_font(7.5)
            painter.setFont(label_font)
            painter.setPen(QColor(theme.TEXT_FAINT))
            label = "GROUP"
            label_width = QFontMetrics(label_font).horizontalAdvance(label) + 8
            line = QRectF(outer.left() + 14, divider_y + 2, summary_width, self.GROUP_LINE_HEIGHT - 4)
            painter.drawText(line, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
            painter.setFont(small_font)
            painter.setPen(QColor(theme.TEXT_MUTED))
            group = QFontMetrics(small_font).elidedText(entry.group_name, Qt.TextElideMode.ElideRight,
                                                        int(summary_width - label_width))
            painter.drawText(line.adjusted(label_width, 0, 0, 0),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, group)

        # Wood border; orange when picked.
        if self.selected:
            pen = QPen(QColor(theme.ACCENT), 2.5)
        else:
            pen = QPen(QColor(theme.WOOD_HOVER if self._hovered else theme.WOOD), 1.5)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(card)
        painter.end()


class WorldCardList(QScrollArea):
    """A scrolling column of world cards; one can be picked."""

    currentRowChanged = Signal(int)
    activated = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._container = QWidget()
        self._layout = QVBoxLayout(self._container)
        self._layout.setContentsMargins(14, 14, 14, 14)
        self._layout.setSpacing(12)
        self._layout.addStretch(1)
        self.setWidget(self._container)
        self._cards = []
        self._current_row = -1

    def count(self):
        return len(self._cards)

    def currentRow(self):
        return self._current_row

    def card(self, row):
        return self._cards[row]

    def set_entries(self, entries):
        """Show these cards, keeping the picked row if it's still there (no signal)."""
        if len(entries) != len(self._cards):
            for card in self._cards:
                self._layout.removeWidget(card)
                card.hide()
                card.deleteLater()
            self._cards = []
            for row, entry in enumerate(entries):
                card = WorldCard(entry, self._container)
                card.clicked.connect(lambda chosen=row: self.setCurrentRow(chosen))
                card.double_clicked.connect(lambda chosen=row: self.activated.emit(chosen))
                self._layout.insertWidget(row, card)
                self._cards.append(card)
        for card, entry in zip(self._cards, entries):
            card.set_entry(entry)
        if self._current_row >= len(self._cards):
            self._current_row = -1
        self._show_selection()

    def setCurrentRow(self, row):
        row = row if 0 <= row < len(self._cards) else -1
        changed = row != self._current_row
        self._current_row = row
        self._show_selection()
        if row >= 0:
            self.ensureWidgetVisible(self._cards[row])
        if changed and not self.signalsBlocked():
            self.currentRowChanged.emit(row)

    def _show_selection(self):
        for row, card in enumerate(self._cards):
            card.set_selected(row == self._current_row)

    def sizeHint(self):
        return QSize(340, 600)


class HeroBanner(QWidget):
    """The big banner above the picked world's details."""

    HEIGHT = 236
    ICON = 128
    LOGO_MAX_WIDTH = 260
    LOGO_MAX_HEIGHT = 72

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.title = ""
        self.subtitle = ""
        self.seed = "WorldTorch"
        self.icon = None
        self.pill = None  # (text, colour)
        self.background = None  # the game's wide picture from Steam
        self.logo = None        # the game's title logo from Steam

    def set_world(self, title, subtitle, seed, icon, pill, background=None, logo=None):
        self.title, self.subtitle, self.seed, self.icon, self.pill = title, subtitle, seed or title, icon, pill
        self.background, self.logo = background, logo
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(0, 0, 0, 0)
        artwork.paint_banner(painter, area, self.seed, self.icon, corner_radius=14, background=self.background)
        if self.logo is not None and not self.logo.isNull():
            scale = min(self.LOGO_MAX_WIDTH / self.logo.width(), self.LOGO_MAX_HEIGHT / self.logo.height(), 1.0)
            # Top right, under the status pill.
            width, height = self.logo.width() * scale, self.logo.height() * scale
            logo_rectangle = QRectF(area.right() - 24 - width, area.top() + 56, width, height)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(logo_rectangle, self.logo, QRectF(self.logo.rect()))
        painter.setPen(QPen(QColor(theme.WOOD), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(area.adjusted(0.75, 0.75, -0.75, -0.75), 14, 14)

        left = area.left() + 28
        if self.title:
            icon = self.icon if self.icon is not None else artwork.letter_icon(self.subtitle or self.title, self.ICON * 2)
            icon_rectangle = QRectF(left, area.bottom() - self.ICON - 28, self.ICON, self.ICON)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(5, 12, 28, 170))
            painter.drawRoundedRect(icon_rectangle.adjusted(-6, -6, 6, 6), 18, 18)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(icon_rectangle, icon, QRectF(icon.rect()))
            left = icon_rectangle.right() + 28

        text_width = area.right() - 24 - left
        title_font = theme.heading_font(28)
        painter.setFont(title_font)
        painter.setPen(QColor(theme.TEXT))
        title = QFontMetrics(title_font).elidedText(self.title, Qt.TextElideMode.ElideRight, int(text_width))
        painter.drawText(QRectF(left, area.bottom() - 100, text_width, 48),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, title)
        subtitle_font = theme.heading_font(12, QFont.Weight.Normal)
        painter.setFont(subtitle_font)
        painter.setPen(QColor(theme.TEXT_MUTED))
        painter.drawText(QRectF(left, area.bottom() - 50, text_width, 24),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.subtitle)
        if self.pill:
            draw_pill(painter, area.right() - 18, area.top() + 18, self.pill[0], self.pill[1], theme.heading_font(10))
        painter.end()
