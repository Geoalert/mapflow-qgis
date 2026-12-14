"""Projects: a window to find, pin and switch projects, with what's in each one and who it's shared with."""
from __future__ import annotations

import sys
from typing import Dict, List, Optional

from qgis.PyQt.QtCore import QSize, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QKeySequence
from qgis.PyQt.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QScrollArea,
                                 QShortcut, QSizePolicy, QVBoxLayout, QWidget)

from ..config import Links
from ..core import formatting
from ..core.models import HOME, HOME_DESCRIPTION, Project, Role
from ..core.sorting import DEFAULT_SORT, PROJECT_SORTS, arrange, find
from . import icons
from .theme import stylesheet, tokens
from .widgets import (Callout, ElidedLabel, FocusRing, Pill, SortButton, button, clear_layout, event_pos, label, link,
                      hbox, menu_action, tool)
from ..core.guard import guarded

GAP = 14
MIN_TILE = 250
ROLE_NAMES = {Role.readonly: "Read only", Role.contributor: "Contributor", Role.maintainer: "Maintainer",
              Role.owner: "Owner"}


def _stat(icon_name: str, text: str, ink: str) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(4)
    picture = QLabel()
    picture.setPixmap(icons.pixmap(icon_name, ink, 13))
    row.addWidget(picture)
    row.addWidget(label(text, "meta"))
    return row


class ProjectTile(FocusRing, QFrame):
    """One project: name, description, numbers, sharing; pin and share buttons, and a ⋯ menu for its owner.
    Click to open."""
    clicked = pyqtSignal(str)
    pinToggled = pyqtSignal(str, bool)
    shareRequested = pyqtSignal(str)
    renameRequested = pyqtSignal(str)
    deleteRequested = pyqtSignal(str)

    def __init__(self, project: Project, current: bool, pinned: bool, parent: Optional[QWidget] = None,
                 date: str = "updated"):
        super().__init__(parent)
        self.project = project
        self.setProperty("card", "tile")
        self.setProperty("current", current)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(HOME if project.is_default else f"Project {project.name}")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)   # tiles in a row share its height
        t = tokens()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 10, 12)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        badge = QLabel(self)
        badge.setPixmap(icons.pixmap("home" if project.is_default else "users" if project.shared else "folder",
                                     t["ink"], 16))
        top.addWidget(badge)
        top.addWidget(ElidedLabel(project.title, "title"), 1)
        pin = tool("pin-filled" if pinned else "pin", "Unpin" if pinned else "Pin to the top", "plain", 16)
        if pinned:
            pin.setIcon(icons.icon("pin-filled", t["primary"], 16))
        pin.clicked.connect(guarded(lambda *_: self.pinToggled.emit(project.id, not pinned)))
        self.pin_button = pin
        pin.setVisible(not project.is_default)          # Home always comes first: nothing to pin
        top.addWidget(pin)
        layout.addLayout(top)

        description_text = HOME_DESCRIPTION if project.is_default else \
            (project.description or "").strip() or "No description"
        description = ElidedLabel(" ".join(description_text.split()), "meta")
        description.setTextFormat(Qt.TextFormat.PlainText)
        description.setToolTip(description_text)
        layout.addWidget(description)

        pills_row = QWidget(self)
        pills_row.setFixedHeight(22)                    # kept even when empty, so details line up across tiles
        pills = QHBoxLayout(pills_row)
        pills.setContentsMargins(0, 0, 0, 0)
        pills.setSpacing(6)
        if current:
            pills.addWidget(Pill("Open now", "run"))
        if project.shared:
            people = f" · {project.members + 1} people" if project.members else ""
            pills.addWidget(Pill(f"Shared{people}", "gray"))
        if project.role is not Role.owner:
            pills.addWidget(Pill(ROLE_NAMES.get(project.role, "Member"), "warn" if project.role is Role.readonly
                                 else "gray"))
        pills.addStretch(1)
        layout.addWidget(pills_row)

        stats = QHBoxLayout()
        stats.setSpacing(12)
        stats.addLayout(_stat("check-circle", f"{project.succeeded:,} done", t["ok_fg"]))
        if project.failed:
            stats.addLayout(_stat("x-circle", f"{project.failed:,} failed", t["err_fg"]))
        if project.in_progress:
            stats.addLayout(_stat("refresh", f"{project.in_progress:,} running", t["primary_ink"]))
        stats.addStretch(1)
        layout.addLayout(stats)
        layout.addStretch(1)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        # The date the list runs by: when it was created, unless the list is in the order of the last update
        stamp = project.created if date == "created" else project.updated
        when = formatting.when(stamp) if stamp else ""
        bottom.addWidget(label(f"{'Created' if date == 'created' else 'Updated'} {when}" if when else "", "meta"), 1)
        share = tool("share", "Share this project in Mapflow Web", "plain", 15)
        share.clicked.connect(guarded(lambda *_: self.shareRequested.emit(project.id)))
        self.share_button = share
        bottom.addWidget(share)
        self.more_button = None
        if project.can_edit:
            more = tool("more", "More actions", "plain", 15)
            more.clicked.connect(guarded(lambda *_: self.menu().exec(more.mapToGlobal(more.rect().bottomLeft()))))
            self.more_button = more
            bottom.addWidget(more)
        layout.addLayout(bottom)

    def menu(self) -> QMenu:
        """The actions on this project; they are built by the same rule that shows the button."""
        menu = QMenu(self)
        if self.project.can_edit:
            menu_action(menu, "edit", "Rename…", lambda: self.renameRequested.emit(self.project.id))
            menu_action(menu, "trash", "Delete…", lambda: self.deleteRequested.emit(self.project.id),
                        tokens()["err_fg"])
        return menu

    @guarded
    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event_pos(event)):
            self.clicked.emit(self.project.id)
        super().mouseReleaseEvent(event)

    @guarded
    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self.project.id)
            return
        super().keyPressEvent(event)


class ProjectsDialog(QDialog):
    """Pinned projects first, then all projects (newest first, or the order chosen), searched on the server."""
    queryChanged = pyqtSignal(str)
    sortChanged = pyqtSignal(str)                    # the key of the order chosen (core.sorting)
    moreRequested = pyqtSignal()
    projectChosen = pyqtSignal(str)
    pinToggled = pyqtSignal(str, bool)
    shareRequested = pyqtSignal(str)
    createRequested = pyqtSignal()
    renameRequested = pyqtSignal(str)
    deleteRequested = pyqtSignal(str)

    def __init__(self, links: Links, parent=None):
        super().__init__(parent)
        self.links = links
        self.setObjectName("mfRoot")
        self.setWindowTitle("Mapflow projects")
        if sys.platform == "darwin":
            # macOS keeps a non-modal dialog at the level of the QGIS window, and this one went behind it as soon as
            # it opened. A tool window floats above the QGIS window (and hides while QGIS is in the background).
            self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setStyleSheet(stylesheet())
        self.resize(900, 640)
        self.current_id: Optional[str] = None
        self.pinned_ids: List[str] = []
        self.pinned: Dict[str, Project] = {}
        self.home: Optional[Project] = None          # the default project, shown first as Home, as in Mapflow Web
        self.results: List[Project] = []
        self.total = 0
        self.loading = False
        self.loaded = False                          # a list answered: only then "No projects yet"
        self.failed_text = ""                        # why the last list did not load
        self.query = ""
        self.sort_key = DEFAULT_SORT
        self.tiles: List[ProjectTile] = []
        self._columns = 0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 16)
        outer.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(16)
        head.addWidget(label("Projects", "h1"))
        self.count = label("", "meta")
        head.addWidget(self.count, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        team = link("Team in Mapflow Web", self.links.team)
        team.setIcon(icons.icon("users", tokens()["link"], 14))
        head.addWidget(team)
        share = link("Share project in Mapflow Web", lambda: "")      # opens the current project
        share.clicked.connect(guarded(lambda *_: self.shareRequested.emit(self.current_id or "")))
        head.addWidget(share)
        create = button("New project", "primary")
        create.setIcon(icons.icon("plus", tokens()["primary_text"], 14))
        create.clicked.connect(guarded(lambda *_: self.createRequested.emit()))
        head.addWidget(create)
        outer.addLayout(head)

        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Find a project by name")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", tokens()["text2"], 16), QLineEdit.ActionPosition.LeadingPosition)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(300)
        self._debounce.timeout.connect(guarded(lambda: self.queryChanged.emit(self.search.text().strip())))
        self.search.textChanged.connect(guarded(lambda *_: self._debounce.start()))
        self.sort_button = SortButton(PROJECT_SORTS, DEFAULT_SORT)
        self.sort_button.changed.connect(guarded(self._sort_chosen))
        outer.addLayout(hbox(self.search, self.sort_button))

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("mfScrollBody")
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 4, 8, 8)
        self.body.setSpacing(10)
        self.scroll.setWidget(body)
        outer.addWidget(self.scroll, 1)

        self.note = Callout("info", "")                  # what a project action answered; empty hides it
        self.note.setVisible(False)
        outer.addWidget(self.note)
        foot = QHBoxLayout()
        foot.addWidget(label("Pinned projects stay on top: they are your starred projects in Mapflow Web. "
                             "Sharing and roles are managed there.", "meta", wrap=True), 1)
        close = button("Close", "ghost")
        close.clicked.connect(guarded(lambda *_: self.reject()))
        foot.addWidget(close)
        outer.addLayout(foot)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self.search.setFocus)

    def _sort_chosen(self, key: str) -> None:
        self.sort_key = key
        self.sortChanged.emit(key)

    def set_sort(self, key: str) -> None:
        """Show an order as chosen (the controller keeps it while QGIS runs), without asking for the list."""
        self.sort_key = key
        self.sort_button.set_current(key)

    # ---------- data in ----------

    def set_state(self, current_id: Optional[str], pinned_ids: List[str], home: Optional[Project] = None) -> None:
        self.current_id, self.pinned_ids = current_id, list(pinned_ids)
        if home is not None:
            self.home = home
        self.set_note("info", "")
        self._render()

    def set_loading(self, loading: bool) -> None:
        self.loading = loading
        if loading:
            self.failed_text = ""
            self.set_note("info", "")
        self._render()

    def set_note(self, kind: str, text: str) -> None:
        self.note.set(kind, text)
        self.note.setVisible(bool(text))

    def project_renamed(self, project_id: str, name: str, description: str) -> None:
        """A project was renamed in Mapflow: its tiles, pinned or listed, show the new name and description."""
        for project in [*self.results, *self.pinned.values()]:
            if project.id == project_id:
                project.name, project.description = name, description
        self._render()

    def project_deleted(self, project_id: str) -> None:
        """A project was deleted in Mapflow: its tiles, pinned or listed, leave the window."""
        before = len(self.results)
        self.results = [p for p in self.results if p.id != project_id]
        if len(self.results) < before:
            self.total = max(self.total - 1, len(self.results), 0)
        self.pinned.pop(project_id, None)
        self.pinned_ids = [i for i in self.pinned_ids if i != project_id]
        self._render()

    def set_failed(self, text: str) -> None:
        """The list did not load: it says so, and does not read as "No projects yet"."""
        self.loading, self.failed_text = False, text
        self._render()

    def set_results(self, projects: List[Project], total: int, append: bool = False) -> None:
        self.loading, self.loaded, self.failed_text = False, True, ""
        if append:
            known = {p.id for p in self.results}
            self.results += [p for p in projects if p.id not in known]
        else:
            self.results = list(projects)
        self.total = max(total, len(self.results))
        for project in projects:
            if project.id in self.pinned_ids:
                self.pinned[project.id] = project
        self._render()

    def set_pinned_project(self, project: Project) -> None:
        self.pinned[project.id] = project
        self._render()

    # ---------- rendering ----------

    def _section(self, title: str, projects: List[Project]) -> None:
        self.body.addWidget(label(title, "label"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(GAP)
        grid.setVerticalSpacing(GAP)
        columns = self._column_count()
        for column in range(columns):
            grid.setColumnStretch(column, 1)
        for index, project in enumerate(projects):
            tile = ProjectTile(project, project.id == self.current_id, project.id in self.pinned_ids,
                               date="updated" if find(PROJECT_SORTS, self.sort_key).sort_by == "UPDATED" else "created")
            tile.clicked.connect(self.projectChosen.emit)
            tile.pinToggled.connect(self.pinToggled.emit)
            tile.shareRequested.connect(self.shareRequested.emit)
            tile.renameRequested.connect(self.renameRequested.emit)
            tile.deleteRequested.connect(self.deleteRequested.emit)
            grid.addWidget(tile, index // columns, index % columns)
            self.tiles.append(tile)
        self.body.addLayout(grid)

    def _column_count(self) -> int:
        width = max(MIN_TILE, self.scroll.viewport().width() - 12)
        return max(1, min(3, (width + GAP) // (MIN_TILE + GAP)))

    def _render(self) -> None:
        bar = self.scroll.verticalScrollBar()
        position = bar.value()
        clear_layout(self.body)
        self.tiles = []
        self._columns = self._column_count()
        needle = self.search.text().strip().lower()
        home = self.home or next((p for p in self.results if p.is_default), None)
        pinned = [self.pinned[i] for i in self.pinned_ids if i in self.pinned and not self.pinned[i].is_default
                  and (not needle or needle in self.pinned[i].name.lower())]
        # Pinned ones are all here, not paged: they take the order the server gives the rest
        pinned = arrange(pinned, find(PROJECT_SORTS, self.sort_key), lambda p: p.created, lambda p: p.updated,
                         lambda p: p.name)
        rest = [p for p in self.results if p.id not in self.pinned_ids and not p.is_default]
        if home is not None and (not needle or needle in HOME.lower()):
            self._section(HOME, [home])             # always first, whatever the order: not a project to sort
        if pinned:
            self._section("Pinned", pinned)
        if rest:
            self._section(f"Matching “{self.search.text().strip()}”" if needle else "All projects", rest)
        if self.failed_text and not self.results:
            self.body.addWidget(Callout("warn", f"Projects didn't load: {self.failed_text}"))
        elif (self.loading or not self.loaded) and not self.results:
            self.body.addWidget(label("Loading projects…", "lead"))
        elif not pinned and not rest:
            self.body.addWidget(Callout("info", "No projects match this name." if needle else "No projects yet."))
        if len(self.results) < self.total:
            more = button("Loading…" if self.loading else
                          f"Show more · {len(self.results):,} of {self.total:,}", "outline")
            more.setEnabled(not self.loading)
            more.clicked.connect(guarded(lambda *_: self.moreRequested.emit()))
            self.more_button = more
            self.body.addWidget(more, 0, Qt.AlignmentFlag.AlignHCenter)
        self.body.addStretch(1)
        shown = len(self.results) + len([p for p in pinned if p.id not in {r.id for r in self.results}])
        self.count.setText(f"{self.total:,} projects" if self.total else (f"{shown}" if shown else ""))
        QTimer.singleShot(0, guarded(lambda: bar.setValue(position)))

    @guarded
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._columns and self._column_count() != self._columns:
            self._render()

    @guarded(default=QSize(-1, -1))
    def sizeHint(self) -> QSize:
        return QSize(900, 640)
