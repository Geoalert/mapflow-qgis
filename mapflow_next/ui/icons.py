"""Feather line icons (the design system's first icon set) and Mapflow's model pictograms, tinted on demand."""
from __future__ import annotations

import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Optional

from qgis.PyQt.QtCore import QByteArray, QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QColor, QGuiApplication, QIcon, QImage, QPainter, QPen, QPixmap
from qgis.PyQt.QtSvg import QSvgRenderer
from qgis.PyQt.QtWidgets import QLabel, QWidget

try:
    from qgis.PyQt.QtSvg import QSvgWidget                # Qt 5 (QGIS 3)
except ImportError:                                       # Qt 6 (QGIS 4) moved it to QtSvgWidgets
    try:
        from qgis.PyQt.QtSvgWidgets import QSvgWidget
    except ImportError:                                   # QGIS 4 builds without the qgis.PyQt shim for it
        from PyQt6.QtSvgWidgets import QSvgWidget

from ..config import RESOURCES

FEATHER = {
    "search": '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
    "chevron-down": '<polyline points="6 9 12 15 18 9"/>',
    "chevron-up": '<polyline points="18 15 12 9 6 15"/>',
    "chevron-left": '<polyline points="15 18 9 12 15 6"/>',
    "chevron-right": '<polyline points="9 18 15 12 9 6"/>',
    "arrow-up-right": '<path fill="#000" stroke="none" transform="translate(-5.4 0.95)" '
                      'd="M17.23 11.18 L18.77 5.80 Q19 5 18.20 5.23 '
                      'L12.82 6.77 Q12 7 12.60 7.60 L13.97 8.97 '
                      'L6.81 16.13 Q6.37 16.57 6.81 17.01 L6.99 17.19 Q7.43 17.63 7.87 17.19 '
                      'L15.03 10.03 L16.40 11.40 Q17 12 17.23 11.18 Z"/>',
    "external": '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 '
                '9"/>'
                '<line x1="10" y1="14" x2="21" y2="3"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83'
                'l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4'
                'a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 '
                '0-1.51-1'
                'H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 '
                '2.83-2.83l.06.06'
                'A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 '
                '0 0 0'
                ' 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 '
                '0 1'
                ' 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
    "user": '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    "pen": '<path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/>',
    "pointer": '<path d="M3 3l7.07 16.97 2.51-7.39 7.39-2.51L3 3z"/><path d="M13 13l6 6"/>',
    "maximize": '<path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 '
                '2h3"/>',
    "upload": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/>'
              '<line x1="12" y1="3" x2="12" y2="15"/>',
    "layers": '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/>'
              '<polyline points="2 12 12 17 22 12"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><circle cx="8.5" cy="8.5" r="1.5"/>'
             '<polyline points="21 15 16 10 5 21"/>',
    "eye": '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/>'
                '<line x1="12" y1="15" x2="12" y2="3"/>',
    "more": '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "x": '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    "star": '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 '
            '8.26 12 2"/>',
    "star-filled": '<polygon fill="#000" points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 '
                   '7 14.14 2 9.27 8.91 8.26 12 2"/>',
    "blank": '',
    "refresh": '<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>',
    "play": '<polygon points="5 3 19 12 5 21 5 3"/>',
    "home": '<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    "list": '<line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" '
            'y2="18"/>'
            '<line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" '
            'x2="3.01" y2="18"/>',
    "globe": '<circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/>'
             '<path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>',
    "key": '<path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 '
           '3L22 7'
           'l-3-3m-3.5 3.5L19 4"/>',
    "login": '<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><polyline points="10 17 15 12 10 7"/>'
             '<line x1="15" y1="12" x2="3" y2="12"/>',
    "logout": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/>'
              '<line x1="21" y1="12" x2="9" y2="12"/>',
    "grid": '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/>'
            '<rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/>',
    "coins": '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/>'
             '<path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/>',
    "info": '<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" '
            'y2="8"/>',
    "alert": '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/>'
             '<line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    "book": '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 '
            '3-3h7z"/>',
    "home": '<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    "folder": '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>',
    "folder-move": '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>'
                   '<polyline points="12 10 15 13 12 16"/><line x1="8" y1="13" x2="15" y2="13"/>',
    "sort": '<line x1="7" y1="4" x2="7" y2="20"/><polyline points="3 8 7 4 11 8"/>'
            '<line x1="17" y1="20" x2="17" y2="4"/><polyline points="13 16 17 20 21 16"/>',
    "copy": '<rect x="9" y="9" width="13" height="13" rx="2" ry="2"/>'
            '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    "sliders": '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" '
               'x2="12" y2="12"/>'
               '<line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" '
               'x2="20" y2="3"/>'
               '<line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" '
               'x2="23" y2="16"/>',
    "edit": '<path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/>'
            '<path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>',
    "map": '<polygon points="1 6 1 22 8 18 16 22 23 18 23 2 16 6 8 2 1 6"/><line x1="8" y1="2" x2="8" y2="18"/>'
           '<line x1="16" y1="6" x2="16" y2="22"/>',
    "plus": '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    "trash": '<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>'
             '<path d="M10 11v6"/><path d="M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>',
    "file": '<path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="13 2 13 9 20 9"/>',
    "calendar": '<rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/>'
                '<line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>',
    "share": '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/>'
             '<line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/>',
    "users": '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/>'
             '<path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    # Lucide "pin" (ISC licence, a Feather fork); "pin-filled" is the same pin, filled, for pinned projects
    "pin": '<line x1="12" y1="17" x2="12" y2="22"/><path d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 '
           '10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24Z"/>',
    "pin-filled": '<line x1="12" y1="17" x2="12" y2="22"/><path fill="#000" d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79'
                  'l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9'
                  'A2 2 0 0 0 5 15.24Z"/>',
    "check-circle": '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>',
    "x-circle": '<circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" '
                'y2="15"/>',
    "message": '<path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7'
               'a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/>',
}

MODEL_ICONS = ("buildings", "cityscape", "crane", "forest", "road", "tractor", "uav-house", "segment-anything")


def screen_scale() -> float:
    """Device pixels per point of the main screen: 1 on a plain Windows monitor, 1.25 or 1.5 when Windows
    scales the display, 2 on Retina. Icons are drawn at exactly this, so none is scaled after drawing."""
    app = QGuiApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    ratio = screen.devicePixelRatio() if screen is not None else 2.0
    return max(1.0, round(ratio * 4) / 4)


def _render(svg: bytes, size: int, color: Optional[str], scale: float = 2.0) -> QPixmap:
    side = max(1, round(size * scale))
    pixmap = QPixmap(side, side)
    pixmap.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, side, side))
    if color:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(pixmap.rect(), QColor(color))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def _svg(name: str) -> Optional[bytes]:
    if name in FEATHER:
        return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#000" '
                f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{FEATHER[name]}</svg>').encode()
    path = RESOURCES / "icons" / "models" / f"{name}.svg"
    return path.read_bytes() if path.exists() else None


@lru_cache(maxsize=256)
def pixmap(name: str, color: str = "#4a5568", size: int = 16, scale: float = 0.0) -> QPixmap:
    """The icon drawn from its SVG at the screen's own scale (or `scale`), for labels."""
    svg = _svg(name)
    return _render(svg, size, color, scale or screen_scale()) if svg else QPixmap()


@lru_cache(maxsize=256)
def icon(name: str, color: str = "#4a5568", size: int = 16) -> QIcon:
    """The icon drawn from its SVG at 1×, 2× and the screen's scale: Qt shows the one that matches the
    display, so it is never a larger drawing scaled down (which blurs thin lines on Windows at 100 %)."""
    result = QIcon()
    for scale in sorted({1.0, 2.0, screen_scale()}):
        result.addPixmap(pixmap(name, color, size, scale))
    return result


def svg_markup(name: str, color: str) -> str:
    body = FEATHER[name].replace('fill="#000"', f'fill="{color}"')
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')


def gift_pixmap(color: str) -> QPixmap:
    """A 13×14 gift drawn on the pixel grid, 1 px lines: a Feather icon at this size, its 24-grid lines between
    pixels, comes out blurred."""
    scale = screen_scale()
    pixmap = QPixmap(round(13 * scale), round(14 * scale))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.scale(scale, scale)
    pen = QPen(QColor(color), 1)
    painter.setPen(pen)
    painter.drawRect(QRectF(0.5, 4.5, 12, 3))            # the lid
    painter.drawRect(QRectF(1.5, 7.5, 10, 6))            # the box
    painter.drawLine(QPointF(6.5, 4.5), QPointF(6.5, 13.5))   # the ribbon
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)   # the bow's two loops are round
    painter.drawEllipse(QRectF(3, 1.5, 3.5, 3))
    painter.drawEllipse(QRectF(6.5, 1.5, 3.5, 3))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def icon_file(name: str, color: str) -> str:
    """The icon as an SVG file, for stylesheet rules that need an image path (the arrow of a combo box)."""
    folder = Path(tempfile.gettempdir()) / "mapflow_next_icons"
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}-{color.lstrip('#')}.svg"
    if not path.exists():
        path.write_text(svg_markup(name, color), encoding="utf-8")
    return path.as_posix()


MARK_COLOR_DARK = "#FFFFFF"
APP_ICON_COLOR = "#1A234B"            # the single-stripe mark (toolbar, header, Plugin Manager)


def _svg_widget(data: bytes, width: int, height: int, parent: Optional[QWidget]) -> QSvgWidget:
    """Drawn as a vector at paint time, so it stays sharp at any screen scaling."""
    widget = QSvgWidget(parent)
    widget.load(QByteArray(data))
    widget.setFixedSize(width, height)
    widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    return widget


def logo_widget(dark: bool, height: int = 26, parent: Optional[QWidget] = None) -> QLabel:
    """The Mapflow logo (mark and wordmark). Drawn 4× larger and scaled down smoothly: the mark's waves are
    thinner than a pixel, and drawn at size they come out broken, like dashes."""
    renderer = QSvgRenderer(QByteArray((RESOURCES / "icons" / ("logo-dark.svg" if dark else "logo-light.svg"))
                                       .read_bytes()))
    width = round(height * renderer.defaultSize().width() / max(1, renderer.defaultSize().height()))
    scale = screen_scale()
    big = QImage(round(width * scale * 4), round(height * scale * 4), QImage.Format.Format_ARGB32_Premultiplied)
    big.fill(Qt.GlobalColor.transparent)
    painter = QPainter(big)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, big.width(), big.height()))
    painter.end()
    pixmap = QPixmap.fromImage(big.scaled(round(width * scale), round(height * scale),
                                          Qt.AspectRatioMode.IgnoreAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))
    pixmap.setDevicePixelRatio(scale)
    label = QLabel(parent)
    label.setPixmap(pixmap)
    label.setFixedSize(width, height)
    return label


def mark_widget(dark: bool, size: int = 26, parent: Optional[QWidget] = None) -> QSvgWidget:
    """The round Mapflow mark on its own, with one stripe: the full mark's stripes blur together at this size."""
    data = (RESOURCES / "icons" / "mark-simple.svg").read_bytes()
    if dark:
        data = data.replace(APP_ICON_COLOR.encode(), MARK_COLOR_DARK.encode())
    return _svg_widget(data, size, size, parent)


def app_icon(dark: bool = False) -> QIcon:
    """Toolbar, menu and window icon: the mark with one stripe (several stripes blur at 16–24 px), white on
    a dark QGIS theme. QIcon draws the SVG at whatever size and scale QGIS asks for."""
    path = RESOURCES / "icons" / "mark-simple.svg"
    if not dark:
        return QIcon(str(path))
    folder = Path(tempfile.gettempdir()) / "mapflow_next_icons"
    folder.mkdir(exist_ok=True)
    inverted = folder / "mark-simple-dark.svg"
    inverted.write_text(path.read_text(encoding="utf-8").replace(APP_ICON_COLOR, MARK_COLOR_DARK), encoding="utf-8")
    return QIcon(str(inverted))
