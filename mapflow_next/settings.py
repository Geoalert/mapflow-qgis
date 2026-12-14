"""Plugin settings in the QGIS profile, under the `mapflow_next/` group. The saved sign-in is kept here too, under
`credentials/` (see `api/auth.py`)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from qgis.PyQt.QtCore import QStandardPaths
from qgis.core import QgsSettings

from .config import SETTINGS_GROUP

# The user ticked "Don't show this again" in the alert that comes before the login of a QGIS tile layer is sent
SKIP_TILE_LOGIN_ALERT = "skip_tile_login_alert"


def default_output_dir() -> Path:
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())
    return Path(documents) / "Mapflow"


class Settings:
    def __init__(self, group: str = SETTINGS_GROUP):
        self._settings = QgsSettings()
        self._prefix = group.rstrip("/") + "/"

    def value(self, key: str, default: Any = None) -> Any:
        return self._settings.value(self._prefix + key, default)

    def flag(self, key: str, default: bool = False) -> bool:
        value = self._settings.value(self._prefix + key, default)
        return value if isinstance(value, bool) else str(value).lower() in ("true", "1", "yes")

    def setValue(self, key: str, value: Any) -> None:
        self._settings.setValue(self._prefix + key, value)

    def remove(self, key: str) -> None:
        self._settings.remove(self._prefix + key)
