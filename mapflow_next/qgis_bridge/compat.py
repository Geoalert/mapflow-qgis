"""The few names that differ between QGIS 3 (Qt 5) and QGIS 4 (Qt 6), resolved once.

Everything else in the plugin is written so that both accept it: scoped enums
(`Qt.AlignmentFlag.AlignLeft`, `Qgis.MessageLevel.Info`), `exec()` instead of `exec_()`,
and `qgis.PyQt` imports only.
"""
from __future__ import annotations

from qgis.core import Qgis, QgsWkbTypes

QGIS_VERSION_INT = Qgis.QGIS_VERSION_INT                 # 34400 for 3.44, 40200 for 4.2
QGIS_MAJOR = QGIS_VERSION_INT // 10000

# Geometry types: Qgis.GeometryType since 3.30 (and in QGIS 4); QgsWkbTypes.*Geometry before.
if hasattr(Qgis, "GeometryType"):
    POINT_GEOMETRY = Qgis.GeometryType.Point
    LINE_GEOMETRY = Qgis.GeometryType.Line
    POLYGON_GEOMETRY = Qgis.GeometryType.Polygon
else:                                                     # QGIS 3.22 – 3.28
    # Spelled with the enum name, although only QGIS 3 runs this branch: the Qt 6 check on plugins.qgis.org
    # reads the source without running it and rejects the short form.
    POINT_GEOMETRY = QgsWkbTypes.GeometryType.PointGeometry
    LINE_GEOMETRY = QgsWkbTypes.GeometryType.LineGeometry
    POLYGON_GEOMETRY = QgsWkbTypes.GeometryType.PolygonGeometry

# Layer types (the Layers panel's per-type actions): Qgis.LayerType since 3.30 (and in QGIS 4); QgsMapLayerType before.
if hasattr(Qgis, "LayerType"):
    VECTOR_LAYER = Qgis.LayerType.Vector
    RASTER_LAYER = Qgis.LayerType.Raster
else:                                                     # QGIS 3.22 – 3.28
    from qgis.core import QgsMapLayerType
    VECTOR_LAYER = QgsMapLayerType.VectorLayer
    RASTER_LAYER = QgsMapLayerType.RasterLayer

# The task flag that lets the user cancel a task in the Tasks panel: Qgis.TaskFlag since 3.36 (and in QGIS 4);
# QgsTask.Flag before.
if hasattr(Qgis, "TaskFlag"):
    TASK_CAN_CANCEL = Qgis.TaskFlag.CanCancel
else:                                                     # QGIS 3.22 – 3.34
    from qgis.core import QgsTask
    TASK_CAN_CANCEL = QgsTask.Flag.CanCancel
