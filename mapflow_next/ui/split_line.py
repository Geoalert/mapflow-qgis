"""The line between two images on the map, with a round handle to drag it."""
from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import QPoint, QRect, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QPainter, QPen, QRegion
from qgis.PyQt.QtWidgets import QWidget

from ..core.guard import guarded
from .widgets import event_pos

HANDLE, GRIP, LINE = 32, 9, 3       # the round handle, the part of the line that takes the mouse, the line drawn


class SplitLine(QWidget):
    """The line and its handle. Only they take the mouse: beside them it goes to the map."""
    moved = pyqtSignal(int)         # the line's new x on the map

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setCursor(Qt.CursorShape.SplitHCursor)
        self.setToolTip("Drag to compare the two images")
        self._grabbed: Optional[int] = None         # where in the widget the mouse holds it

    def place(self, x: int, height: int) -> None:
        self.setGeometry(x - HANDLE // 2, 0, HANDLE, height)

    def _handle(self) -> QRect:
        return QRect(0, (self.height() - HANDLE) // 2, HANDLE, HANDLE)

    @guarded
    def resizeEvent(self, event) -> None:
        grip = QRegion(QRect((HANDLE - GRIP) // 2, 0, GRIP, self.height()))
        self.setMask(grip.united(QRegion(self._handle(), QRegion.RegionType.Ellipse)))

    @guarded
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle = HANDLE // 2
        painter.fillRect(QRect(middle - LINE // 2 - 1, 0, LINE + 2, self.height()), QColor(23, 25, 35, 90))
        painter.fillRect(QRect(middle - LINE // 2, 0, LINE, self.height()), QColor("#ffffff"))
        circle = self._handle().adjusted(2, 2, -2, -2)
        painter.setPen(QPen(QColor(23, 25, 35, 90), 1))
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(circle)
        painter.setPen(QPen(QColor("#2b6cb0"), 2))
        y = circle.center().y()
        for sign in (-1, 1):                        # ‹ ›
            tip, back = middle + sign * 9, middle + sign * 5
            painter.drawLine(QPoint(back, y - 4), QPoint(tip, y))
            painter.drawLine(QPoint(tip, y), QPoint(back, y + 4))
        painter.end()

    @guarded
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._grabbed = event_pos(event).x() - HANDLE // 2

    @guarded
    def mouseMoveEvent(self, event) -> None:
        if self._grabbed is not None:
            self.moved.emit(self.x() + event_pos(event).x() - self._grabbed)

    @guarded
    def mouseReleaseEvent(self, event) -> None:
        self._grabbed = None
