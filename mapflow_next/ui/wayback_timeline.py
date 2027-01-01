"""The timeline of Esri Wayback's dates: a strip over the bottom of the map, where the two dates of change detection
are chosen (spec/002_G § Change detection). The rules are `core/timeline.py`'s. It is told what to show
(`set_view`) and says which two dates the user chose; the controller sets them, here and in the drop-downs."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from qgis.PyQt.QtCore import QEvent, QPointF, QRect, QRectF, Qt, pyqtSignal
from qgis.PyQt.QtGui import QFont, QFontMetrics, QPainter, QPen
from qgis.PyQt.QtWidgets import QWidget

from ..core import timeline as rules
from ..core.guard import guarded
from ..core.wayback import day_text
from .theme import color, load_fonts, stylesheet
from .widgets import button, event_pos, tool

MIN_MAP_WIDTH = 480                 # on a narrower map the drop-downs do the job
MAX_WIDTH, HEIGHT, MARGIN = 900, 124, 10
SIDE, HEADER = 28, 34               # from the strip's edge to the scale; the title row
LINE_Y, YEARS_Y = 70, 112           # the scale's line; the middle of the year labels
REACH, DRAG = 12, 3                 # px: how near a dot takes the mouse, and when a press becomes a drag


@dataclass
class TimelineDate:
    key: str                        # the capture date, YYYY-MM-DD
    tip: str = ""                   # "14 Oct 2013 · 0.3 m · Maxar · less detail (z17)"
    less_detail: bool = False


@dataclass
class TimelineView:
    dates: List[TimelineDate] = field(default_factory=list)
    picked: Tuple[str, ...] = ()    # older, newer; one or none before the search is over
    status: str = ""                # "3 dates so far"; with no dates yet, it is written on the scale
    error: str = ""                 # Esri not answering: the message and Try again, no scale
    compare: Optional[bool] = None  # whether the map is split now; None: no button yet


class WaybackTimeline(QWidget):
    """One painted widget with three buttons. It keeps the mouse and the wheel: the map under it does not move."""
    pairChosen = pyqtSignal(str, str)   # the older and the newer date; the second is "" while only one is chosen
    compareRequested = pyqtSignal()
    retryRequested = pyqtSignal()
    hideRequested = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.view = TimelineView()
        self._later: Optional[TimelineView] = None      # came during a drag: the scale must not move then
        self._wanted = False
        self._press: Optional[Tuple[str, int]] = None   # the date under the mouse button, and where it went down
        self._drag: Optional[Tuple[int, str]] = None    # (side, the date it would take now)
        self._side = rules.OLDER                        # which chosen date the arrow keys move
        self._hover: Optional[str] = None
        self._ring = False                              # the keyboard is in use: show which date it moves
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)      # not the map tool's
        self.setAccessibleName("Timeline of the Esri images of your area")
        self.setStyleSheet(stylesheet())
        self.compare_button = button("Compare", "ghost", size="sm", parent=self)
        self.compare_button.setToolTip("Split the map between the two images: the older one on the left")
        self.compare_button.clicked.connect(guarded(lambda *_: self.compareRequested.emit()))
        self.retry_button = button("Try again", "outline", "refresh", size="sm", parent=self)
        self.retry_button.clicked.connect(guarded(lambda *_: self.retryRequested.emit()))
        self.hide_button = tool("x", "Hide the timeline", "plain", 14, self)
        self.hide_button.clicked.connect(guarded(lambda *_: self.hideRequested.emit()))
        for item in (self.compare_button, self.retry_button, self.hide_button):
            item.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.hide()
        canvas.installEventFilter(self)

    def stop(self) -> None:
        """Unload: off the map."""
        self.canvas.removeEventFilter(self)
        self.hide()
        self.deleteLater()

    # ---------- what it shows, and where ----------

    def show_view(self, view: Optional[TimelineView]) -> None:
        """Show the dates, or hide with None."""
        self._wanted = view is not None
        if view is None:
            self._end_press()
        elif self._press is not None:
            self._later = view
        else:
            self._set_view(view)
        self._place()

    def _set_view(self, view: TimelineView) -> None:
        self.view = view
        if self._hover not in [item.key for item in view.dates]:
            self._set_hover(None)
        self.compare_button.setText("Stop comparing" if view.compare else "Compare")
        self.setAccessibleDescription(" and ".join(day_text(day) for day in view.picked if day) + " chosen"
                                      if any(view.picked) else view.error or view.status)
        self._arrange()
        self.update()

    @property
    def fits(self) -> bool:
        return self.canvas.width() >= MIN_MAP_WIDTH

    def _place(self) -> None:
        shown = self._wanted and self.fits
        if shown:
            width = min(self.canvas.width() - 2 * MARGIN, MAX_WIDTH)
            self.setGeometry((self.canvas.width() - width) // 2, self.canvas.height() - HEIGHT - MARGIN, width, HEIGHT)
        self.setVisible(shown)
        if shown:
            self.raise_()                   # over the line of the split map, which may be newer

    @guarded(default=False)
    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize and self._wanted:
            self._place()
        return False

    @guarded
    def resizeEvent(self, event) -> None:
        self._arrange()

    def _arrange(self) -> None:
        """The buttons: × and Compare at the right of the title row, Try again under the message."""
        for item in (self.compare_button, self.retry_button, self.hide_button):
            item.adjustSize()
        x = self.width() - self.hide_button.width() - 4
        self.hide_button.move(x, (HEADER - self.hide_button.height()) // 2 + 2)
        self.compare_button.move(x - self.compare_button.width() - 2, (HEADER - self.compare_button.height()) // 2 + 2)
        self.compare_button.setVisible(self.view.compare is not None and not self.view.error)
        self.retry_button.move((self.width() - self.retry_button.width()) // 2, 76)
        self.retry_button.setVisible(bool(self.view.error))

    # ---------- the scale ----------

    def _scale(self) -> rules.Scale:
        return rules.scale_of(item.key for item in self.view.dates)

    def _width(self) -> int:
        return self.width() - 2 * SIDE

    def x_of(self, day: str) -> float:
        """Where a date's dot is, in the widget."""
        return SIDE + self._scale().share(rules.day_number(day)) * self._width()

    def _days(self) -> List[str]:
        return [item.key for item in self.view.dates]

    def _picked(self) -> Tuple[str, ...]:
        """The chosen dates, with the one that is dragged where it would go."""
        if self._drag is None:
            return self.view.picked
        side, day = self._drag
        return tuple(day if index == side else item for index, item in enumerate(self.view.picked))

    def _at(self, x: float, y: float) -> Optional[str]:
        """The date whose dot is at a point. A chosen one goes before another as near."""
        if self.view.error or not HEADER <= y <= YEARS_Y - 8:
            return None
        near = [(abs(self.x_of(item.key) - x), item.key not in self.view.picked, item.key) for item in self.view.dates]
        near = [found for found in near if found[0] <= REACH]
        return min(near)[2] if near else None

    # ---------- the mouse ----------

    @guarded
    def mousePressEvent(self, event) -> None:
        event.accept()
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._ring = False
        at = event_pos(event)
        day = self._at(at.x(), at.y())
        if day is not None:
            self._press = (day, at.x())
            if day in self.view.picked:
                self._side = self.view.picked.index(day)
                self.update()

    @guarded
    def mouseMoveEvent(self, event) -> None:
        event.accept()
        at = event_pos(event)
        if self._press is None:
            self._set_hover(self._at(at.x(), at.y()))
            return
        day, start = self._press
        if self._drag is None and (day not in self.view.picked or abs(at.x() - start) <= DRAG):
            return
        # The dot moves as far as the mouse did, wherever in it the mouse holds it
        x = self.x_of(day) + at.x() - start - SIDE
        side = self.view.picked.index(day)
        other = self.view.picked[1 - side] if len(self.view.picked) == 2 else None
        target = rules.nearest(self._days(), self._scale().number_at(x / self._width()), side, other)
        self._drag = (side, target or day)
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.update()

    @guarded
    def mouseReleaseEvent(self, event) -> None:
        event.accept()
        if event.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        day, drag, before = self._press[0], self._drag, self.view.picked
        at = event_pos(event)
        if drag is not None:
            pair = self._picked()
        elif self._at(at.x(), at.y()) == day:
            pair = rules.after_click([item for item in before if item], day)
        else:
            pair = None                     # let go somewhere else: no click
        self._end_press()
        if pair and pair != before:
            if day not in before:
                self._side = pair.index(day)
            self._choose(pair)

    def _end_press(self) -> None:
        later, self._later = self._later, None
        self._press = self._drag = None
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if later is not None:
            self._set_view(later)
        self.update()

    def _choose(self, pair: Tuple[str, ...]) -> None:
        self.pairChosen.emit(pair[0], pair[1] if len(pair) == 2 else "")

    @guarded
    def mouseDoubleClickEvent(self, event) -> None:
        self.mousePressEvent(event)

    @guarded
    def wheelEvent(self, event) -> None:
        event.accept()

    @guarded
    def leaveEvent(self, event) -> None:
        self._set_hover(None)

    def _set_hover(self, day: Optional[str]) -> None:
        if day == self._hover:
            return
        self._hover = day
        self.setToolTip(next((item.tip for item in self.view.dates if item.key == day), ""))
        self.setCursor(Qt.CursorShape.PointingHandCursor if day else Qt.CursorShape.ArrowCursor)
        self.update()

    # ---------- the keyboard ----------

    @guarded
    def keyPressEvent(self, event) -> None:
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        if step is None or self._press is not None:
            event.ignore()
            return
        event.accept()
        self._ring = True
        picked = self.view.picked
        if self._side >= len(picked):
            return
        other = picked[1 - self._side] if len(picked) == 2 else None
        day = rules.neighbour(self._days(), picked[self._side], step, self._side, other)
        if day is not None:
            self._choose(tuple(day if index == self._side else item for index, item in enumerate(picked)))

    @guarded(default=False)
    def focusNextPrevChild(self, forward: bool) -> bool:
        """Tab goes from the older date to the newer one, then to the buttons."""
        side = self._side + (1 if forward else -1)
        if self.hasFocus() and 0 <= side < len(self.view.picked):
            self._side = side
            self.update()
            return True
        return super().focusNextPrevChild(forward)

    @guarded
    def focusInEvent(self, event) -> None:
        if event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason):
            self._side = rules.OLDER if event.reason() == Qt.FocusReason.TabFocusReason else rules.NEWER
            self._ring = True
        self.update()

    @guarded
    def focusOutEvent(self, event) -> None:
        self.update()

    # ---------- the drawing ----------

    def _font(self, size: int, bold: bool = False) -> QFont:
        font = QFont(load_fonts() or self.font().family())
        font.setPixelSize(size)
        font.setBold(bold)
        return font

    @guarded
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color("stroke"), 1))
        painter.setBrush(color("bg"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        self._paint_header(painter)
        if self.view.error:
            painter.setFont(self._font(12))
            painter.setPen(color("text"))
            painter.drawText(QRect(SIDE, HEADER, self._width(), 40),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.view.error)
        else:
            self._paint_scale(painter)
            self._paint_dates(painter)
        painter.end()

    def _paint_header(self, painter: QPainter) -> None:
        title = "Esri images of your area"
        x, room = 14, (self.compare_button if self.compare_button.isVisibleTo(self) else self.hide_button).x() - 8
        painter.setFont(self._font(13, bold=True))
        painter.setPen(color("ink"))
        middle = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        painter.drawText(QRect(x, 2, room - x, HEADER), middle, title)
        x += QFontMetrics(painter.font()).horizontalAdvance(title) + 12
        painter.setFont(self._font(12))
        metrics = QFontMetrics(painter.font())
        painter.setPen(color("text2"))
        if self.view.status and self.view.dates:
            painter.drawText(QRect(x, 2, max(room - x, 0), HEADER), middle, self.view.status)
            x += metrics.horizontalAdvance(self.view.status) + 16
        legend = "less detail"
        size = 16 + metrics.horizontalAdvance(legend)
        if any(item.less_detail for item in self.view.dates) and not self.view.error and x + size <= room:
            self._dot(painter, QPointF(room - size + 5, HEADER / 2 + 2), 4, True, False)
            painter.setPen(color("text2"))
            painter.drawText(QRect(room - size + 14, 2, size, HEADER), middle, legend)

    def _paint_scale(self, painter: QPainter) -> None:
        scale, width = self._scale(), self._width()
        painter.setPen(QPen(color("stroke"), 2))
        painter.drawLine(QPointF(SIDE, LINE_Y), QPointF(SIDE + width, LINE_Y))
        if not self.view.dates:
            if self.view.status:
                painter.setFont(self._font(12))
                painter.setPen(color("text2"))
                painter.drawText(QRect(SIDE, LINE_Y + 4, width, 24), Qt.AlignmentFlag.AlignCenter, self.view.status)
        picked = [day for day in self._picked() if day]
        if len(picked) == 2:
            painter.setPen(QPen(color("primary"), 4))
            painter.drawLine(QPointF(self.x_of(picked[0]), LINE_Y), QPointF(self.x_of(picked[1]), LINE_Y))
        painter.setFont(self._font(11))
        painter.setPen(color("muted"))
        half = 20
        for year, share in scale.years(width, 40):
            painter.drawText(QRectF(SIDE + share * width - half, YEARS_Y - 9, 2 * half, 18),
                             Qt.AlignmentFlag.AlignCenter, str(year))

    def _paint_dates(self, painter: QPainter) -> None:
        dates = sorted(self.view.dates, key=lambda item: item.key)
        picked = self._picked()
        plain, bold = self._font(11), self._font(12, bold=True)
        texts, labels = [], []
        for item in dates:
            chosen = item.key in picked
            text = day_text(item.key) if chosen else rules.month_text(item.key)
            texts.append(text)
            labels.append((self.x_of(item.key) - 8, QFontMetrics(bold if chosen else plain).horizontalAdvance(text) + 2,
                           chosen))
        # The labels may go 20 px past each end of the scale, up to the edge of the strip
        for index, (row, left) in rules.fit_labels(labels, self.width() - 16).items():
            chosen = labels[index][2]
            painter.setFont(bold if chosen else plain)
            painter.setPen(color("ink" if chosen else "text2"))
            painter.drawText(QRectF(8 + left, LINE_Y - 29 if row == 0 else LINE_Y + 12, labels[index][1] + 2, 18),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, texts[index])
        for item in sorted(dates, key=lambda item: item.key in picked):         # the chosen ones over the others
            self._dot(painter, QPointF(self.x_of(item.key), LINE_Y), 5.5 if item.key != self._hover else 7,
                      item.less_detail, item.key in picked)
        if self._ring and self.hasFocus() and self._side < len(picked) and picked[self._side]:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color("focus"), 1.5))
            painter.drawEllipse(QPointF(self.x_of(picked[self._side]), LINE_Y), 12, 12)

    @staticmethod
    def _dot(painter: QPainter, at: QPointF, radius: float, dashed: bool, chosen: bool) -> None:
        """Hollow; filled when chosen. Dashed and grey: the model gets this image with less detail."""
        pen = QPen(color("muted" if dashed and not chosen else "primary"), 1.8)
        if dashed:
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            pen.setDashPattern([1.7, 1.5])
        painter.setPen(pen)
        painter.setBrush(color("bg"))
        if chosen:
            painter.drawEllipse(at, 9, 9)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color("primary"))
            radius = 5.5
        painter.drawEllipse(at, radius, radius)
