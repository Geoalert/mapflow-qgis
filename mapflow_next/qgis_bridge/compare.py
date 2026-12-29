"""Two images of one place on the map, split by a line: the older one on the left, the newer one on the right.

The map canvas itself draws the right side, with every layer that is on. Over its left part goes a second
rendering of the same view without the newer image, so the older one shows there, under the same results. It is a
canvas item, not a second canvas: the map tools, the selection and the editing work on both sides."""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from qgis.core import (QgsExpressionContext, QgsExpressionContextUtils, QgsMapLayer, QgsMapRendererParallelJob,
                       QgsMapSettings, QgsPointXY, QgsProject)
from qgis.gui import QgsMapCanvasItem
from qgis.PyQt.QtCore import QEvent, QObject, QRectF, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QPainter, QTransform
from qgis.PyQt.QtWidgets import QLabel, QToolButton, QWidget

from ..core.guard import guarded

PREVIEW_MS = 250            # how often an unfinished rendering is shown, as the map canvas does
MARGIN, GAP = 10, 14        # of the captions: to the top of the map, and to the line
CAPTION_STYLE = ("background: rgba(23, 25, 35, 215); color: #ffffff; border: 0; border-radius: 4px; "
                 "padding: 4px 8px; font-size: 12px; font-weight: 600;")


class _OlderSide(QgsMapCanvasItem):
    """The rendering without the newer image, drawn from the left edge of the map to the line."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.line = 0
        self.image = None
        self.settings: Optional[QgsMapSettings] = None      # of the view `image` shows
        self.setZValue(-5)                  # over the map, under selections, drawings and the other canvas items

    def set_line(self, x: int) -> None:
        self.prepareGeometryChange()
        self.line = x
        self.update()

    def show_image(self, image, settings: QgsMapSettings) -> None:
        self.image, self.settings = image, settings
        self.update()

    @guarded(default=QRectF())
    def boundingRect(self) -> QRectF:
        """More than the left side: the canvas drags the map by shifting its whole scene, this item with it, and
        `_side` has to reach the left edge and the line all the time."""
        width, height = self.canvas.width(), self.canvas.height()
        return QRectF(-width, -height, 3 * width, 3 * height)

    def _side(self) -> QRectF:
        """The part of the scene that is now left of the line."""
        corner = self.canvas.mapToScene(0, 0)
        return QRectF(corner.x(), corner.y(), self.line, self.canvas.height())

    @guarded
    def updatePosition(self) -> None:
        """The map was moved or zoomed: the picture moves with it until the new one is there."""
        self.update()

    def _placed(self) -> Optional[QTransform]:
        """From the picture to the present view: they differ while the map is dragged or a new picture renders."""
        size, to_map = self.settings.outputSize(), self.settings.mapToPixel()
        width, height = size.width(), size.height()
        if not width or not height or self.settings.destinationCrs() != self.canvas.mapSettings().destinationCrs():
            return None
        origin, right, down = [self.toCanvasCoordinates(QgsPointXY(to_map.toMapCoordinates(x, y)))
                               for x, y in ((0, 0), (width, 0), (0, height))]
        parts = ((right.x() - origin.x()) / width, (right.y() - origin.y()) / width,
                 (down.x() - origin.x()) / height, (down.y() - origin.y()) / height)
        if all(abs(part - same) < 1e-4 for part, same in zip(parts, (1, 0, 0, 1))):
            # The same scale: on whole pixels, or the picture would blur
            return QTransform.fromTranslate(round(origin.x()), round(origin.y()))
        return QTransform(*parts, origin.x(), origin.y())

    @guarded
    def paint(self, painter, *_args) -> None:
        if painter is None:
            return
        side = self._side()
        painter.save()
        try:
            painter.setClipRect(side)
            painter.fillRect(side, self.canvas.canvasColor())
            placed = self._placed() if self.image is not None else None
            if placed is not None:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.setTransform(placed, True)
                painter.drawImage(0, 0, self.image)
        finally:
            painter.restore()


class MapCompare(QObject):
    """The split of the main map canvas. One pair of layers at a time. `make_line(canvas)` makes the line that is
    dragged (`ui.split_line.SplitLine`, which this package may not import)."""

    closed = pyqtSignal()               # one map again: ✕, a layer of the pair removed, another comparison

    def __init__(self, canvas, make_line: Callable, project: Optional[QgsProject] = None, parent=None):
        super().__init__(parent)
        self.canvas, self.make_line = canvas, make_line
        self.project = project or QgsProject.instance()
        self.pair: Optional[Tuple[str, str]] = None         # the layer ids: older, newer
        self.share = 0.5                                    # of the map's width that is left of the line
        self.side: Optional[_OlderSide] = None
        self.line: Optional[QWidget] = None
        self.captions: List[QLabel] = []
        self.close_button: Optional[QToolButton] = None
        self._job: Optional[QgsMapRendererParallelJob] = None
        self._ending: List[QgsMapRendererParallelJob] = []  # cancelled, and not finished yet
        self._preview = QTimer(self)
        self._preview.setInterval(PREVIEW_MS)
        self._preview.timeout.connect(guarded(self._show_rendered))

    @property
    def is_open(self) -> bool:
        return self.pair is not None

    @property
    def is_shown(self) -> bool:
        """Split now. An open comparison waits, unsplit, while one of its images is switched off in the Layers
        panel, or while the older one lies over the newer: both sides would show the same."""
        return self.side is not None and self.side.isVisible()

    # ---------- open and close ----------

    def open(self, older: QgsMapLayer, newer: QgsMapLayer, captions: Tuple[str, str]) -> None:
        """Split the map between two layers, with the line in the middle. Another comparison ends."""
        self.close()
        self.pair, self.share = (older.id(), newer.id()), 0.5
        self.side = _OlderSide(self.canvas)
        self.line = self.make_line(self.canvas)
        self.line.moved.connect(guarded(self.move_line))
        for text in captions:
            caption = QLabel(text, self.canvas)
            caption.setTextFormat(Qt.TextFormat.PlainText)
            caption.setStyleSheet(CAPTION_STYLE)
            caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            caption.adjustSize()
            self.captions.append(caption)
        self.close_button = QToolButton(self.canvas)
        self.close_button.setText("✕")
        self.close_button.setToolTip("Stop comparing: show one map again")
        self.close_button.setAccessibleName("Stop comparing")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setStyleSheet(f"QToolButton {{ {CAPTION_STYLE} }}")
        self.close_button.clicked.connect(guarded(lambda *_: self.close()))
        self.close_button.adjustSize()
        self.canvas.installEventFilter(self)
        self.canvas.renderStarting.connect(self._render)
        self.canvas.layersChanged.connect(self._update_shown)
        self.project.layersWillBeRemoved.connect(self._on_layers_removed)
        self._update_shown()
        if self.is_shown:
            self._render()

    def close(self) -> None:
        """Back to one map. The layers stay."""
        if not self.is_open:
            return
        self.pair = None
        for signal, slot in ((self.canvas.renderStarting, self._render),
                             (self.canvas.layersChanged, self._update_shown),
                             (self.project.layersWillBeRemoved, self._on_layers_removed)):
            try:
                signal.disconnect(slot)
            except TypeError:
                pass
        self.canvas.removeEventFilter(self)
        self._cancel_job()
        self.canvas.scene().removeItem(self.side)
        for widget in (self.line, self.close_button, *self.captions):
            widget.hide()
            widget.deleteLater()            # not at once: the button that closes it is one of them
        self.side = self.line = self.close_button = None
        self.captions = []
        self.closed.emit()

    def stop(self) -> None:
        """Unload: close, and wait for the renderings that were cancelled, so that none outlives the plugin."""
        self.close()
        for job in list(self._ending):
            job.cancel()
        self._ending.clear()

    @guarded
    def _on_layers_removed(self, layer_ids) -> None:
        if self.pair and set(self.pair) & set(layer_ids):
            self.close()

    # ---------- the line ----------

    def line_x(self) -> int:
        return round(self.canvas.width() * self.share)

    def move_line(self, x: int) -> None:
        width = self.canvas.width()
        if self.is_open and width:
            self.share = min(max(x / width, 0.0), 1.0)
            self._place()

    def _place(self) -> None:
        width, height, x = self.canvas.width(), self.canvas.height(), self.line_x()
        shown = self.is_shown
        self.side.set_line(x)
        self.line.place(x, height)
        self.close_button.move(width - self.close_button.width() - MARGIN, MARGIN)
        older, newer = self.captions
        older.move(x - GAP - older.width(), MARGIN)
        newer.move(x + GAP, MARGIN)
        # A caption that has no room on its own side goes: it must not name the other image
        older.setVisible(shown and older.x() >= 0)
        newer.setVisible(shown and newer.geometry().right() < self.close_button.x())
        self.line.setVisible(shown)
        self.close_button.setVisible(shown)

    @guarded
    def _update_shown(self) -> None:
        if not self.is_open:
            return
        on = [layer.id() for layer in self.canvas.layers()]         # the upper one first
        older, newer = self.pair
        shown = older in on and newer in on and on.index(newer) < on.index(older)
        self.side.setVisible(shown)
        if not shown:
            self._cancel_job()
            self.side.show_image(None, None)        # it would be out of date when the images are on again
        self._place()

    @guarded(default=False)
    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize and self.is_open:
            self._place()
        return False

    # ---------- the rendering of the left side ----------

    @guarded
    def _render(self) -> None:
        """The canvas starts to draw its view: draw the same view without the newer image."""
        if not self.is_shown:
            return
        self._cancel_job()
        settings = QgsMapSettings(self.canvas.mapSettings())
        settings.setLayers([layer for layer in self.canvas.layers() if layer.id() != self.pair[1]])
        context = QgsExpressionContext()
        context.appendScope(QgsExpressionContextUtils.globalScope())
        context.appendScope(QgsExpressionContextUtils.projectScope(self.project))
        context.appendScope(QgsExpressionContextUtils.mapSettingsScope(settings))
        settings.setExpressionContext(context)
        job = self._job = QgsMapRendererParallelJob(settings)
        job.finished.connect(guarded(lambda: self._on_rendered(job)))
        job.start()
        self._preview.start()

    def _show_rendered(self) -> None:
        if self._job is not None and self.side is not None:
            self.side.show_image(self._job.renderedImage(), self._job.mapSettings())

    def _on_rendered(self, job: QgsMapRendererParallelJob) -> None:
        if job is self._job:
            self._preview.stop()
            self._show_rendered()
            self._job = None
        elif job in self._ending:
            self._ending.remove(job)
        # The connection to this slot and the job keep each other alive: without this, every picture of the map
        # stays in memory until Python looks for such cycles
        job.deleteLater()

    def _cancel_job(self) -> None:
        self._preview.stop()
        job, self._job = self._job, None
        if job is not None:
            self._ending.append(job)        # it must live until it ends, and nobody waits for it here
            job.cancelWithoutBlocking()
