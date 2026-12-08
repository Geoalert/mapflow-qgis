"""Move a processing: choose the project it is linked to instead of the open one."""
from __future__ import annotations

from typing import List, Optional

from qgis.PyQt.QtCore import Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from ..core.models import HOME, HOME_DESCRIPTION, Project
from . import icons
from .theme import stylesheet, tokens
from .widgets import Callout, button, label
from ..core.guard import guarded

PROJECT_ID = Qt.ItemDataRole.UserRole


class MoveDialog(QDialog):
    """The user's projects, searched by name on the server, newest first. The open project is left out, and so
    are the projects where the user can't run processings (read only): Mapflow would refuse the move."""
    queryChanged = pyqtSignal(str)

    def __init__(self, processing_name: str, current_project_id: str, parent=None, home: Optional[Project] = None):
        super().__init__(parent)
        self.current_project_id = current_project_id
        self.home = home                        # the default project: offered first as Home, outside any project
        self.projects: List[Project] = []
        self.setObjectName("mfRoot")
        self.setWindowTitle("Move processing")
        self.setStyleSheet(stylesheet())
        self.setMinimumSize(440, 460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(8)
        layout.addWidget(label("Move to another project", "h2"))
        layout.addWidget(label(f"“{processing_name}” leaves this project and joins the one you choose. Its results "
                               "and the layers already on the map stay as they are.", "meta", wrap=True))
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Find a project by name")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", tokens()["text2"], 16), QLineEdit.ActionPosition.LeadingPosition)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(300)
        self._debounce.timeout.connect(guarded(lambda: self.queryChanged.emit(self.search.text().strip())))
        self.search.textChanged.connect(guarded(lambda *_: self._debounce.start()))
        layout.addWidget(self.search)
        self.list = QListWidget(self)
        self.list.itemSelectionChanged.connect(guarded(self._selection))
        self.list.itemDoubleClicked.connect(guarded(lambda *_: self.accept() if self.chosen() else None))
        layout.addWidget(self.list, 1)
        self.note = Callout("info", "Loading projects…")
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = button("Cancel", "ghost")
        cancel.clicked.connect(guarded(lambda *_: self.reject()))
        self.move_button = button("Move", "primary", "folder-move")
        self.move_button.clicked.connect(guarded(lambda *_: self.accept()))
        self.move_button.setEnabled(False)
        self.move_button.setDefault(True)
        buttons.addWidget(cancel)
        buttons.addWidget(self.move_button)
        layout.addLayout(buttons)
        self.search.setFocus()

    def set_projects(self, projects: List[Project], total: int) -> None:
        """One page of the answer: the projects a processing can move to, and a line when more match."""
        query = self.search.text().strip()
        home = self.home or next((p for p in projects if p.is_default), None)
        listed = [p for p in projects if not p.is_default]
        if home is not None and (not query or query.lower() in HOME.lower()):
            listed.insert(0, home)              # Home first, as in Mapflow Web, whatever the search's page holds
        self.projects = [p for p in listed if p.id != self.current_project_id and p.role.can_run]
        self.list.clear()
        for project in self.projects:
            icon = "home" if project.is_default else "users" if project.shared else "folder"
            text = f"{HOME}  ·  no project" if project.is_default else project.title
            item = QListWidgetItem(icons.icon(icon, tokens()["ink"], 16), text)
            item.setData(PROJECT_ID, project.id)
            item.setToolTip(HOME_DESCRIPTION if project.is_default else project.description or project.name)
            self.list.addItem(item)
        if not self.projects:
            self.note.set("info", f"No other project matches “{query}”." if query else
                          "You have no other project to move it to. Create one in the Projects window.")
        elif total > len(projects):
            self.note.set("info", f"The newest {len(projects)} of {total:,} projects. Type a name to find another.")
        else:
            self.note.set("info", "")
        self._selection()

    def set_failed(self, message: str) -> None:
        self.projects = []
        self.list.clear()
        self.note.set("warn", f"Projects didn't load: {message}")
        self._selection()

    def _selection(self) -> None:
        self.move_button.setEnabled(self.chosen() is not None)

    def chosen(self) -> Optional[Project]:
        items = self.list.selectedItems()
        if not items:
            return None
        project_id = items[0].data(PROJECT_ID)
        return next((p for p in self.projects if p.id == project_id), None)
