"""Card and banner art: no game artwork ships with the app.

When Steam has cached the game's pictures on this PC (see game_install.py),
a banner shows the game's own wide hero image, cropped to fit, with a light
teal wash and the theme's orange glow over it. Otherwise it's drawn from
scratch: a deep teal gradient tinted by the world's name (so each world
looks a little different but stays in the theme), soft light shapes, a warm
orange glow, and the game's own icon, read from the game's exe on this PC,
large and faded behind. When the exe can't be found, the game's first
letter stands in for the icon.
"""

import hashlib

from PySide6.QtCore import QFileInfo, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor, QLinearGradient, QPainter, QPainterPath, QPixmap, QRadialGradient,
)
from PySide6.QtWidgets import QFileIconProvider

from . import theme

ICON_SIZE = 256
# Steam's hero pictures are about 3840 px wide; the banner never needs more.
PICTURE_MAX_WIDTH = 1920


class GameIcons:
    """Game icons read from exes, cached by path. Use on the window's thread."""

    def __init__(self):
        self._cache = {}

    def icon(self, executable):
        """The exe's icon as a QPixmap (up to 256 px), or None."""
        if executable is None:
            return None
        key = str(executable).lower()
        if key not in self._cache:
            pixmap = QFileIconProvider().icon(QFileInfo(str(executable))).pixmap(QSize(ICON_SIZE, ICON_SIZE))
            self._cache[key] = pixmap if not pixmap.isNull() else None
        return self._cache[key]


class GamePictures:
    """Pictures read from files on this PC (Steam's cached game art), cached
    by path and scaled down to at most max_width. Use on the window's thread."""

    def __init__(self, max_width=PICTURE_MAX_WIDTH):
        self.max_width = max_width
        self._cache = {}

    def picture(self, path):
        """The picture as a QPixmap, or None if there's no path or it can't be read."""
        if path is None:
            return None
        key = str(path).lower()
        if key not in self._cache:
            pixmap = QPixmap(str(path))
            if pixmap.isNull():
                pixmap = None
            elif pixmap.width() > self.max_width:
                pixmap = pixmap.scaledToWidth(self.max_width, Qt.TransformationMode.SmoothTransformation)
            self._cache[key] = pixmap
        return self._cache[key]


def _seed(text):
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)


def tint_for(text):
    """A teal colour picked from the text, the same every time: around the
    app icon's teal (hue 185), from a greener teal to a bluer one."""
    hue = 172 + _seed(text) % 26  # 172 (green-teal) to 197 (blue-teal)
    return QColor.fromHsv(hue, 170, 120)


def letter_icon(letter, size):
    """A stand-in icon: the game's first letter on a rounded tile."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    tile = QRectF(size * 0.06, size * 0.06, size * 0.88, size * 0.88)
    gradient = QLinearGradient(tile.topLeft(), tile.bottomRight())
    gradient.setColorAt(0, QColor(theme.SURFACE_HOVER))
    gradient.setColorAt(1, QColor(theme.SURFACE))
    painter.setBrush(gradient)
    painter.setPen(QColor(theme.ACCENT))
    painter.drawRoundedRect(tile, size * 0.18, size * 0.18)
    painter.setPen(QColor(theme.ACCENT))
    painter.setFont(theme.heading_font(size * 0.38))
    painter.drawText(tile, Qt.AlignmentFlag.AlignCenter, (letter or "?")[:1].upper())
    painter.end()
    return pixmap


def _cover_source(picture, rectangle):
    """The part of picture that fills rectangle without stretching (centred crop)."""
    source = QRectF(picture.rect())
    target_ratio = rectangle.width() / max(rectangle.height(), 1.0)
    if source.width() / max(source.height(), 1.0) > target_ratio:
        width = source.height() * target_ratio
        source = QRectF(source.left() + (source.width() - width) / 2, source.top(), width, source.height())
    else:
        height = source.width() / target_ratio
        source = QRectF(source.left(), source.top() + (source.height() - height) / 2, source.width(), height)
    return source


def _paint_picture_background(painter, rectangle, picture):
    """The game's own picture, cropped to fill, washed lightly with the theme."""
    painter.drawPixmap(rectangle, picture, _cover_source(picture, rectangle))
    wash = QLinearGradient(rectangle.topLeft(), rectangle.bottomRight())
    background = QColor(theme.BACKGROUND)
    background.setAlpha(40)
    wash.setColorAt(0.0, background)
    background.setAlpha(110)
    wash.setColorAt(1.0, background)
    painter.fillRect(rectangle, wash)


def paint_banner(painter, rectangle, seed_text, icon, corner_radius=0.0, background=None):
    """Paint banner art into rectangle (a QRectF) with painter. background is
    the game's own wide picture (a QPixmap) when there is one."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(rectangle, corner_radius, corner_radius)
    painter.setClipPath(clip)

    if background is not None and not background.isNull():
        _paint_picture_background(painter, rectangle, background)
        # A softer warm glow from the lower right, then the shade for text.
        glow = QRadialGradient(rectangle.bottomRight(), rectangle.width() * 0.5)
        glow.setColorAt(0, QColor(255, 138, 31, 45))
        glow.setColorAt(1, QColor(255, 138, 31, 0))
        painter.fillRect(rectangle, glow)
        _paint_bottom_shade(painter, rectangle)
        painter.restore()
        return

    tint = tint_for(seed_text)
    base = QLinearGradient(rectangle.topLeft(), rectangle.bottomRight())
    base.setColorAt(0.0, tint.lighter(115))
    base.setColorAt(0.55, QColor(theme.SURFACE))
    base.setColorAt(1.0, QColor(theme.BACKGROUND))
    painter.fillRect(rectangle, base)

    # Soft light shapes, placed from the seed.
    seed = _seed(seed_text)
    painter.setPen(Qt.PenStyle.NoPen)
    for index in range(4):
        part = (seed >> (index * 6)) & 0x3F
        x = rectangle.left() + rectangle.width() * (0.15 + 0.7 * part / 63)
        y = rectangle.top() + rectangle.height() * (0.2 + 0.15 * index)
        radius = rectangle.height() * (0.35 + 0.12 * index)
        light = QRadialGradient(QPointF(x, y), radius)
        light.setColorAt(0, QColor(255, 255, 255, 18))
        light.setColorAt(1, QColor(255, 255, 255, 0))
        painter.setBrush(light)
        painter.drawEllipse(QPointF(x, y), radius, radius)

    # A warm glow from the lower right.
    glow = QRadialGradient(rectangle.bottomRight(), rectangle.width() * 0.6)
    accent = QColor(theme.ACCENT)
    accent.setAlpha(70)
    glow.setColorAt(0, accent)
    glow.setColorAt(1, QColor(255, 138, 31, 0))
    painter.fillRect(rectangle, glow)

    # Diagonal stripes, very faint.
    painter.setPen(QColor(255, 255, 255, 10))
    step = max(14.0, rectangle.height() / 8)
    offset = -rectangle.height()
    while offset < rectangle.width():
        start = QPointF(rectangle.left() + offset, rectangle.bottom())
        painter.drawLine(start, QPointF(start.x() + rectangle.height(), rectangle.top()))
        offset += step

    # The game's icon, large and faded, bleeding off the right edge.
    if icon is not None and not icon.isNull():
        size = rectangle.height() * 1.35
        target = QRectF(rectangle.right() - size * 0.78, rectangle.center().y() - size / 2, size, size)
        painter.setOpacity(0.22)
        painter.drawPixmap(target, icon, QRectF(icon.rect()))
        painter.setOpacity(1.0)

    _paint_bottom_shade(painter, rectangle)
    painter.restore()


def _paint_bottom_shade(painter, rectangle):
    """Darken the bottom so text on top stays readable."""
    shade = QLinearGradient(rectangle.topLeft(), rectangle.bottomLeft())
    shade.setColorAt(0.35, QColor(0, 0, 0, 0))
    shade.setColorAt(1.0, QColor(3, 28, 31, 210))  # dark teal, darker than the window's background
    painter.fillRect(rectangle, shade)
