"""Wires the services (state) to the dock pages (views) and to QGIS (map, layers, message bar).

The main scenario lives here: model → area → imagery → processing → results.
"""
from __future__ import annotations

import re
from pathlib import Path
import json
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Set, Tuple

from qgis.PyQt.QtCore import QObject, QTimer, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QPixmap
from qgis.PyQt.QtWidgets import QDialog, QFileDialog, QMessageBox
from qgis.core import Qgis, QgsGeometry, QgsLayerTreeLayer, QgsProject, QgsVectorLayer

from . import config
from .api.client import MapflowApi
from .core import filenames, formatting
from .core.draft import MIN_ORDER, WAITING, Coverage, ImageryChoice, Issue, RunDraft, ordered_pair
from .core.failures import USER, project_deleted_text, project_gone_text, search_area_text
from .core.guard import guarded
from .core.tile_layers import TileOffer, match_offer, nearest_zoom
from .core.models import (BEFORE_AFTER_HINT, HOME, BillingType, CatalogImage, CostDetails, Processing,
                          SourceInfo, StorageLimits, UserStatus, compares_before_after, is_linked,
                          offered_models, own_card_models)
from .core.scenarios import Catalogue, recommended_zoom, resolve, scenario_for_model
from .core.sorting import MOSAIC_SORTS, PROCESSING_SORTS, PROJECT_SORTS, find as find_sort
from .core.timeline import neighbour, partner
from .core.wayback import (TILE_URL, AreaDate, WaybackImage, day_text, default_pair, default_single, far_parts,
                           pair_dates, single_date, visible)
from .qgis_bridge import aoi as aoi_tools
from .qgis_bridge import message_bar
from .qgis_bridge.compare import MapCompare
from .qgis_bridge.draw_tool import PolygonDrawTool
from .qgis_bridge.layers import MapLayers, bounds_extent
from .qgis_bridge import rasters, updates
from .qgis_bridge.wayback import part_bboxes, search_point
from .services.imagery import Imagery
from .services.processings import Processings
from .services.results import Results
from .services.wayback import Wayback
from .settings import SKIP_TILE_LOGIN_ALERT
from .services.session import SIGNED_IN, SIGNED_OUT, SIGNING_IN, UPGRADE_REQUIRED, Session
from .ui.dock import IMAGERY, PROCESSINGS, DockContent
from .ui.gallery import GalleryDialog
from .ui import imagery_page as imagery_tabs
from .ui.collection_dialog import CollectionDialog
from .ui.mosaic_picker import MosaicPicker, image_count_text
from .ui.move_dialog import MoveDialog
from .ui.projects_dialog import ProjectsDialog
from .ui.feedback_dialog import FeedbackDialog
from .ui.rename_dialog import RenameDialog
from .ui.run_page import CostView, ImageryRow, SourceGroupView, WaybackDate, WaybackSlot, WaybackView
from .ui.settings_dialog import SettingsDialog
from .ui.tile_login_alert import ask_tile_login
from .ui.split_line import SplitLine
from .ui.wayback_timeline import TimelineDate, TimelineView, WaybackTimeline
from .ui.start_page import plain, scenario_pixmap

VECTOR_FILTER = "Vector files (*.geojson *.json *.gpkg *.shp *.kml *.kmz *.gml);;All files (*)"


SEVERAL_SOURCES_HINT = "Not available yet for a model with several images."
TILE_GROUP = "QGIS tile layers"          # the heading of the tile layers among the imagery rows
PROJECTS_WINDOW_PAGE = 24        # eight rows of three tiles
EXTENT_PROPERTY = "mapflow_next/extent_of"   # on an area layer made from My imagery: the imagery's name
ENLARGED_PROPERTY = "mapflow_next/enlarged_for"     # on an area enlarged to a provider's minimum order: the source
WAYBACK_SETTLE_MS = 400         # the dates over the area are asked for once quick steps between dates end
WAYBACK_SEARCHING = "Finding Esri Wayback images of your area…"
WAYBACK_NONE = "No Esri Wayback images of this area."
WAYBACK_ONE = "Esri Wayback has only one image of this area, and change detection needs two dates."
WAYBACK_WAITING = "Getting the capture date…"


@dataclass
class _WaybackSlot:
    """What the form knows of one image of Esri Wayback in this render."""
    choice: Optional[ImageryChoice] = None
    dates: Optional[List[AreaDate]] = None      # its capture dates over the area, oldest first
    pending: bool = False                       # Run waits for those dates
    failed: bool = False                        # they did not come: the features will have no date
    restored: bool = False                      # the image of Run again


class Controller(QObject):
    def __init__(self, iface, content: DockContent, session: Session, processings: Processings,
                 imagery: Imagery, results: Results, layers: MapLayers, api: MapflowApi, catalogue: Catalogue,
                 settings, parent=None, *, wayback: Wayback):
        super().__init__(parent)
        self.iface, self.content, self.session, self.processings = iface, content, session, processings
        self.imagery, self.results, self.layers, self.api = imagery, results, layers, api
        # The split map: of a change detection result, and of the two dates chosen in the run form
        self.compare = MapCompare(iface.mapCanvas(), SplitLine)
        self.timeline = WaybackTimeline(iface.mapCanvas())
        self._timeline_view: Optional[TimelineView] = None  # what the strip shows; None: nothing to choose there
        self._timeline_hidden = False                       # × on the strip, until the next area or Show timeline
        self.wayback = wayback
        self.wayback_picks: Dict[int, str] = {}         # Esri Wayback: the capture date chosen per slot of the form
        self._wayback_restored: Dict[int, ImageryChoice] = {}   # Run again: the image of each slot, with its date
        self._wayback_aoi = None                        # the area the search point and its parts are for
        self._wayback_point: Optional[Tuple[float, float]] = None
        self._wayback_far: Optional[Tuple[int, int]] = None
        self._wayback_preview: Optional[str] = None     # the preview key of the image the eye put on the map
        self._compare_keys: Optional[Tuple[str, str]] = None    # the previews the run form split the map between
        self._wayback_restored_for: Optional[dict] = None   # the area the image of Run again is for
        self._wayback_slots: List[_WaybackSlot] = []    # what the last render knew of each image
        self._wayback_follow = QTimer(self)             # a preview follows the chosen date after the render
        self._wayback_follow.setSingleShot(True)
        self._wayback_follow.setInterval(0)
        self._wayback_follow.timeout.connect(self._follow_now)
        self._wayback_settle = QTimer(self)             # quick steps between dates: Esri is asked after the last
        self._wayback_settle.setSingleShot(True)
        self._wayback_settle.setInterval(WAYBACK_SETTLE_MS)
        self._wayback_settle.timeout.connect(guarded(lambda: self.refresh_run(keep_name=True)))
        self._wayback_render = QTimer(self)             # Esri answers come one by one: one render for a burst
        self._wayback_render.setSingleShot(True)
        self._wayback_render.setInterval(0)
        self._wayback_render.timeout.connect(guarded(lambda: self.refresh_run(keep_name=True)))
        self.catalogue, self.settings = catalogue, settings
        self.draft = RunDraft()
        self.aoi_layer: Optional[QgsVectorLayer] = None
        self.aoi_selected_only = True
        self._searched_aoi: Optional[dict] = None       # the area (GeoJSON) the search results on the list are for
        self._research_timer = QTimer(self)             # the search follows a change of area once it settles
        self._research_timer.setSingleShot(True)
        self._research_timer.setInterval(600)
        self._research_timer.timeout.connect(self._search_again)
        self.provider_zoom: Dict[str, int] = {}
        self.tile_zoom: Dict[str, int] = {}              # the zoom chosen per QGIS tile layer id (not kept)
        self._watched_tiles: Dict[str, object] = {}      # tile layers whose name is watched, by id
        self.preferred_zoom: Optional[int] = None
        self.chosen_image: Optional[CatalogImage] = None
        self._restored_image: Optional[CatalogImage] = None     # chosen_image when Run again made it (no search data)
        self.server_cost: Optional[int] = None
        self.cost_details: Optional[CostDetails] = None      # the parts of the cost of a model with several sources
        # The zoom chosen per source of a model with several sources, by (source index, row key)
        self.source_zoom: Dict[Tuple[int, str], int] = {}
        self.cost_error = ""
        self.cost_token = 0
        self.starting = False
        self.draw_tool: Optional[PolygonDrawTool] = None
        self.previous_tool = None
        self.gallery: Optional[GalleryDialog] = None
        self.projects_dialog: Optional[ProjectsDialog] = None
        self.uploading: Optional[int] = None         # upload progress in %, None when nothing uploads
        self.mosaic_picker: Optional[MosaicPicker] = None
        self._projects_request = 0
        # The order of the Projects window: newest first when QGIS starts (spec/003 keeps no list order)
        self.project_sort = PROJECT_SORTS[0]
        self._move_request = 0
        self._stopped = False                            # set by `stop`: no entry point opens a window again
        self._area_counter = 0
        self._footprints: Dict[tuple, object] = {}       # My imagery and catalog footprints (QgsGeometry), by source
        self._extent_layers: Dict[tuple, str] = {}       # extent layers made from them: source → layer id
        self._extent_pending = False                     # waiting for image footprints to make the extent
        self._use_pending: Optional[str] = None          # a collection chosen before its image list came
        self._empty_warned: Optional[str] = None         # the empty collection the message bar has named
        self._restoring = 0                              # counts Run again: a late answer for an earlier one is dropped
        self._imagery_to_choose = False                  # Run again left the imagery empty: no default fills it
        self._aoi_layer_id: Optional[str] = None         # aoi_layer's id, for when the layer is already deleted
        self._select_in_picker: Optional[str] = None     # a new collection (id or name) to select once listed
        self._choose_uploaded: Optional[str] = None      # an upload to use as the imagery once it's listed
        self._after_sign_in: Optional[Tuple[str, str]] = None   # a Layers-panel action waiting for sign-in
        self._pictures: Dict[str, bytes] = {}             # catalog picture previews, by image id
        # Tiled previews' 0/0/0 tiles, by URL: the tile, or the result keys waiting while it loads
        self._world_tiles: Dict[str, object] = {}
        self._previous_aoi: Optional[str] = None         # the area layer before the extent replaced it
        self._coverage_for = None
        self._mosaic_render = QTimer(self)        # many collections report their image counts at once
        self._mosaic_render.setSingleShot(True)
        self._mosaic_render.setInterval(150)
        self._mosaic_render.timeout.connect(self._render_mosaics)
        # Collections made in Mapflow Web show up here: asked for again now and then while the panel is open. The
        # timer runs only while signed in: sign-out ends it with the other poll timers.
        self._mosaic_refresh = QTimer(self)
        self._mosaic_refresh.setInterval(config.MOSAICS_REFRESH_MS)
        self._mosaic_refresh.timeout.connect(
            guarded(lambda: self._refresh_mosaics(config.MOSAICS_REFRESH_MS / 1000 - 1, poll=True)))
        self._storage_refresh = QTimer(self)
        self._storage_refresh.setInterval(config.STORAGE_REFRESH_MS)
        self._storage_refresh.timeout.connect(self._poll_storage)
        self.content.imagery.my_data_url = session.config.my_data_url
        self._connect()

    # ---------- wiring ----------

    def _connect(self) -> None:
        c, s, p = self.content, self.session, self.processings
        s.stateChanged.connect(self.on_state)
        s.statusChanged.connect(self.on_status)
        s.labModelsChanged.connect(self.on_lab_models)
        s.projectsChanged.connect(guarded(lambda *_: c.set_project(s.project)))
        s.projectChanged.connect(self.on_project)
        s.error.connect(self.on_session_error)

        c.sign_in.browserRequested.connect(self.sign_in_browser)
        c.sign_in.cancelRequested.connect(guarded(self.session.cancel_sign_in))
        c.sign_in.tokenSubmitted.connect(self.sign_in_token)
        c.sign_in.networkSettingsRequested.connect(
            guarded(lambda: self.iface.showOptionsDialog(self.iface.mainWindow(), "mOptionsPageNetwork")))
        c.projectsRequested.connect(self.open_projects)
        c.settingsRequested.connect(self.open_settings)
        c.signOutRequested.connect(self.sign_out)
        c.upgrade.upgradeRequested.connect(self.open_plugin_manager)
        c.upgrade.signOutRequested.connect(self.sign_out)
        c.tabChanged.connect(self.on_tab)

        c.start.scenarioChosen.connect(self.apply_scenario)
        c.start.galleryRequested.connect(self.open_gallery)
        c.start.customRequested.connect(self.custom_setup)
        c.start.processingsRequested.connect(guarded(lambda: c.go(PROCESSINGS)))
        c.start.processingOpened.connect(guarded(lambda pid: c.go(PROCESSINGS) or c.processings.expand(pid)))

        run = c.run
        run.backRequested.connect(guarded(c.open_start))
        run.changeScenarioRequested.connect(guarded(lambda *_: self.open_gallery("")))
        run.nameEdited.connect(self.on_name)
        run.renameRequested.connect(self.rename_draft)
        run.modelChosen.connect(self.on_model)
        run.optionToggled.connect(self.on_option)
        run.layerChosen.connect(self.on_layer)
        run.areaAction.connect(self.on_area_action)
        run.imageryChosen.connect(self.on_imagery)
        run.zoomChosen.connect(self.on_zoom)
        run.sourceChosen.connect(self.on_source_imagery)
        run.sourceZoomChosen.connect(self.on_source_zoom)
        run.mosaicPickRequested.connect(guarded(lambda *_: self.pick_my_imagery()))
        run.catalogRemoved.connect(self.on_catalog_removed)
        run.previewRequested.connect(self.preview_imagery)
        run.searchImageryRequested.connect(self.open_search)
        run.runRequested.connect(self.run)
        run.waybackDateChosen.connect(self.on_wayback_date)
        run.waybackRetry.connect(guarded(lambda *_: self.wayback.retry()))
        run.waybackAreaRetry.connect(guarded(lambda *_: self.wayback.retry_area_dates()))
        run.waybackCompare.connect(self.compare_wayback)
        run.waybackTimeline.connect(guarded(lambda *_: self._hide_timeline(False)))
        self.timeline.pairChosen.connect(self.on_wayback_pair)
        self.timeline.compareRequested.connect(self.compare_wayback)
        self.timeline.retryRequested.connect(guarded(lambda *_: self.wayback.retry()))
        self.timeline.hideRequested.connect(guarded(lambda *_: self._hide_timeline(True)))
        self.compare.stepped.connect(self.on_wayback_step)
        c.stack.currentChanged.connect(guarded(lambda *_: self.place_timeline()))
        self.wayback.changed.connect(self._render_wayback_later)
        self.wayback.areaDatesChanged.connect(self._render_wayback_later)
        self.compare.closed.connect(self._render_wayback_later)

        page = c.processings
        page.addToMap.connect(self.add_to_map)
        page.zoomTo.connect(self.show_on_map)
        page.saveGeojson.connect(self.save_geojson)
        page.restart.connect(self.restart)
        page.rename.connect(self.rename)
        page.move.connect(self.move_processing)
        page.sortChanged.connect(guarded(lambda key: p.set_sort(find_sort(PROCESSING_SORTS, key))))
        page.duplicate.connect(self.duplicate)
        page.delete.connect(self.delete)
        page.openWeb.connect(self.open_in_web)
        page.plannedOpened.connect(self.open_planned)
        page.rate.connect(self.rate)
        page.openWebApp.connect(guarded(lambda: QDesktopServices.openUrl(QUrl(self.session.config.web_url))))
        page.downloadAoi.connect(self.download_aoi)
        page.startRequested.connect(guarded(c.open_start))
        page.refreshRequested.connect(guarded(lambda: p.refresh_shown(USER) or page.set_refreshing(False)))
        p.refreshed.connect(guarded(lambda: page.set_refreshing(False)))
        p.rated.connect(self.on_rated)
        page.moreRequested.connect(guarded(p.load_more))
        page.searchChanged.connect(guarded(p.set_terms))

        imagery_page = c.imagery
        imagery_page.searchRequested.connect(self.search)
        imagery_page.typesChanged.connect(self.filter_search_types)
        imagery_page.useImage.connect(self.use_image)
        imagery_page.showImage.connect(self.show_image)
        imagery_page.useMosaic.connect(self.use_mosaic)
        imagery_page.showMosaic.connect(self.show_mosaic)
        imagery_page.moreMosaics.connect(guarded(lambda: self.imagery.load_more_view() if self.imagery.viewing
                                                 else self.imagery.load_more_mosaics()))
        imagery_page.mosaicQueryChanged.connect(guarded(lambda query: self._mosaic_view(query=query)))
        imagery_page.mosaicSortChanged.connect(
            guarded(lambda key: self._mosaic_view(sort=find_sort(MOSAIC_SORTS, key))))
        imagery_page.uploadRequested.connect(guarded(lambda *_: self.upload()))
        imagery_page.layerUploadRequested.connect(self.upload_layers)
        imagery_page.geotiff_layers = lambda: [(layer.id(), layer.name()) for layer in rasters.geotiff_layers()]
        imagery_page.parse_drop = rasters.dropped_geotiffs
        imagery_page.drop.dropped.connect(self.upload_dropped)
        imagery_page.tabs.changed.connect(guarded(lambda index: index == imagery_tabs.MINE and self._refresh_mosaics()))
        imagery_page.areaAction.connect(self.on_area_action)
        imagery_page.layerChosen.connect(self.on_layer)
        imagery_page.clearRequested.connect(self.clear_search)
        imagery_page.moreResults.connect(self.more_results)

        p.changed.connect(self.on_processings)
        p.foundChanged.connect(guarded(lambda *_: self.render_processings()))
        p.plannedChanged.connect(guarded(lambda *_: self.render_processings()))
        p.started.connect(self.on_started)
        p.startFailed.connect(self.on_start_failed)
        p.finished.connect(self.on_finished)
        p.failed.connect(self.on_failed)
        p.costReady.connect(self.on_cost)
        p.costDetailsReady.connect(self.on_cost_details)
        p.actionFailed.connect(guarded(lambda text: self.notify(text, Qgis.MessageLevel.Warning)))
        p.listFailed.connect(guarded(lambda text: self.notify(text, Qgis.MessageLevel.Warning)))
        p.projectGone.connect(self.on_project_gone)

        self.imagery.searchDone.connect(self.on_search_done)
        self.imagery.moreDone.connect(self.on_more_results)
        self.imagery.searchFailed.connect(self.on_search_failed)
        self.imagery.mosaicsChanged.connect(self.on_mosaics)
        self.imagery.mosaicsFailed.connect(self.on_mosaics_failed)
        self.imagery.imagesFailed.connect(self.on_images_failed)
        self.imagery.limitsChanged.connect(guarded(self._show_storage_limits))
        self.imagery.limitsFailed.connect(self.on_limits_failed)
        self.imagery.notice.connect(guarded(lambda text: self.notify(text, Qgis.MessageLevel.Warning)))
        self.imagery.mosaicSearchChanged.connect(
            guarded(lambda query, found: self.mosaic_picker is not None and self.mosaic_picker.set_found(
                query, found, self.imagery.found_total, self.imagery.found_loading,
                failed=self.imagery.found_failed)))
        self.imagery.mosaicImagesChanged.connect(self.on_mosaic_images)
        self.imagery.mosaicViewChanged.connect(guarded(lambda: self._mosaic_render.start()))
        self.imagery.uploadProgress.connect(self._upload_progress)
        self.imagery.on_duplicate = lambda file, collection: self._ask_duplicate([file], collection)
        self.imagery.uploadDone.connect(guarded(lambda name: (
            self._upload_progress(None),
            c.imagery.set_upload(None, f"“{name}” is uploaded and ready to use.", "info"),
            self.mosaic_picker and self.mosaic_picker.set_upload(None, f"Uploaded to “{name}”.", "info"),
            self.notify(f"“{name}” is uploaded to My imagery.", Qgis.MessageLevel.Success))))
        self.imagery.uploadFailed.connect(guarded(lambda text: (
            setattr(self, "_choose_uploaded", None),
            self._upload_progress(None), c.imagery.set_upload(None, text, "error"),
            self.mosaic_picker and self.mosaic_picker.set_upload(None, text, "error"),
            self.notify(text, Qgis.MessageLevel.Warning))))

        self.results.loaded.connect(self.on_results_loaded)
        self.results.failed.connect(self.on_results_failed)
        self.results.busy.connect(guarded(lambda *_: self.render_processings()))

        project = QgsProject.instance()
        project.layersAdded.connect(self.on_layers_changed)
        project.layersRemoved.connect(self.on_layers_removed)
        project.cleared.connect(self._project_cleared)

    def stop(self) -> None:
        """Unload: stop the timers, abort the request of the Projects window, let go of QGIS's project signals, end
        drawing, and close and delete the scenario gallery, the Projects window and the My imagery window, which
        are children of the main window and outlive the dock. Emits nothing."""
        self._stopped = True
        self._mosaic_render.stop()
        self._mosaic_refresh.stop()
        self._storage_refresh.stop()
        # Closing the split map below emits `closed`: nothing may start this timer again
        for signal in (self.compare.closed, self.wayback.changed, self.wayback.areaDatesChanged):
            try:
                signal.disconnect(self._render_wayback_later)
            except TypeError:
                pass
        self._wayback_render.stop()
        self._wayback_follow.stop()
        self._wayback_settle.stop()
        self.timeline.stop()
        if self._projects_request:
            self.api.abort(self._projects_request)
            self._projects_request = 0
        project = QgsProject.instance()
        for signal, slot in ((project.layersAdded, self.on_layers_changed),
                             (project.layersRemoved, self.on_layers_removed),
                             (project.cleared, self._project_cleared)):
            try:
                signal.disconnect(slot)
            except TypeError:
                pass
        self._watch_layer(None)
        self._unwatch_tile_layers()
        self.stop_drawing()
        self.compare.stop()
        for name in ("gallery", "projects_dialog", "mosaic_picker"):
            window = getattr(self, name)
            setattr(self, name, None)               # a late callback finds no window
            if window is not None:
                window.close()
                window.deleteLater()                # it goes on the next turn of the event loop
                self._stop_timers(window)
        self._stop_timers(self.content)             # the dock goes the same way, its timers too

    @staticmethod
    def _stop_timers(widget) -> None:
        for timer in widget.findChildren(QTimer):
            timer.stop()

    def notify(self, text: str, level=Qgis.MessageLevel.Info, action: Optional[tuple] = None,
               duration: int = 6) -> None:
        message_bar.push(self.iface, text, level, action, duration)

    # ---------- session ----------

    @guarded
    def sign_in_browser(self) -> None:
        self.content.sign_in.clear()
        self.session.sign_in_browser()

    @guarded
    def sign_in_token(self, token: str) -> None:
        self.content.sign_in.show_error("")
        self.session.sign_in_token(token)

    @guarded
    def open_plugin_manager(self) -> None:
        updates.open_upgrades()

    @guarded
    def sign_out(self) -> None:
        self.processings.stop()
        self.session.sign_out()
        self.notify("You're signed out of Mapflow.", Qgis.MessageLevel.Info, duration=4)

    @guarded
    def on_state(self, state: str) -> None:
        sign_in = self.content.sign_in
        if state == SIGNING_IN:
            # The browser path waits for the person; a token or a saved sign-in is a quick check
            sign_in.set_busy(True, waiting_browser=self.session.browser.active)
        elif state == SIGNED_OUT:
            sign_in.set_busy(False)
            self._mosaic_refresh.stop()
            self._storage_refresh.stop()
            self.processings.stop()
            self.processings.set_project(None)
            # Sign-out aborts requests in flight, and aborted requests report nothing back
            self.results.reset()
            self.content.imagery.set_searching(False)
            self.content.imagery.set_upload(None)
            self.uploading = None
            # …nor do a start or an upload in flight: their busy flags would stay up after signing back in
            self.starting = False
            self.imagery.reset_busy()
            self._show_storage_limits()
            self.imagery.forget_mosaics()
            search = self.content.imagery.mosaic_search      # the next account starts with its full list
            search.blockSignals(True)
            search.clear()
            search.blockSignals(False)
            self.content.imagery.stop_search_timer()        # a pause in typing must not search for nobody
            # The next account has its own custom models: the cards of this one leave the gallery
            if self.catalogue.set_account_models([]) and self.gallery is not None:
                self.gallery.reload()
            self._choose_uploaded = self._use_pending = None
            self._extent_pending = False
            self._restoring += 1
            for dialog in (self.projects_dialog, self.mosaic_picker):
                if dialog is not None:
                    dialog.close()
            self.content.show_signed_out()
        elif state == UPGRADE_REQUIRED:
            sign_in.set_busy(False)
            self.content.show_upgrade(self.session.expected_version, self.session.own_version)
        elif state == SIGNED_IN:
            sign_in.set_busy(False)
            sign_in.clear()
            if not self._mosaic_refresh.isActive():
                self._mosaic_refresh.start()
            if not self._storage_refresh.isActive():
                self._storage_refresh.start()
            self.content.set_account(self.session.email)
            self.content.set_project(self.session.project)
            self.content.show_signed_in()
            self.imagery.load_mosaics()
            pending, self._after_sign_in = self._after_sign_in, None
            if pending:
                {"aoi": self.use_layer_as_aoi, "imagery": self.use_layer_as_imagery}[pending[0]](pending[1])

    @guarded
    def on_session_error(self, text: str) -> None:
        if self.session.state != SIGNED_IN:
            self.content.sign_in.show_error(text, open_token=self.session.method == "token")
        else:
            self.notify(text, Qgis.MessageLevel.Warning)

    @guarded
    def on_status(self, status: UserStatus) -> None:
        if status.billing is BillingType.credits:
            self.content.set_credits(f"{status.remaining_credits:,}",
                                     f"{status.remaining_credits:,} credits. Top up in Mapflow Web")
        elif status.billing is BillingType.area:
            self.content.set_credits(formatting.km2(status.remaining_area_km2),
                                     f"{formatting.km2(status.remaining_area_km2)} left on your plan")
        else:
            self.content.set_credits("", "")
        self.content.processings.provider_names = {p.name: p.display_name for p in status.data_providers}
        if self.draft.imagery is None:
            if not self._imagery_to_choose:             # after "Run again" the user chooses: no default fills it in
                self._choose_default_imagery()
        elif self.draft.imagery.kind == "provider":
            # providers may have been updated: re-attach the fresh object
            provider = next((p for p in status.data_providers if p.name == self.draft.imagery.provider.name), None)
            if provider:
                self.draft.imagery = ImageryChoice.from_provider(provider, self.draft.imagery.zoom)
        self._account_models_changed(status)
        self.refresh_run()

    @guarded
    def on_project(self, project) -> None:
        self.content.set_project(project)
        changed = not (self.processings.project and self.processings.project.id == project.id)
        self.processings.set_project(project)
        if changed:
            self.content.processings.clear_search()         # the new project starts with the full list
        if self.draft.model and not self._model(project, self.draft.model.id):
            self.draft.model, self.draft.options = None, set()
        if self.draft.scenario_id and not self.draft.model:
            scenario = self.catalogue.get(self.draft.scenario_id)
            if scenario:
                resolution = resolve(scenario, self._models(project))
                self.draft.model, self.draft.options = resolution.model, set(resolution.options)
        self.content.processings.can_manage = project.role.can_manage
        self.content.processings.can_run = project.role.can_run
        self.refresh_run()

    @guarded
    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self.session.email, self.session.config.server,
                                self.session.config.links, self.iface.mainWindow())
        if dialog.exec() and dialog.signed_out:
            self.sign_out()

    # ---------- projects ----------

    def _pinned_key(self) -> str:
        return f"pinned_projects/{self.session.config.env}/{self.session.email or 'anyone'}"

    def pinned_projects(self) -> List[str]:
        try:
            value = json.loads(self.settings.value(self._pinned_key(), "[]") or "[]")
        except (TypeError, ValueError):
            return []
        return [str(v) for v in value] if isinstance(value, list) else []

    @guarded
    def open_projects(self) -> None:
        if self._stopped:
            return
        if self.projects_dialog is None:
            dialog = ProjectsDialog(self.session.config.links, self.iface.mainWindow())
            dialog.queryChanged.connect(self._query_projects)
            dialog.moreRequested.connect(self._more_projects)
            dialog.sortChanged.connect(self._sort_projects)
            dialog.projectChosen.connect(self._choose_project)
            dialog.pinToggled.connect(self._pin_project)
            dialog.shareRequested.connect(self._share_project)
            dialog.createRequested.connect(self.create_project)
            dialog.renameRequested.connect(self.rename_project)
            dialog.deleteRequested.connect(self.delete_project)
            self.projects_dialog = dialog
        dialog = self.projects_dialog
        dialog.search.blockSignals(True)
        dialog.search.clear()
        dialog.search.blockSignals(False)
        dialog.query = ""
        dialog.set_sort(self.project_sort.key)
        dialog.set_state(self.session.project.id if self.session.project else None, self.pinned_projects(),
                         self.session.default_project)
        self._query_projects("")
        told = []                       # the pins and the starred list fail together: one line

        def pins_failed(error) -> None:
            if not told and error.kind != "auth":
                told.append(True)
                self.notify(f"Pinned projects didn't load: {error.message}", Qgis.MessageLevel.Warning)

        for project_id in self.pinned_projects():
            self.api.project(project_id, self.session.email, self._pinned_loaded, pins_failed)
        self.api.starred_projects(self.session.email, self._starred_loaded, pins_failed)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _pinned_loaded(self, project) -> None:
        if project.starred is False:                  # unpinned in Mapflow Web since
            self._set_pins([i for i in self.pinned_projects() if i != project.id])
            return
        if self.projects_dialog is not None:
            self.projects_dialog.set_pinned_project(project)

    def _starred_loaded(self, projects) -> None:
        """Pins follow the account: what is starred in Mapflow Web is pinned here, and the other way round."""
        ids = [p.id for p in projects]
        self._set_pins(ids)
        if self.projects_dialog is not None:
            for project in projects:
                self.projects_dialog.set_pinned_project(project)

    def _set_pins(self, ids: List[str]) -> None:
        self.settings.setValue(self._pinned_key(), json.dumps(ids))
        dialog = self.projects_dialog
        if dialog is not None:
            for project_id in list(dialog.pinned):
                if project_id not in ids:
                    dialog.pinned.pop(project_id, None)
            dialog.set_state(dialog.current_id, ids)

    @guarded
    def _query_projects(self, query: str, offset: int = 0) -> None:
        dialog = self.projects_dialog
        if dialog is None:
            return
        dialog.query = query
        if self._projects_request:
            self.api.abort(self._projects_request)
        dialog.set_loading(True)

        def done(projects, total, q=query, append=offset > 0):
            self._projects_request = 0
            pins = self.pinned_projects()
            synced = [i for i in pins if not any(p.id == i and p.starred is False for p in projects)]
            synced += [p.id for p in projects if p.starred and p.id not in synced]
            if synced != pins:                        # starred or unstarred in Mapflow Web
                self._set_pins(synced)
            if self.projects_dialog is not None and self.projects_dialog.query == q:
                self.projects_dialog.set_results(projects, total, append=append)

        def failed(error):
            self._projects_request = 0
            if self.projects_dialog is not None:
                self.projects_dialog.set_failed(error.message)
            self.notify(f"Projects didn't load: {error.message}", Qgis.MessageLevel.Warning)

        self._projects_request = self.api.projects_page(self.session.email, done, failed, query=query, offset=offset,
                                                        limit=PROJECTS_WINDOW_PAGE, sort=self.project_sort)

    @guarded
    def _sort_projects(self, key: str) -> None:
        """Another order: the list is asked again from its first page, with the name search that is on."""
        self.project_sort = find_sort(PROJECT_SORTS, key)
        dialog = self.projects_dialog
        if dialog is not None:
            dialog.set_sort(self.project_sort.key)
            self._query_projects(dialog.query)

    @guarded
    def _more_projects(self) -> None:
        dialog = self.projects_dialog
        if dialog is not None:
            self._query_projects(dialog.query, offset=len(dialog.results))

    @guarded
    def _share_project(self, project_id: str) -> None:
        """Sharing and roles are managed in Mapflow Web: open the project there."""
        web = self.session.config.web_url
        projects = self.session.config.links.projects
        QDesktopServices.openUrl(QUrl(f"{web}/projects/{project_id}" if project_id else projects))

    @guarded
    def create_project(self) -> None:
        """A new project, made current at once: the next processing runs in it."""
        dialog = RenameDialog("", "", self.projects_dialog or self.iface.mainWindow(), title="New project",
                              action="Create", what="project")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, description = dialog.values()

        def created(project):
            if not project.id:
                self.notify("Mapflow didn't create the project. Try again.", Qgis.MessageLevel.Warning)
                return
            self.notify(f"Project “{project.name}” is created and open.", Qgis.MessageLevel.Success)
            if self.projects_dialog is not None:
                self.projects_dialog.accept()
            self.session.select_project(project.id, fallback=project)      # with its models, as listed

        self.api.create_project(name, description, self.session.email, created,
                                lambda error: self.notify(f"The project wasn't created: {error.message}",
                                                          Qgis.MessageLevel.Warning))

    def _known_project(self, project_id: str):
        """The project with this id, as the projects window or the session holds it."""
        dialog = self.projects_dialog
        held = [*(dialog.results if dialog else []), *(dialog.pinned.values() if dialog else []), self.session.project]
        return next((p for p in held if p is not None and p.id == project_id), None)

    @guarded
    def rename_project(self, project_id: str) -> None:
        """The name and description of a project, saved with PUT /projects/{id}. The list is not asked again:
        the tiles and the dock header take the new values, so the order and a name filter apply at the next
        query."""
        project = self._known_project(project_id)
        if project is None or not project.can_edit:         # the role changed under a menu that was already open
            return
        dialog = RenameDialog(project.name, project.description, self.projects_dialog or self.iface.mainWindow(),
                              title="Rename project", action="Save", what="project")
        if not dialog.exec():
            return
        name, description = dialog.values()
        old = project.name
        if not name or (name, description) == (old, project.description):
            return

        def done(old_name: str) -> None:
            if self.projects_dialog is not None:
                self.projects_dialog.project_renamed(project_id, name, description)
            if self.session.project is not None and self.session.project.id == project_id:
                self.content.set_project(self.session.project)
                self.render_processings()                   # the Start tab names the project too
            self.notify(f"Project “{old_name}” is renamed to “{name}”.", Qgis.MessageLevel.Success)

        def failed(message: str) -> None:
            text = f"Couldn't rename “{old}”: {message}"
            self.notify(text, Qgis.MessageLevel.Warning)
            if self.projects_dialog is not None:
                self.projects_dialog.set_note("warn", text)

        self.session.rename_project(project_id, name, description, done, failed)

    @guarded
    def delete_project(self, project_id: str) -> None:
        """“Delete…” in a project's ⋯ menu: after a confirmation, DELETE /projects/{id}. The project leaves the
        list and the pins only when Mapflow has deleted it. If it is the open project, the default one opens.
        Results already on the map stay."""
        project = self._known_project(project_id)
        if project is None or not project.can_edit:         # the role changed under a menu that was already open
            return
        name = project.name
        if not self._confirm_delete(
                "Delete project", f"Delete “{name}”?",
                "The processings of this project are deleted with it, and so are its other resources in Mapflow. "
                "Results already on the map stay. This can't be undone.", parent=self.projects_dialog):
            return

        def done(opened: Optional[bool]) -> None:
            dialog = self.projects_dialog
            if dialog is not None:
                dialog.current_id = self.session.project.id if self.session.project else None
            self._set_pins([i for i in self.pinned_projects() if i != project_id])
            if dialog is not None:
                dialog.project_deleted(project_id)
            level = Qgis.MessageLevel.Warning if opened is False else Qgis.MessageLevel.Success
            self.notify(project_deleted_text(name, opened), level)

        def failed(message: str) -> None:
            text = f"Couldn't delete “{name}”: {message}"
            self.notify(text, Qgis.MessageLevel.Warning)
            if self.projects_dialog is not None:
                self.projects_dialog.set_note("warn", text)

        self.session.delete_project(project_id, done, failed)

    @guarded
    def _choose_project(self, project_id: str) -> None:
        if self.projects_dialog is not None:
            self.projects_dialog.accept()
        if not self.session.project or project_id != self.session.project.id:
            self.session.select_project(project_id)

    @guarded
    def _pin_project(self, project_id: str, pinned: bool) -> None:
        """Pin at once, then star it in Mapflow, so Mapflow Web shows it starred. If Mapflow refuses, the
        pin stays on this computer only."""
        ids = [i for i in self.pinned_projects() if i != project_id]
        if pinned:
            ids.insert(0, project_id)
        dialog = self.projects_dialog
        if dialog is not None:
            known = next((p for p in dialog.results if p.id == project_id), None)
            if pinned and known is not None:
                dialog.pinned[project_id] = known
        self._set_pins(ids)

        def failed(error) -> None:
            self.notify(f"{'Pinned' if pinned else 'Unpinned'} on this computer only: Mapflow didn't save it "
                        f"({error.message}).", Qgis.MessageLevel.Warning)

        self.api.star_project(project_id, pinned, lambda _answer: None, failed)

    def _refresh_mosaics(self, max_age: float = 5.0, poll: bool = False) -> None:
        """`poll`: the timer asks (its failures are counted); a tab or a picker opening is a one-off load."""
        if self.session.state == "signed_in" and self.content.isVisible():
            self.imagery.refresh_mosaics(max_age, poll)
            if not poll:
                self.imagery.refresh_limits(max_age)

    @guarded
    def _poll_storage(self) -> None:
        page = self.content.imagery
        if self.session.state == SIGNED_IN and page.isVisible() and page.current_tab() == imagery_tabs.MINE:
            self.imagery.refresh_limits(retain_on_failure=True)

    @guarded
    def on_tab(self, tab: int) -> None:
        if tab == IMAGERY:
            self.render_imagery_area()
            if self.content.imagery.current_tab() == imagery_tabs.MINE:
                self._refresh_mosaics()
        if tab == PROCESSINGS:
            self.processings.refresh_shown(USER)    # the user opened the tab and waits for the list

    # ---------- scenarios ----------

    def _mosaic_view(self, query=None, sort=None) -> None:
        """My imagery's Find by name and Sort. Signed out, the order is kept for the next sign-in and nothing is
        asked of Mapflow."""
        if self.session.state == SIGNED_IN:
            self.imagery.set_view(query=query, sort=sort)
        elif sort is not None:
            self.imagery.view_sort = sort

    def _models(self, project) -> list:
        """The models the run form offers: the project's, then every other model of /user/status (any kind) that
        the project doesn't list, as Mapflow Web does. Custom models are connected to the account, not to one
        project."""
        return offered_models(project.models if project else [], self.session.status, self.session.lab_models)

    def _model(self, project, model_id: str):
        return next((m for m in self._models(project) if m.id == model_id), None)

    def _account_models_changed(self, status: Optional[UserStatus]) -> None:
        """The custom models of the account and the lab models are cards in the gallery's "Custom models"
        section."""
        if self.catalogue.set_account_models(own_card_models(status, self.session.lab_models)) \
                and self.gallery is not None:
            self.gallery.reload()

    @guarded
    def on_lab_models(self, _models: list) -> None:
        """GET /models/lab answered (or a sign-out emptied it): their cards, and the run form's list of models."""
        self._account_models_changed(self.session.status)
        if self.session.project is not None:
            self.refresh_run()

    @guarded
    def apply_scenario(self, scenario_id: str) -> None:
        scenario = self.catalogue.get(scenario_id)
        if scenario is None:
            return
        self._imagery_to_choose = False
        if self.gallery:
            self.gallery.hide()
        if scenario.imagery_hint == "search":
            self.open_search()
            self.notify(scenario.apply.get("hint", ""), Qgis.MessageLevel.Info)
            return
        self.draft.scenario_id = scenario.id
        self.draft.name, self.draft.name_edited, self.draft.description = "", False, ""   # a fresh name
        project = self.session.project
        resolution = resolve(scenario, self._models(project))
        if scenario.sets_model:
            self.draft.model, self.draft.options = resolution.model, set(resolution.options)
            if resolution.model is None and project:
                self.notify(f"This project has no “{plain(scenario.model_label)}” model. Pick another model "
                            "or add it to the project in Mapflow Web.", Qgis.MessageLevel.Warning)
            elif resolution.missing_options:
                self.notify(f"The option “{', '.join(resolution.missing_options)}” isn't available for this model "
                            "in your project.", Qgis.MessageLevel.Warning)
        self.preferred_zoom = recommended_zoom(scenario)
        if scenario.imagery_hint == "my_imagery":
            if self.imagery.mosaics:
                mosaic = self.imagery.mosaics[0]
                self.draft.imagery = ImageryChoice.from_mosaic(mosaic.id, mosaic.name)
                if self.draft.aoi is None:
                    self.use_imagery_extent()
            else:
                self.notify(scenario.apply.get("hint", ""), Qgis.MessageLevel.Info)
        elif self.draft.imagery and self.draft.imagery.kind == "provider":
            provider = self.draft.imagery.provider
            self.provider_zoom.clear()          # a new scenario starts from its recommended zoom
            self.draft.imagery = ImageryChoice.from_provider(provider, self.preferred_zoom)
        elif self.draft.imagery is None:
            self._choose_default_imagery()
        self._adopt_active_layer()
        self.content.open_run()
        self.refresh_run()

    @guarded
    def custom_setup(self) -> None:
        self.draft.scenario_id = None
        self.draft.name, self.draft.name_edited, self.draft.description = "", False, ""
        self.preferred_zoom = recommended_zoom(None)
        self._adopt_active_layer()
        self.content.open_run()
        self.refresh_run()

    @guarded
    def open_gallery(self, query: str = "") -> None:
        if self._stopped:
            return
        if self.gallery is None:
            self.gallery = GalleryDialog(self.catalogue, self.session.config.links, self.iface.mainWindow())
            self.gallery.scenarioChosen.connect(self.apply_scenario)
        self.gallery.set_query(query or "")
        self.gallery.show()
        self.gallery.raise_()
        self.gallery.activateWindow()

    def _adopt_active_layer(self) -> None:
        """If no area is set yet, the polygon layer the user is working on is the likely one."""
        if self.draft.aoi is None:
            layer = self.iface.activeLayer()
            if aoi_tools.is_polygon_layer(layer):
                self.set_aoi_layer(layer)

    # ---------- run form: model ----------

    @guarded
    def on_name(self, text: str) -> None:
        self.draft.name, self.draft.name_edited = text, bool(text.strip())
        self.refresh_run(keep_name=True)

    @guarded
    def rename_draft(self) -> None:
        """The pencil by the name: the same dialog as renaming a processing, for the one about to run."""
        dialog = RenameDialog(self.draft.effective_name(), self.draft.description, self.iface.mainWindow(),
                              title="Name this processing")
        if dialog.exec():
            name, description = dialog.values()
            if name:
                self.draft.name, self.draft.name_edited = name, name != self.draft.default_name()
            self.draft.description = description
            self.content.run.set_name(self.draft.effective_name(), self.draft.description, force=True)
            self.refresh_run(keep_name=True)

    @guarded
    def on_model(self, model_id: str) -> None:
        model = self._model(self.session.project, model_id)
        if model is None:
            return
        pair = self.draft.change_detection
        self.draft.model = model
        if pair != self.draft.change_detection:
            # One date and two dates are different choices: the date of one is not the older of a pair
            self.wayback_picks.clear()
            self._wayback_restored.clear()
        self.draft.fit_sources()        # source 0 stays when the new model takes it; the other sources go
        self.draft.options = set()
        scenario = self.catalogue.get(self.draft.scenario_id)
        if scenario:
            resolution = resolve(scenario, [model])
            if resolution.model is None:
                self.draft.scenario_id = None
            else:
                self.draft.options = set(resolution.options)
        if not self.draft.scenario_id:
            match = scenario_for_model(self.catalogue, model, [])
            self.draft.scenario_id = match.id if match else None
        self.refresh_run()

    @guarded
    def on_option(self, name: str, enabled: bool) -> None:
        (self.draft.options.add if enabled else self.draft.options.discard)(name)
        self.refresh_run()

    # ---------- run form: area ----------

    @guarded
    def on_layer(self, layer_id: str) -> None:
        """An area layer chosen on the run form or on the catalog search: both share the area."""
        layer = QgsProject.instance().mapLayer(layer_id)
        if aoi_tools.is_polygon_layer(layer):
            # The active layer too: QGIS's own Select Features tool then selects the area's polygons
            self.iface.setActiveLayer(layer)
            self.set_aoi_layer(layer)
            self.refresh_run()
            self.render_imagery_area()

    @guarded
    def on_area_action(self, action: str) -> None:
        canvas = self.iface.mapCanvas()
        if action == "draw":
            if self.draw_tool and canvas.mapTool() is self.draw_tool:
                self.stop_drawing()
            else:
                self.start_drawing()
        elif action == "selected":
            # A tool, not an option: QGIS's Select Features tool on the polygon layer, and the area follows
            # the selection (all of the layer's polygons while none is selected)
            layer = self.iface.activeLayer()
            if not aoi_tools.is_polygon_layer(layer):
                layer = self.aoi_layer if aoi_tools.is_polygon_layer(self.aoi_layer) else None
            if layer is None:
                self.notify("Choose a polygon layer in Area (or make one active in the Layers panel), then "
                            "select its polygons on the map.", Qgis.MessageLevel.Info)
                return
            self.iface.setActiveLayer(layer)
            select = getattr(self.iface, "actionSelect", None)
            if callable(select):
                select().trigger()
            self.set_aoi_layer(layer, selected_only=True)
            if not layer.selectedFeatureCount():
                self.notify(f"Click polygons of “{layer.name()}” on the map to select them (Shift adds more). "
                            "The area follows the selection.", Qgis.MessageLevel.Info, duration=8)
        elif action == "extent":
            geometry = QgsGeometry.fromRect(canvas.extent())
            self._area_counter += 1
            layer = aoi_tools.memory_layer(geometry, canvas.mapSettings().destinationCrs(),
                                           f"Mapflow area {self._area_counter} (map view)")
            self.layers.add(layer)
            self.set_aoi_layer(layer)
        elif action == "file":
            path, _ = QFileDialog.getOpenFileName(self.content, "Open an area of interest", "", VECTOR_FILTER)
            if not path:
                return
            layer = QgsVectorLayer(path, Path(path).stem, "ogr")
            if not aoi_tools.is_polygon_layer(layer):
                self.notify("That file has no polygons. Choose a file with area polygons.", Qgis.MessageLevel.Warning)
                return
            layer.loadNamedStyle(str(config.RESOURCES / "styles" / "aoi.qml"))
            self.layers.add(layer)
            self.set_aoi_layer(layer)
        elif action == "imagery_extent":
            self.use_imagery_extent()
            return
        elif action == "enlarge":
            self.enlarge_area()
        elif action == "edit_outline":
            self.edit_outline()
            return
        elif action == "previous":
            layer = QgsProject.instance().mapLayer(self._previous_aoi or "")
            if aoi_tools.is_polygon_layer(layer):
                self.set_aoi_layer(layer)
        self.refresh_run()
        self.render_imagery_area()

    def start_drawing(self) -> None:
        canvas = self.iface.mapCanvas()
        self.previous_tool = canvas.mapTool()
        self.draw_tool = PolygonDrawTool(canvas)
        self.draw_tool.finished.connect(self.on_drawn)
        self.draw_tool.cancelled.connect(self.stop_drawing)
        canvas.setMapTool(self.draw_tool)
        canvas.setFocus()
        self.content.run.set_drawing(True)
        self.content.imagery.set_drawing(True)
        self.notify("Click the corners of your area. Double-click or right-click to finish, Esc to cancel.",
                    Qgis.MessageLevel.Info, duration=8)

    @guarded
    def stop_drawing(self) -> None:
        canvas = self.iface.mapCanvas() if self.iface else None
        if canvas and self.draw_tool and canvas.mapTool() is self.draw_tool:
            canvas.unsetMapTool(self.draw_tool)
            if self.previous_tool:
                canvas.setMapTool(self.previous_tool)
        self.content.run.set_drawing(False)
        self.content.imagery.set_drawing(False)

    @guarded
    def on_drawn(self, geometry: QgsGeometry) -> None:
        self.stop_drawing()
        canvas = self.iface.mapCanvas()
        self._area_counter += 1
        layer = aoi_tools.memory_layer(geometry, canvas.mapSettings().destinationCrs(),
                                       f"Mapflow area {self._area_counter}")
        self.layers.add(layer)
        self.set_aoi_layer(layer)
        self.refresh_run()
        self.render_imagery_area()                  # drawn from the catalog search too
        self.render_imagery_area()

    def set_aoi_layer(self, layer: Optional[QgsVectorLayer], selected_only: bool = True) -> None:
        self._watch_layer(layer)
        self.aoi_selected_only = selected_only
        self.recompute_aoi()

    def _watch_layer(self, layer: Optional[QgsVectorLayer]) -> None:
        if self.aoi_layer is not None:
            try:
                signals = ((self.aoi_layer.selectionChanged, self._selection_changed),
                           (self.aoi_layer.editingStopped, self._layer_changed),
                           (self.aoi_layer.featuresDeleted, self._layer_changed),
                           (self.aoi_layer.featureAdded, self._layer_changed))
            except RuntimeError:                        # removed from the project and deleted
                signals = ()
            for signal, slot in signals:
                try:
                    signal.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
        self.aoi_layer = layer
        self._aoi_layer_id = layer.id() if layer is not None else None
        if layer is not None:
            layer.selectionChanged.connect(self._selection_changed)
            for signal in (layer.editingStopped, layer.featuresDeleted, layer.featureAdded):
                signal.connect(self._layer_changed)

    @guarded
    def _layer_changed(self, *args) -> None:
        if self.aoi_layer is not None and self.aoi_layer.isEditable():
            return   # wait for the edit to be saved
        self._area_changed()

    @guarded
    def _selection_changed(self, *args) -> None:
        """A selection is not an edit: the area follows it also while the layer is being edited."""
        self._area_changed()

    def _area_changed(self) -> None:
        self.recompute_aoi()
        self.refresh_run()
        self.render_imagery_area()

    def recompute_aoi(self) -> None:
        if self.aoi_layer is None:
            self.draft.aoi = None
            return
        self.draft.aoi = aoi_tools.aoi_from_layer(self.aoi_layer, self.aoi_selected_only)
        extent_of = self.aoi_layer.customProperty(EXTENT_PROPERTY)
        if self.draft.aoi is not None and extent_of:
            self.draft.aoi.name = str(extent_of)     # "Buildings · Beirut", not "… · Extent of Beirut"

    @guarded
    def on_layers_changed(self, *args) -> None:
        if self.content.stack.currentWidget() is self.content.run:
            self.refresh_run()
        self.render_imagery_area()
        self.content.imagery.set_previewing(self._search_previewing())

    @guarded
    def on_layers_removed(self, layer_ids) -> None:
        for layer_id in layer_ids:
            self._unwatch_tile_layer(layer_id)
        # Compared by the id kept when the layer was chosen: by now the layer object itself is deleted, and an
        # empty layer gives the form no area (draft.aoi) to compare with
        if self._aoi_layer_id is not None and self._aoi_layer_id in layer_ids:
            self.aoi_layer = None
            self._aoi_layer_id = None
            self.draft.aoi = None
        self.refresh_run()
        self.render_processings()
        self.content.imagery.set_previewing(self._search_previewing())

    # ---------- run form: imagery ----------

    def _choose_default_imagery(self) -> None:
        status = self.session.status
        if not status or not status.data_providers:
            return
        providers = status.data_providers
        provider = next((p for p in providers if "mapbox" in p.name.lower()), providers[0])
        zoom = self.provider_zoom.get(provider.name, self.preferred_zoom)
        self.draft.imagery = ImageryChoice.from_provider(provider, zoom)

    @guarded
    def on_imagery(self, key: str) -> None:
        status = self.session.status
        if key.startswith("provider:") and status:
            name = key.split(":", 1)[1]
            provider = next((p for p in status.data_providers if p.name == name), None)
            if provider:
                self.draft.imagery = ImageryChoice.from_provider(
                    provider, self.provider_zoom.get(name, self.preferred_zoom))
        elif key == "mosaic" and not self.imagery.mosaics:
            self.pick_my_imagery()                      # nothing to pick yet: to the My imagery tab
            return
        elif key == "mosaic" and self.imagery.mosaics:
            if self.draft.imagery and self.draft.imagery.kind == "my_imagery":
                return                                  # already chosen; "Choose…" opens the picker
            mosaic = self.last_mosaic() or self.imagery.mosaics[0]
            self.draft.imagery = ImageryChoice.from_mosaic(mosaic.id, mosaic.name)
            self.use_imagery_extent()
        elif key == "catalog" and self.chosen_image:
            self.draft.imagery = self._catalog_choice(self.chosen_image)
        elif key == "wayback":
            if not (self.draft.imagery and self.draft.imagery.kind == "wayback"):
                self.draft.imagery = ImageryChoice.from_wayback(None)       # its date: _sync_wayback
        elif key.startswith("tile:"):
            offer = self._tile_offer(key.split(":", 1)[1])
            if offer is not None and offer.usable:
                self.draft.imagery = ImageryChoice.from_tile(offer, self.tile_zoom.get(offer.layer_id))
        self.refresh_run()

    @guarded
    def on_zoom(self, key: str, zoom: int) -> None:
        name = key.split(":", 1)[1]
        if key.startswith("tile:"):
            self.tile_zoom[name] = int(zoom)
            offer = self._tile_offer(name)
            if offer is not None and offer.usable:
                self.draft.imagery = ImageryChoice.from_tile(offer, int(zoom))
            self.refresh_run()
            return
        self.provider_zoom[name] = int(zoom)
        status = self.session.status
        provider = next((p for p in status.data_providers if p.name == name), None) if status else None
        if provider:
            self.draft.imagery = ImageryChoice.from_provider(provider, int(zoom))
        self.refresh_run()

    def _source_choice(self, index: int, key: str, zoom: Optional[int]) -> Optional[ImageryChoice]:
        """The imagery of source `index` for a row key (`provider:<name>` or `tile:<layer id>`), at `zoom` or the
        zoom last chosen for that row of that source. None for another key or imagery that is not available."""
        name = key.split(":", 1)[1] if ":" in key else ""
        zoom = zoom if zoom is not None else self.source_zoom.get((index, key))
        if key.startswith("provider:"):
            status = self.session.status
            provider = next((p for p in status.data_providers if p.name == name), None) if status else None
            return ImageryChoice.from_provider(provider, zoom) if provider else None
        if key.startswith("tile:"):
            offer = self._tile_offer(name)
            return ImageryChoice.from_tile(offer, zoom) if offer is not None and offer.usable else None
        return None

    @guarded
    def on_source_imagery(self, index: int, key: str) -> None:
        """A row chosen in the group of source `index` (a model with several sources)."""
        choice = self._source_choice(index, key, None)
        if choice is not None:
            self.source_zoom[(index, key)] = choice.zoom
            self.draft.set_source(index, choice)
            self.refresh_run()

    @guarded
    def on_source_zoom(self, index: int, key: str, zoom: int) -> None:
        choice = self._source_choice(index, key, int(zoom))
        if choice is not None:
            self.source_zoom[(index, key)] = choice.zoom
            self.draft.set_source(index, choice)
            self.refresh_run()

    # ---------- run form: Esri Wayback ----------

    @guarded
    def _render_wayback_later(self, *_args) -> None:
        """Esri answers one by one: the form renders once for a burst of them."""
        self._wayback_render.start()

    def _wayback_on(self) -> bool:
        """Esri Wayback is the imagery: chosen for one image, always for change detection (spec/002_G)."""
        if self.draft.change_detection:
            return True
        return bool(self.draft.imagery and self.draft.imagery.kind == "wayback")

    def _wayback_place(self) -> None:
        """The search point of the area and how far its parts are from it, worked out once per area. The image of
        Run again holds only for the area that came with it."""
        aoi = self.draft.aoi
        if self._wayback_restored:
            if self._wayback_restored_for is None:
                self._wayback_restored_for = aoi.geometry if aoi else None
            elif aoi is None or aoi.geometry != self._wayback_restored_for:
                self._wayback_restored.clear()
                self._wayback_restored_for = None
        if aoi is self._wayback_aoi:
            return
        self._wayback_aoi = aoi
        before, self._wayback_point = self._wayback_point, search_point(aoi.geometry) if aoi else None
        if self._wayback_point != before:
            self._timeline_hidden = False               # the timeline opens with the area
        self._wayback_far = (far_parts(*self._wayback_point, part_bboxes(aoi.geometry))
                             if self._wayback_point else None)

    def _wayback_current(self) -> bool:
        """The service's search is the one of this area and model."""
        model = self.draft.model
        return bool(model and self._wayback_point and self.wayback.point == self._wayback_point
                    and self.wayback.zoom == model.wayback_zoom)

    def _wayback_count(self) -> int:
        return 2 if self.draft.change_detection else 1

    def _wayback_choices(self) -> List[Optional[ImageryChoice]]:
        """The image of each slot of the form: the date the user chose, else the image of Run again, else the
        default once the search is over (spec/002_G § One image, § Change detection)."""
        count = self._wayback_count()
        images = self.wayback.images if self._wayback_current() else []
        by_date = {image.captured: image for image in images}
        defaults: List[Optional[WaybackImage]] = [None] * count
        if images and not self.wayback.searching:
            if count == 2:
                pair = default_pair(images)
                defaults = list(pair) if pair else [None, None]
            else:
                defaults = [default_single(images)]
            picked = [slot for slot in range(count) if self.wayback_picks.get(slot) in by_date]
            if count == 2 and len(picked) == 1:
                # One date was chosen before the search was over: the other is not the same one
                other = 1 - picked[0]
                defaults[other] = partner(images, self.wayback_picks[picked[0]], other)
        found: List[Optional[ImageryChoice]] = []
        for slot in range(count):
            pick, restored = self.wayback_picks.get(slot), self._wayback_restored.get(slot)
            if pick is not None and pick in by_date:
                found.append(ImageryChoice.from_wayback(by_date[pick]))
            elif restored is not None:
                found.append(restored)
            elif defaults[slot] is not None:
                found.append(ImageryChoice.from_wayback(defaults[slot]))
            else:
                found.append(None)
        return found

    def _sync_wayback(self) -> None:
        """Esri Wayback in the draft: the search at the area's point, the image of each slot, and the date each one
        sends, from its dates over the whole area (spec/002_G § The date sent with the run)."""
        self._wayback_slots = []
        if not self._wayback_on():
            self._follow_previews()
            return
        self._wayback_place()
        change_detection = self.draft.change_detection
        model, aoi = self.draft.model, self.draft.aoi
        one_place = not (change_detection and self._wayback_far)
        if model is not None and self._wayback_point is not None and one_place:
            self.wayback.search(*self._wayback_point, model.wayback_zoom)
        choices = self._wayback_choices() if aoi is not None and one_place else [None] * self._wayback_count()
        if change_detection and all(choices):
            zoom = min(choice.zoom for choice in choices)        # one zoom for both
            choices = [choice if choice.zoom == zoom else
                       ImageryChoice.from_wayback(replace(choice.wayback, zoom=zoom), choice.acquisition_date)
                       for choice in choices]
        slots = []
        for slot, choice in enumerate(choices):
            restored = choice is not None and choice is self._wayback_restored.get(slot)
            state = _WaybackSlot(choice, restored=restored)
            if choice is not None and aoi is not None and not (restored and choice.acquisition_date):
                image, area = choice.wayback, aoi.geometry
                state.dates = self.wayback.area_dates(image.release, image.zoom, area)
                state.pending = self.wayback.area_dates_pending(image.release, image.zoom, area)
                state.failed = self.wayback.area_dates_failed(image.release, image.zoom, area)
                if state.dates is None and not state.pending and not state.failed and self._wayback_settle.isActive():
                    state.pending = True                # asked when the steps between dates end
                elif state.dates is None and not state.pending and not state.failed:
                    self.wayback.ask_area_dates(image.release, image.zoom, area)
                    state.pending = self.wayback.area_dates_pending(image.release, image.zoom, area)
            slots.append(state)
        self._wayback_slots = slots
        if change_detection:
            if all(choices):
                older, newer = sorted(range(2), key=lambda i: choices[i].wayback.captured)
                first, last = pair_dates(slots[older].dates, slots[newer].dates)
                sent = {older: first, newer: last}
                dated = [choice if slots[i].restored else replace(choice, acquisition_date=sent[i])
                         for i, choice in enumerate(choices)]
                pair = ordered_pair(*dated)
                self.draft.set_source(0, pair[0])
                self.draft.set_source(1, pair[1])
            else:
                for slot, choice in enumerate(choices):
                    self.draft.set_source(slot, choice)
        else:
            choice = choices[0]
            if choice is not None and not slots[0].restored:
                choice = replace(choice, acquisition_date=single_date(slots[0].dates))
            self.draft.imagery = choice or ImageryChoice.from_wayback(None)
        self._follow_previews()

    def _wayback_issues(self) -> List[Issue]:
        """What stops a run on Esri Wayback besides a missing date: the draft says that one."""
        if not self._wayback_on() or self.draft.aoi is None or self.draft.model is None:
            return []
        change_detection = self.draft.change_detection
        if change_detection and self._wayback_far:
            return [Issue("imagery", self._far_text())]
        if self.wayback.error and self._wayback_current():
            return [Issue("imagery", self.wayback.error)]
        images = self.wayback.images if self._wayback_current() else []
        searching = self.wayback.searching or not self._wayback_current()
        if not any(slot.choice for slot in self._wayback_slots):
            return [Issue("imagery", WAYBACK_SEARCHING if searching else WAYBACK_NONE)]
        if change_detection and not searching and len(images) < 2 and not self._wayback_restored:
            return [Issue("imagery", WAYBACK_ONE)]
        if any(slot.pending for slot in self._wayback_slots):
            return [Issue("imagery", WAYBACK_WAITING, code=WAITING)]
        return []

    def _far_text(self) -> str:
        return (f"Change detection on Esri Wayback compares two dates of one place, and parts of your area are "
                f"{self._wayback_far[1]:,} km apart. Run them as separate processings.")

    @staticmethod
    def _date_text(image: WaybackImage) -> str:
        """"20 Mar 2025 · 0.3 m", with "less detail (z17)" for an image the model gets on the search zoom."""
        parts = [day_text(image.captured) or "No date"]
        if image.resolution:
            parts.append(f"{round(image.resolution, 1):g} m")
        if image.less_detail:
            parts.append(f"less detail (z{image.zoom})")
        return " · ".join(parts)

    @staticmethod
    def _shares_text(dates: List[AreaDate]) -> str:
        return ", ".join(f"{day_text(item.date)} ({'<1' if item.share < 0.01 else round(item.share * 100)}%)"
                         for item in dates)

    def _wayback_note(self, slot: _WaybackSlot) -> Tuple[str, bool, bool]:
        """(the note under a date, whether it warns, Retry) about its dates over the area."""
        choice = slot.choice
        if choice is None:
            return "", False, False
        if slot.restored and choice.acquisition_date:
            return f"The image of that run, dated {day_text(choice.acquisition_date)} over its area.", False, False
        if slot.pending:
            return "Getting its capture date over your area…", False, False
        if slot.failed:
            return ("Esri didn't send its capture dates over your area: the features will have no date."), True, True
        shown = visible(slot.dates)
        if len(shown) == 1:
            return f"Captured {day_text(shown[0].date)} over your whole area.", False, False
        if len(shown) > 1 and not self.draft.change_detection:
            return (f"Your area has photos of {len(shown)} dates: {self._shares_text(shown)}. The features will have "
                    "no date."), True, False
        if len(shown) > 1:
            sent = next((c.acquisition_date for c in self.draft.source_choices()
                         if c is not None and c.wayback and c.wayback.release == choice.wayback.release), None)
            tail = f" Sent as {day_text(sent)}." if sent else ""
            return f"Photos of {len(shown)} dates over your area: {self._shares_text(shown)}.{tail}", False, False
        return "", False, False

    def _wayback_view(self) -> WaybackView:
        """The dates and states of Esri Wayback in the imagery step."""
        change_detection = self.draft.change_detection
        count = self._wayback_count()
        view = WaybackView()
        if self.draft.model is None or self.draft.aoi is None:
            view.status = "Choose the area: the dates are those of your area."
            view.slots = [WaybackSlot(f"Image {i + 1}" if change_detection else "") for i in range(count)]
            return view
        if change_detection and self._wayback_far:
            view.error = self._far_text()
            return view
        current = self._wayback_current()
        images = self.wayback.images if current else []
        searching = self.wayback.searching or not current
        error = self.wayback.error if current else ""
        if error:
            view.error, view.retry = error, True
        elif searching:
            view.status = (f"Finding images… {len(images)} {'date' if len(images) == 1 else 'dates'} so far"
                           if images else WAYBACK_SEARCHING)
        elif not images and not self._wayback_restored:
            view.error = WAYBACK_NONE
        elif change_detection and len(images) < 2 and not self._wayback_restored:
            view.error = WAYBACK_ONE
        dates = [WaybackDate(image.captured, self._date_text(image)) for image in images]
        for index in range(count):
            slot = self._wayback_slots[index] if index < len(self._wayback_slots) else _WaybackSlot()
            choice = slot.choice
            options = list(dates)
            selected = choice.wayback.captured if choice is not None else None
            if choice is not None and selected not in {d.key for d in options}:
                # the image of Run again, which the search at this point does not list
                options.insert(0, WaybackDate(selected, f"{self._date_text(choice.wayback)} · of that run"))
            note, warn, retry = self._wayback_note(slot)
            view.slots.append(WaybackSlot(f"Image {index + 1}" if change_detection else "", options, selected,
                                          note, warn, retry))
        if not change_detection and self._wayback_far:
            view.warning = (f"Dates are for the part of your area at the search point. Other parts are up to "
                            f"{self._wayback_far[1]:,} km away, and their images may be from other dates.")
        if change_detection and all(slot.choice for slot in self._wayback_slots):
            view.compare = self._run_compare_open()
        return view

    @guarded
    def on_wayback_date(self, slot: int, key: str) -> None:
        restored = self._wayback_restored.get(slot)
        if restored is not None and restored.wayback.captured == key:
            return                                      # the image of Run again, as it is
        if self.draft.change_detection:
            # The other date is what the user sees next to this one: it stays, also when it was the default
            shown = self._shown_dates()[1 - slot]
            if shown and 1 - slot not in self._wayback_restored:
                self.wayback_picks[1 - slot] = shown
        self.wayback_picks[slot] = key
        self._wayback_restored.pop(slot, None)
        self.refresh_run()

    # ---------- the timeline over the map, and ‹ › on the split map ----------

    def _shown_dates(self) -> List[str]:
        """The capture date in each slot of the form as last rendered, "" for none."""
        dates = [slot.choice.wayback.captured if slot.choice is not None else "" for slot in self._wayback_slots]
        return (dates + ["", ""])[:2]

    @guarded
    def on_wayback_pair(self, first: str, second: str) -> None:
        """Both dates of change detection at once, from the timeline or a step on the split map: older, newer. Each
        stays in the slot its side has now. One date (`second` ""): the other comes when the search is over."""
        if not self.draft.change_detection:
            return
        shown = self._shown_dates()
        if second:
            turned = all(shown) and shown[0] > shown[1]
            keys = {0: second, 1: first} if turned else {0: first, 1: second}
        else:
            known = [image.captured for image in self.wayback.images] if self._wayback_current() else []
            keys = {1 if known and first == max(known) else 0: first}
            self.wayback_picks.clear()
        for slot, key in keys.items():
            restored = self._wayback_restored.get(slot)
            if restored is not None and restored.wayback.captured == key:
                continue                                # the image of Run again, as it is
            self.wayback_picks[slot] = key
            self._wayback_restored.pop(slot, None)
        self._wayback_settle.start()
        self.refresh_run()

    def _split_steps(self) -> List[Tuple[Optional[str], Optional[str]]]:
        """For each side of the split map, older first: the date before and the date after that it can go to."""
        pair = sorted(self._shown_dates())
        days = [item.key for item in self._timeline_dates()]
        return [(neighbour(days, pair[side], -1, side, pair[1 - side]),
                 neighbour(days, pair[side], 1, side, pair[1 - side])) for side in (0, 1)]

    @guarded
    def on_wayback_step(self, side: int, step: int) -> None:
        if not self._run_compare_open():
            return
        day = self._split_steps()[side][0 if step < 0 else 1]
        if day is not None:
            pair = sorted(self._shown_dates())
            pair[side] = day
            self.on_wayback_pair(*pair)

    def _timeline_dates(self) -> List[TimelineDate]:
        """The dates of the drop-downs: those found, and those of Run again that the search does not list."""
        images = list(self.wayback.images) if self._wayback_current() else []
        found = {image.captured for image in images}
        dates = [TimelineDate(image.captured, self._timeline_tip(image), image.less_detail) for image in images]
        for choice in self._wayback_restored.values():
            if choice.wayback.captured and choice.wayback.captured not in found:
                found.add(choice.wayback.captured)
                tip = f"{self._timeline_tip(choice.wayback)} · of that run"
                dates.append(TimelineDate(choice.wayback.captured, tip))
        return dates

    @staticmethod
    def _timeline_tip(image: WaybackImage) -> str:
        """"14 Oct 2013 · 0.3 m · Maxar · less detail (z17)"."""
        parts = [day_text(image.captured)]
        if image.resolution:
            parts.append(f"{round(image.resolution, 1):g} m")
        if image.provider:
            parts.append(image.provider)
        if image.less_detail:
            parts.append(f"less detail (z{image.zoom})")
        return " · ".join(parts)

    def _set_timeline(self, form: Optional[WaybackView]) -> None:
        """The strip over the map shows what the form's drop-downs do. None: the form has no two dates to choose."""
        self._timeline_view = None
        if form is None or self.draft.aoi is None or self.draft.model is None or self._wayback_far:
            self.place_timeline()
            return
        searching = self.wayback.searching or not self._wayback_current()
        error = self.wayback.error if self._wayback_current() else ""
        dates = self._timeline_dates()
        if searching or error or len(dates) > 1:
            status = ""
            if searching:
                status = f"{_count(len(dates), 'date')} so far" if dates else WAYBACK_SEARCHING
            picked = tuple(sorted({day for day in self._shown_dates() if day}))
            self._timeline_view = TimelineView(dates, picked, status, error, form.compare)
        form.show_timeline = bool(self._timeline_view and self._timeline_hidden and self.timeline.fits)
        self.place_timeline()
        if self._run_compare_open():
            self.compare.set_steps([(before is not None, after is not None) for before, after in self._split_steps()])

    def _hide_timeline(self, hidden: bool) -> None:
        self._timeline_hidden = hidden
        self.refresh_run(keep_name=True)

    def place_timeline(self) -> None:
        """The strip is on the map while the run form is open: not over the results of another tab, nor when the
        Mapflow panel is closed. Behind another panel of the same tabs, the panel is still open."""
        if self._stopped:
            return
        dock = self.content.parentWidget()
        panel_open = dock is None or not dock.isHidden()
        form_open = panel_open and self.content.stack.currentWidget() is self.content.run
        self.timeline.show_view(self._timeline_view if form_open and not self._timeline_hidden else None)

    def _restore_wayback(self, slot: int, source: SourceInfo) -> str:
        """The Esri Wayback image of an earlier processing, with its zoom and the date it sent: Run waits for no
        date when it has one. Returns why it can't be restored, "" when it is."""
        release = str(source.image_ids[0]) if source.image_ids else ""
        if not release.isdigit():
            return "its Esri Wayback image is not known"
        zoom = source.zoom or (self.draft.model.wayback_zoom if self.draft.model else None)
        if zoom is None:
            return "its Esri Wayback image is not known"
        captured = source.acquired.isoformat() if source.acquired else ""
        image = WaybackImage(int(release), captured, None, "", zoom, False)
        choice = ImageryChoice.from_wayback(image, captured or None)
        self._wayback_restored[slot] = choice
        self._wayback_restored_for = None
        self.wayback_picks.pop(slot, None)
        self.draft.set_source(slot, choice)
        return ""

    # ---------- Esri Wayback on the map ----------

    def _wayback_layer(self, choice: ImageryChoice, position: int):
        """A preview layer of an Esri Wayback image in the Mapflow group; None if QGIS refuses it."""
        image = choice.wayback
        layer = self.layers.tile_raster(TILE_URL.replace("{release}", str(image.release)),
                                        f"Esri Wayback · {day_text(image.captured) or 'image'}", zmax=image.zoom)
        if layer is not None:
            self.layers.add(layer, position=position, preview=self._preview_key(choice))
        return layer

    def _wayback_pair(self) -> Optional[Tuple[ImageryChoice, ImageryChoice]]:
        """(older, newer): the two images of change detection, once both are chosen."""
        if not self.draft.change_detection:
            return None
        first, second = self.draft.source_choices()
        if first is None or second is None or not first.wayback or not second.wayback:
            return None
        return first, second

    def _run_compare_open(self) -> bool:
        """The map is split between the previews of the run form's two dates (not those of a result)."""
        if self._compare_keys is None or not self.compare.is_open:
            return False
        older, newer = (self.layers.previews(key) for key in self._compare_keys)
        return bool(older and newer) and self.compare.pair == (older[0].id(), newer[0].id())

    @guarded
    def compare_wayback(self) -> None:
        """Compare on the map: the two dates as previews, the map split between them as for a change detection
        result (older left). Again: one map, and the previews go."""
        if self._run_compare_open():
            self._end_run_compare()
        else:
            self._open_run_compare()
        # The layers it adds render the form before the map is split: the button follows here
        self.refresh_run(keep_name=True)

    def _open_run_compare(self) -> None:
        pair = self._wayback_pair()
        if pair is None:
            return
        keys = tuple(self._preview_key(choice) for choice in pair)
        # Added fresh, older first and newer on top of it: a newer one under the older would show the same map
        # on both sides
        self.layers.remove([layer for key in keys for layer in self.layers.previews(key)])
        layers = [self._wayback_layer(choice, position=0) for choice in pair]
        if None in layers:
            self.layers.remove([layer for layer in layers if layer is not None])
            self.notify("QGIS could not open the Esri Wayback images.", Qgis.MessageLevel.Warning)
            return
        self._compare_keys = keys
        self.layers.switch_on(layers)
        self.compare.open(layers[0], layers[1], self._pair_captions(pair), steps=True)

    @staticmethod
    def _pair_captions(pair) -> Tuple[str, str]:
        older, newer = (day_text(choice.wayback.captured) or "Image" for choice in pair)
        return older, newer

    def _change_run_compare(self, pair: Tuple[ImageryChoice, ImageryChoice]) -> bool:
        """Other dates in the open comparison: only the image that changed is added, next to the one that stays, and
        the line of the split map stays in its place. False: the layers are not where the plugin put them."""
        old, new = self._compare_keys, tuple(self._preview_key(choice) for choice in pair)
        order = [node.layerId() if isinstance(node, QgsLayerTreeLayer) else ""
                 for node in self.layers.group().children()]
        kept = {key: self.layers.previews(key)[0] for key in new if key in old}
        if new[0] == new[1] or any(layer.id() not in order for layer in kept.values()):
            return False
        layers = [kept.get(key) for key in new]
        if layers[1] is None:                           # the newer one goes right over the older one
            layers[1] = self._wayback_layer(pair[1], order.index(layers[0].id()) if layers[0] is not None else 0)
            if layers[1] is None:
                return False
            order.insert(order.index(layers[0].id()) if layers[0] is not None else 0, layers[1].id())
        if layers[0] is None:
            layers[0] = self._wayback_layer(pair[0], order.index(layers[1].id()) + 1)
            if layers[0] is None:
                return False
        self._compare_keys = new
        self.layers.switch_on(layers)
        self.compare.replace(layers[0], layers[1], self._pair_captions(pair))
        self.layers.remove([layer for key in old if key not in new for layer in self.layers.previews(key)])
        return True

    def _end_run_compare(self) -> None:
        keys, self._compare_keys = self._compare_keys, None
        self.compare.close()
        if keys:
            self.layers.remove([layer for key in keys for layer in self.layers.previews(key)])

    def _follow_previews(self) -> None:
        """A preview of Esri Wayback on the map follows the chosen date: done after this render, since adding and
        removing layers renders the form again."""
        single = self._preview_key(self.draft.imagery) if self.draft.imagery and \
            self.draft.imagery.kind == "wayback" and not self.draft.change_detection else None
        if self._wayback_preview and self._wayback_preview != single:
            self._wayback_follow.start()
            return
        pair = self._wayback_pair()
        keys = tuple(self._preview_key(choice) for choice in pair) if pair else None
        if self._compare_keys is not None and self._compare_keys != keys:
            self._wayback_follow.start()

    @guarded
    def _follow_now(self) -> None:
        single = self.draft.imagery if self.draft.imagery and self.draft.imagery.kind == "wayback" \
            and self.draft.imagery.wayback and not self.draft.change_detection else None
        if self._wayback_preview and self._wayback_preview != self._preview_key(single):
            shown = self.layers.previews(self._wayback_preview)
            self._wayback_preview = None
            if shown:
                self.layers.remove(shown)
                if single is not None and self._wayback_layer(single, len(self.layers.group().children())):
                    self._wayback_preview = self._preview_key(single)
        pair = self._wayback_pair()
        keys = tuple(self._preview_key(choice) for choice in pair) if pair else None
        if self._compare_keys is not None and self._compare_keys != keys:
            was_open = self._run_compare_open()
            if was_open and pair is not None and self._change_run_compare(pair):
                self.refresh_run(keep_name=True)
                return
            self._end_run_compare()
            if was_open and pair is not None:
                self._open_run_compare()
                self.refresh_run(keep_name=True)

    # ---------- QGIS tile layers as imagery ----------

    def _tile_offers(self) -> List[TileOffer]:
        """The tile layers of the project now, read fresh (the project is the only place they live). The name of
        each offered layer is watched, so a rename changes the form's rows: one connection per layer object,
        removed when the layer stops being an offer."""
        offers = self.layers.tile_offers()
        known = {offer.layer_id for offer in offers}
        for layer_id in [i for i in self._watched_tiles if i not in known]:
            self._unwatch_tile_layer(layer_id)
        project = QgsProject.instance()
        for layer_id in known:
            layer = project.mapLayer(layer_id)
            # `is` and not `==`: a project that is read again gives new layer objects under the same ids
            if layer is None or self._watched_tiles.get(layer_id) is layer:
                continue
            self._unwatch_tile_layer(layer_id)
            layer.nameChanged.connect(self._tile_layer_renamed)
            self._watched_tiles[layer_id] = layer
        return offers

    def _use_tile_layer(self, layer_id: str) -> None:
        """The tile layer becomes the imagery, at the zoom last chosen for it, and the run form opens. A layer
        Mapflow can't use changes nothing; the message bar gives the run form's reason."""
        offer = self._tile_offer(layer_id)
        if offer is None:
            return
        if not offer.usable:
            self.notify(f"Mapflow can't use the tile layer “{offer.name}”. {offer.reason}", Qgis.MessageLevel.Warning)
            return
        if self.draft.source_count > 1:
            # the first source without imagery gets the layer (source 0 when all have some)
            index = next((i for i, c in enumerate(self.draft.source_choices()) if c is None), 0)
            zoom = self.source_zoom.get((index, f"tile:{layer_id}"), self.tile_zoom.get(layer_id))
            self.draft.set_source(index, ImageryChoice.from_tile(offer, zoom))
        else:
            self.draft.imagery = ImageryChoice.from_tile(offer, self.tile_zoom.get(layer_id))
        self._imagery_to_choose = False
        self.content.open_run()
        self.refresh_run()

    def _tile_offer(self, layer_id: str) -> Optional[TileOffer]:
        return next((offer for offer in self._tile_offers() if offer.layer_id == layer_id), None)

    def _unwatch_tile_layer(self, layer_id: str) -> None:
        layer = self._watched_tiles.pop(layer_id, None)
        if layer is None:
            return
        try:
            layer.nameChanged.disconnect(self._tile_layer_renamed)
        except (TypeError, RuntimeError):               # TypeError: not connected; RuntimeError: layer deleted
            pass

    def _unwatch_tile_layers(self) -> None:
        for layer_id in list(self._watched_tiles):
            self._unwatch_tile_layer(layer_id)

    @guarded
    def _project_cleared(self, *args) -> None:
        self._unwatch_tile_layers()             # the layers of the old project are gone; the next list watches anew

    @guarded
    def _tile_layer_renamed(self, *args) -> None:
        if not self._stopped:
            self.refresh_run()

    def _sync_tile_choices(self, offers: List[TileOffer]) -> List[Issue]:
        """`_sync_tile_choice` for every source that has a tile layer: the issues, in index order. With several
        sources, the text starts with the source's title."""
        problems = []
        for index, choice in enumerate(self.draft.source_choices()):
            if choice is None or choice.kind != "tile":
                continue
            problem = self._sync_tile_choice(offers, index)
            if problem:
                problems.append(Issue("imagery", self.draft.titled(index, problem), sources=(index,)))
        return problems

    def _sync_tile_choice(self, offers: List[TileOffer], index: int = 0) -> str:
        """The chosen tile layer as the project has it now: its name, zoom range and address are read again.
        Returns the reason it cannot be used any more ("" when it can). The choice is never replaced by other
        imagery."""
        choice = self.draft.source(index) if index else self.draft.imagery
        offer = next((o for o in offers if o.layer_id == choice.tile_layer_id), None)
        if offer is None:
            return f"The layer “{choice.tile_name}” is no longer in the project. Choose the imagery again."
        if not offer.usable:
            return f"The layer “{offer.name}” can't be used now. {offer.reason}"
        fresh = ImageryChoice.from_tile(offer, choice.zoom)
        if fresh != choice:
            self.draft.set_source(index, fresh)
        return ""

    def _ask_tile_login(self, layer_name: str) -> Tuple[bool, bool]:
        """The alert before a login is sent: (send, skip). A method of its own, so a test can answer it."""
        return ask_tile_login(layer_name, self.iface.mainWindow())

    # ---------- My imagery: extent as the area, and the area against the imagery ----------

    def _imagery_footprint(self):
        """(name, footprint, key) of the chosen imagery that has a footprint. My imagery: one image's extent,
        or the collection's (the union of its images once they are loaded). A catalog image: its footprint
        from the search. None for basemaps, and while the footprint isn't known."""
        choice = self.draft.imagery
        if choice and choice.kind == "catalog":
            return self._catalog_footprint(choice)
        if not choice or choice.kind != "my_imagery":
            return None
        if choice.image_ids:
            image = self.imagery.get_image(choice.mosaic_id, choice.image_ids[0])
            if image is None or not image.footprint_wkt:
                return None
            name, wkts, key = image.filename or "the image", [image.footprint_wkt], ("image", image.id)
        else:
            mosaic = self.imagery.get_mosaic(choice.mosaic_id)
            images = self.imagery.images.get(choice.mosaic_id) or []
            wkts = [i.footprint_wkt for i in images if i.footprint_wkt] or \
                ([mosaic.footprint_wkt] if mosaic and mosaic.footprint_wkt else [])
            if not wkts:
                return None
            name, key = (mosaic.name if mosaic else "the collection"), ("collection", choice.mosaic_id, len(wkts))
        geometry = self._footprints.get(key)
        if geometry is None:
            geometry = aoi_tools.footprint(wkts)
            if geometry is None:
                return None
            self._footprints[key] = geometry
        return name, geometry, key

    def _catalog_footprint(self, choice):
        """(name, footprint, key) of the chosen catalog image, from its search result. None when the image has
        no footprint (one Run again restored, which isn't among the results)."""
        image = self.chosen_image
        if image is None or not choice.image_ids or image.id != choice.image_ids[0] or not image.footprint:
            return None
        key = ("catalog", image.key)
        geometry = self._footprints.get(key)
        if geometry is None:
            geometry = aoi_tools.catalog_footprint(image.footprint)
            if geometry is None:
                return None
            self._footprints[key] = geometry
        return choice.label, geometry, key

    def _update_coverage(self) -> None:
        """For imagery that has a footprint: does the area overlap it, and which part of it is inside."""
        draft = self.draft
        found = self._imagery_footprint() if draft.aoi else None
        if found is None:
            draft.coverage, self._coverage_for = None, None
            return
        name, geometry, key = found
        if draft.coverage is not None and self._coverage_for and self._coverage_for[0] == key \
                and self._coverage_for[1] is draft.aoi:
            return                                   # same area, same imagery
        clipped = aoi_tools.clip_to(draft.aoi, geometry)
        draft.coverage = Coverage(name, clipped is not None, clipped)
        self._coverage_for = (key, draft.aoi)

    def _is_extent_layer(self, layer) -> bool:
        return bool(layer is not None and layer.customProperty(EXTENT_PROPERTY))

    def _area_hint(self, outside: bool, area_issue: str, min_order: Optional[Issue] = None):
        coverage = self.draft.coverage
        if outside:
            return "warn", area_issue, (("Use the imagery extent", "imagery_extent"),)
        if min_order is not None:
            # The button is the confirmation: the area becomes a rectangle over it of the minimum size
            minimum, _source = self.draft.min_order(self.session.status)
            return "warn", min_order.text, ((f"Enlarge to {formatting.km2(minimum)}", "enlarge"),
                                            ("Draw a larger area", "draw"))
        layer = self.aoi_layer
        if self.draft.aoi and layer is not None and layer.customProperty(ENLARGED_PROPERTY):
            actions = [("Edit the outline", "edit_outline")]
            previous = QgsProject.instance().mapLayer(self._previous_aoi or "")
            if aoi_tools.is_polygon_layer(previous) and previous is not layer:
                actions.insert(0, (f"Back to “{previous.name()}”", "previous"))
            return ("info", f"The area was enlarged to a rectangle over your area, to the smallest order "
                            f"{layer.customProperty(ENLARGED_PROPERTY)} sells.", tuple(actions))
        if self.draft.aoi and self._is_extent_layer(self.aoi_layer):
            actions = [("Draw a smaller area", "draw"), ("Edit the outline", "edit_outline")]
            previous = QgsProject.instance().mapLayer(self._previous_aoi or "")
            if aoi_tools.is_polygon_layer(previous) and previous is not self.aoi_layer:
                actions.append((f"Back to “{previous.name()}”", "previous"))
            name = self.aoi_layer.customProperty(EXTENT_PROPERTY)
            return ("info", f"The area is the whole extent of “{name}”.\nTo process only part of it, draw a "
                            "smaller area or edit the outline.", tuple(actions))
        if coverage and coverage.clipped and self.draft.aoi \
                and coverage.clipped.area_km2 < self.draft.aoi.area_km2 * 0.999:
            return "info", f"Only the part of the area inside “{coverage.name}” is processed and billed.", ()
        return "info", "", ()

    def use_imagery_extent(self) -> None:
        """Make the chosen imagery's extent the area (My imagery, or a catalog image): a layer the user can
        edit or replace."""
        choice = self.draft.imagery
        found = self._imagery_footprint()
        if found is None:
            # Its footprint comes with the image list. A loaded list without footprints won't get one by
            # asking again: answering from the cache would call back here, round and round.
            if choice and choice.kind == "my_imagery" and choice.mosaic_id \
                    and choice.mosaic_id not in self.imagery.images:
                self._extent_pending = True
                self.imagery.load_images(choice.mosaic_id, waiting=True)
            else:
                if self._extent_pending or choice is not None:
                    self.notify("Mapflow has no outline for this imagery yet, so its extent can't be the area. "
                                "Choose the area another way.", Qgis.MessageLevel.Info)
                self._extent_pending = False
            return
        self._extent_pending = False
        name, geometry, key = found
        layer = QgsProject.instance().mapLayer(self._extent_layers.get(key, ""))
        if layer is None:
            layer = aoi_tools.extent_layer(geometry, f"Extent of {name}")
            layer.setCustomProperty(EXTENT_PROPERTY, name)
            self.layers.add(layer)
            self._extent_layers[key] = layer.id()
        if self.aoi_layer is not None and self.aoi_layer is not layer and not self._is_extent_layer(self.aoi_layer):
            self._previous_aoi = self.aoi_layer.id()
        self.set_aoi_layer(layer)
        self.layers.zoom_to([layer])
        self.refresh_run()
        self.render_imagery_area()

    def enlarge_area(self) -> None:
        """The area is under the smallest order of the imagery's provider, and the user confirmed: a rectangle over
        the whole area that meets the minimum becomes the area. For imagery with a footprint, it is the part inside
        the image that counts, so the rectangle is checked (and grown) against the footprint."""
        minimum, source = self.draft.min_order(self.session.status)
        aoi = self.draft.aoi
        if not aoi or not minimum:
            return
        area = aoi_tools.geometry_from_geojson(aoi.geometry)
        found = self._imagery_footprint()
        rectangle, why = aoi_tools.enlarged_rectangle(area, minimum, found[1] if found else None) \
            if area is not None else (None, "There is no area to enlarge.")
        if rectangle is None:
            self.notify(f"The area can't be enlarged automatically. {why}", Qgis.MessageLevel.Warning, duration=10)
            return
        self._area_counter += 1
        layer = aoi_tools.memory_layer(rectangle, aoi_tools.WGS84,
                                       f"Mapflow area {self._area_counter} (enlarged to {formatting.km2(minimum)})")
        layer.setCustomProperty(ENLARGED_PROPERTY, source)
        self.layers.add(layer)
        if self.aoi_layer is not None and not self.aoi_layer.customProperty(ENLARGED_PROPERTY):
            self._previous_aoi = self.aoi_layer.id()
        self.set_aoi_layer(layer)
        self.layers.zoom_to([layer])

    def edit_outline(self) -> None:
        """Start editing the area layer's outline on the map (QGIS's vertex tool)."""
        layer = self.aoi_layer
        if layer is None:
            return
        self.iface.setActiveLayer(layer)
        layer.startEditing()
        vertex_tool = getattr(self.iface, "actionVertexTool", None)
        if callable(vertex_tool):
            vertex_tool().trigger()
        self.notify("Drag the outline's corners on the map, then save the layer's edits (Toggle Editing) to "
                    "update the area.", Qgis.MessageLevel.Info, duration=8)

    def last_mosaic(self):
        return self.imagery.get_mosaic(getattr(self, "_last_mosaic_id", None))

    @guarded
    def on_catalog_removed(self) -> None:
        self.chosen_image = None
        if self.draft.imagery and self.draft.imagery.kind == "catalog":
            self.draft.imagery = None
            self._choose_default_imagery()
        self.refresh_run()
        self.render_search_results()

    def _preview_key(self, choice: Optional[ImageryChoice]) -> Optional[str]:
        """Which preview layer shows the chosen imagery; None if it has none (a catalog image without a
        preview: the eye zooms to its footprint)."""
        if choice is None:
            return None
        if choice.kind == "provider" and choice.provider and choice.provider.preview_url:
            return f"provider:{choice.provider.name}"
        if choice.kind == "my_imagery" and choice.mosaic_id:
            return f"mosaic:{choice.mosaic_id}"
        if choice.kind == "wayback":
            return f"wayback:{choice.wayback.release}:{choice.wayback.zoom}" if choice.wayback else None
        image = self.chosen_image
        if choice.kind == "catalog" and image and (image.parts or image.preview_url and (
                image.preview_type in ("xyz", "tms") or self._picture_preview(image))):
            return f"catalog:{image.key}"
        return None

    @guarded
    def preview_imagery(self) -> None:
        """The eye: put the chosen imagery's preview on the map, or take it off if it is there."""
        choice = self.draft.imagery
        if choice is None:
            return
        shown = self.layers.previews(self._preview_key(choice))
        if shown:
            self.layers.remove(shown)               # the form follows through layersRemoved
            return
        if choice.kind == "provider" and choice.provider and choice.provider.preview_url:
            layer = self.layers.tile_raster(choice.provider.preview_url, f"{choice.provider.display_name} · preview",
                                            zmax=choice.provider.preview_max_zoom or 18)
            if layer:
                self.layers.add(layer, position=len(self.layers.group().children()),
                                preview=self._preview_key(choice))
                self.notify(f"{choice.provider.display_name} preview is on the map, "
                            "at the bottom of the Mapflow group.")
        elif choice.kind == "my_imagery":
            self.show_mosaic(choice.mosaic_id)
        elif choice.kind == "catalog" and self.chosen_image:
            self.show_image(self.chosen_image.key)
        elif choice.kind == "wayback" and choice.wayback:
            # At the bottom of the Mapflow group, as the basemap previews; it follows the chosen date
            if self._wayback_layer(choice, len(self.layers.group().children())) is not None:
                self._wayback_preview = self._preview_key(choice)
                self.notify(f"Esri Wayback of {day_text(choice.wayback.captured) or 'that date'} is on the map, at "
                            "the bottom of the Mapflow group.")

    def _preview_my_imagery(self) -> None:
        """Choosing My imagery puts it on the map, so the area can be judged against the imagery."""
        choice = self.draft.imagery
        if choice and choice.kind == "my_imagery" and not self.layers.previews(self._preview_key(choice)):
            self.show_mosaic(choice.mosaic_id, zoom=False)      # the area's extent is zoomed to already

    def _catalog_choice(self, image: CatalogImage) -> ImageryChoice:
        when = f"{image.acquired.day} {image.acquired:%b %Y}" if image.acquired else ""
        title = f"{_provider_name(image.provider)} {'mosaic' if image.is_mosaic else 'scene'}"
        return ImageryChoice.from_catalog(image.id, image.provider, image.zoom, f"{title} {when}".strip(),
                                          image.min_area_km2, status=self.session.status)

    def _restored_catalog_image(self, source: SourceInfo) -> CatalogImage:
        """The image of a processing, for Run again. A search result of the same image (and zoom) knows more than
        the processing does; without one the image has only what the processing keeps: id, provider and zoom."""
        image_id = source.image_ids[0]
        found = next((i for i in self.imagery.results
                      if i.id == image_id and (source.zoom is None or i.zoom == source.zoom)), None)
        self._restored_image = None if found else CatalogImage(id=image_id, provider=source.provider,
                                                               zoom=source.zoom)
        return found or self._restored_image

    # ---------- run form: rendering ----------

    def refresh_run(self, keep_name: bool = False) -> None:
        with self.content.run.keep_scroll():
            self._refresh_run(keep_name)

    def _refresh_run(self, keep_name: bool) -> None:
        run = self.content.run
        self.draft.fit_sources()
        if self.draft.imagery and self.draft.imagery.kind == "my_imagery":
            self._last_mosaic_id = self.draft.imagery.mosaic_id
        project, status = self.session.project, self.session.status
        scenario = self.catalogue.get(self.draft.scenario_id)
        run.set_scenario(scenario.title if scenario else "Custom setup",
                         scenario_pixmap(self.catalogue, scenario, 52, 34) if scenario else None)
        if not keep_name:
            run.set_name(self.draft.effective_name(), self.draft.description)
        credits_billing = bool(status and status.billing is BillingType.credits)
        models = self._models(project)
        # A scenario's model is the scenario: the list is there only when no scenario set one
        choosable = scenario is None or self.draft.model is None or not scenario.sets_model
        run.set_models(models, self.draft.model.id if self.draft.model else None, choosable)
        base = formatting.per_km2(self.draft.model.base_price) if (self.draft.model and credits_billing) else ""
        note = ""
        if scenario and not self.draft.model and scenario.sets_model:
            note = f"This project has no “{plain(scenario.model_label)}” model. Pick another one."
        model = self.draft.model
        descriptions = status.option_descriptions if status else {}
        run.set_options(model, self.draft.options, base, note,
                        (descriptions.get(model.id) or descriptions.get(model.name) or {}) if model else {})

        layers = [(layer.id(), layer.name()) for layer in aoi_tools.polygon_layers()]
        run.set_layers(layers, self.draft.aoi.layer_id if self.draft.aoi else None)
        self._update_coverage()
        offers = self._tile_offers()
        issues = self._issues(project, status, offers)
        area_issue = next((i.text for i in issues if i.field == "area" and self.draft.aoi), "")
        min_order = next((i for i in issues if i.code == MIN_ORDER and self.draft.aoi), None)
        coverage = self.draft.coverage
        outside = bool(self.draft.aoi and coverage and not coverage.overlaps)
        if self.draft.aoi:
            aoi, processed = self.draft.aoi, self.draft.processed_area
            parts = [aoi.name, _count(aoi.layer_features or aoi.polygons, "polygon")]
            if aoi.selected:
                parts.append(f"{_count(aoi.selected, 'polygon')} selected")
            if processed is not aoi and processed.area_km2 < aoi.area_km2 * 0.999:
                parts.append(f"{formatting.km2(processed.area_km2)} of {formatting.km2(aoi.area_km2)} "
                             "inside the imagery")
            limit = project.aoi_area_limit_km2 if project else 0
            if limit and not area_issue:
                parts.append(f"within your {formatting.km2(limit)} limit")
            if processed.area_km2 < config.MIN_BILLED_AREA_KM2 and not outside:
                parts.append("billed as 1 km²")
            # outside the imagery, or under the provider's minimum: the suggestion below says it, with a way out
            run.set_area(formatting.km2(processed.area_km2), " · ".join(parts),
                         "" if outside or min_order else area_issue)
        else:
            run.set_area("", "Pick a polygon layer, draw the area, or use the map view.")
        run.set_area_hint(*self._area_hint(outside, area_issue, min_order))

        hint = f"Recommended for this scenario: {scenario.best_short}" if scenario and scenario.best_short else ""
        if self.draft.change_detection:
            # Two dates of Esri Wayback; the panel says what is missing, and the draft what is wrong with the pair
            view = self._wayback_view()
            if not view.error and all(self.draft.source_choices()):
                view.error = next((i.text for i in issues if i.field == "imagery" and i.sources), "")
            self._set_timeline(view)
            run.set_wayback_pair(view, hint)
            imagery_issue = next((i.text for i in issues if i.field == "imagery"), "")
            imagery_done = all(self.draft.source_choices()) and not imagery_issue
        elif self.draft.source_count > 1:
            self._set_timeline(None)
            if compares_before_after(self.draft.model.sources):
                hint = " ".join(h for h in (BEFORE_AFTER_HINT, hint) if h)
            run.set_source_groups(self._source_groups(status, credits_billing, offers, issues), hint)
            imagery_issue = next((i.text for i in issues if i.field == "imagery"), "")
            imagery_done = all(self.draft.source_choices()) and not imagery_issue
        else:
            self._set_timeline(None)
            rows, selected = self._imagery_rows(status, credits_billing, offers)
            imagery_issue = next((i.text for i in issues if i.field == "imagery" and self.draft.imagery), "")
            wayback = self._wayback_view() if self._wayback_on() else None
            # On Esri Wayback the panel under its row says what is missing
            run.set_imagery(rows, selected, hint, "" if wayback else imagery_issue, wayback)
            imagery_done = bool(self.draft.imagery and not imagery_issue)
        run.set_steps(self.draft.model is not None, bool(self.draft.aoi and not area_issue), imagery_done)
        run.set_cost(self._cost_view(status), credits_billing)
        waiting = all(i.code == WAITING for i in issues) and any(i.code == WAITING for i in issues)
        run.set_issues(issues, self.starting, WAYBACK_WAITING if waiting else "")
        self._maybe_request_cost(issues, status)

    def _issues(self, project, status, offers: Optional[List[TileOffer]] = None) -> List[Issue]:
        self.draft.fit_sources()
        self._sync_wayback()
        problems = self._sync_tile_choices(self._tile_offers() if offers is None else offers)
        issues = self.draft.issues(project, status, self.server_cost)
        issues.extend(problems)
        issues.extend(self._wayback_issues())
        choice = self.draft.imagery
        mosaic = self.imagery.get_mosaic(choice.mosaic_id) if choice and choice.kind == "my_imagery" else None
        if mosaic is not None and not choice.image_ids and self._empty_collection(mosaic):
            issues.append(Issue("imagery", f"“{mosaic.name}” has no images, so it can't be processed. Add images "
                                           "to it in Mapflow Web, or choose other imagery."))
            # chosen without the picker (a scenario's default, Run again, images deleted in Mapflow Web):
            # the form's issue is easy to miss, so say it once in the message bar too
            if self._empty_warned != mosaic.id:
                self._empty_warned = mosaic.id
                self._refuse_empty(mosaic)
        else:
            self._empty_warned = None
        return issues

    def _imagery_rows(self, status: Optional[UserStatus], credits_billing: bool,
                      offers: Optional[List[TileOffer]] = None):
        """My imagery first, then the basemap providers (zoom z17–z21, the scenario's zoom marked), then an image
        chosen in the catalog search (its zoom follows the image's resolution, as in the current plugin), then the
        tile layers of the QGIS project. The catalog row has no group: it goes before the tile layers, so the
        heading "QGIS tile layers" has only tile layers below it."""
        if offers is None:
            offers = self._tile_offers()
        rows = []
        choice = self.draft.imagery
        selected = None
        recommended = self.preferred_zoom or recommended_zoom(self.catalogue.get(self.draft.scenario_id))
        if self.imagery.mosaics:
            mine = choice.kind == "my_imagery" if choice else False
            mosaic = (self.imagery.get_mosaic(choice.mosaic_id) if mine
                      else (self.last_mosaic() or self.imagery.mosaics[0]))
            meta = "Your own GeoTIFF collections"
            if mosaic is not None:
                image = self.imagery.get_image(mosaic.id, choice.image_ids[0]) if mine and choice.image_ids else None
                if mine and choice.image_ids:
                    detail = image.filename if image else "one image"
                else:
                    detail = image_count_text(mosaic) or "whole collection"
                meta = f"{mosaic.name} · {detail}"
            rows.append(ImageryRow(key="mosaic", title="My imagery", meta=meta, pick="Choose…",
                                   price="Free" if credits_billing else "", previewable=True,
                                   previewing=self._previewing(choice) if mine else None))
            if mine:
                selected = "mosaic"
        else:
            # No collections yet: the row still shows, so the upload is found where imagery is chosen
            uploading = self.uploading is not None
            meta = f"Uploading… {self.uploading}%" if uploading else "Upload a GeoTIFF to process your own imagery"
            rows.append(ImageryRow(key="mosaic", title="My imagery", meta=meta,
                                   pick="" if uploading else "Add imagery…",
                                   price="Free" if credits_billing else ""))
        for provider in (status.data_providers if status else []):
            row, chosen = self._provider_row(provider, choice, self.provider_zoom.get(provider.name), recommended,
                                             credits_billing, preview=True)
            rows.append(row)
            if chosen:
                selected = rows[-1].key
        rows.append(self._wayback_row(choice, credits_billing))
        if choice and choice.kind == "wayback":
            selected = "wayback"
        if self.chosen_image:
            image = self.chosen_image
            details = [f"{image.acquired.day} {image.acquired:%b %Y}" if image.acquired else "",
                       f"cloud {image.cloud:.0f}%" if image.cloud is not None else "",
                       (f"z{image.zoom} · of that processing" if image is self._restored_image
                        else f"z{image.zoom} from the image resolution") if image.zoom else ""]
            rows.append(ImageryRow(key="catalog", title=self._catalog_choice(image).label,
                                   meta=" · ".join(t for t in details if t) or "From search",
                                   price="In estimate" if credits_billing else "", removable=True,
                                   previewable=self.imagery.get_result(image.key) is not None,
                                   previewing=self._previewing(choice) if choice and choice.kind == "catalog"
                                   else None))
            if choice and choice.kind == "catalog":
                selected = "catalog"
        for offer in offers:
            row, chosen = self._tile_row(offer, choice, self.tile_zoom.get(offer.layer_id), credits_billing)
            rows.append(row)
            if chosen:
                selected = rows[-1].key
        return rows, selected

    def _provider_row(self, provider, choice: Optional[ImageryChoice], stored_zoom: Optional[int],
                      recommended: Optional[int], credits_billing: bool, preview: bool):
        """(the row of a data provider, whether `choice` is it). `stored_zoom`: the zoom last chosen for the row."""
        chosen = bool(choice and choice.kind == "provider" and choice.provider.name == provider.name)
        zoom = choice.zoom if chosen else provider.nearest_zoom(stored_zoom if stored_zoom is not None
                                                                else recommended)
        price = provider.price_at(zoom)
        star = recommended if recommended in provider.zooms else None
        meta = _zoom_meta(zoom)
        if star and zoom == star:
            meta += " · recommended"
        note = f"z{star} recommended" if star and zoom != star else ""
        row = ImageryRow(key=f"provider:{provider.name}", title=provider.display_name, meta=meta, note=note,
                         price=(f"+{formatting.per_km2(price)}" if price else "Free") if credits_billing else "",
                         zooms=provider.zooms, zoom=zoom, recommended_zoom=star,
                         previewable=bool(provider.preview_url) and preview,
                         previewing=self._previewing(choice) if chosen and preview else None)
        return row, chosen

    def _wayback_row(self, choice: Optional[ImageryChoice], credits_billing: bool) -> ImageryRow:
        """Esri Wayback, next to the basemaps (spec/002_G § One image). Its dates go under it once chosen."""
        image = choice.wayback if choice and choice.kind == "wayback" else None
        meta = (f"{day_text(image.captured) or 'Image of that run'} · zoom {image.zoom}" if image
                else "Esri's archive of World Imagery: choose a capture date")
        return ImageryRow(key="wayback", title="Esri Wayback", meta=meta, price="Free" if credits_billing else "",
                          previewable=image is not None, previewing=self._previewing(choice) if image else None)

    def _tile_row(self, offer: TileOffer, choice: Optional[ImageryChoice], stored_zoom: Optional[int],
                  credits_billing: bool):
        """(the row of a QGIS tile layer, whether `choice` is it)."""
        if not offer.usable:
            return ImageryRow(key=f"tile:{offer.layer_id}", title=offer.name, meta=offer.reason,
                              group=TILE_GROUP, disabled=True), False
        zooms = offer.params.zooms
        chosen = bool(choice and choice.kind == "tile" and choice.tile_layer_id == offer.layer_id)
        zoom = choice.zoom if chosen else nearest_zoom(zooms, stored_zoom)
        meta = f"zoom {zooms[0]}–{zooms[-1]}" + (f" · {_zoom_meta(zoom)}" if _zoom_meta(zoom) else "")
        return ImageryRow(key=f"tile:{offer.layer_id}", title=offer.name, meta=meta,
                          price="In estimate" if credits_billing else "", zooms=list(zooms), zoom=zoom,
                          group=TILE_GROUP), chosen

    def _source_group_rows(self, index: int, status: Optional[UserStatus], credits_billing: bool,
                           offers: List[TileOffer]):
        """The rows of source `index` of a model with several sources: My imagery and the catalog image disabled
        (with the reason), the data providers, the QGIS tile layers. No preview eye. Returns (rows, selected)."""
        choice = self.draft.source(index)
        recommended = self.preferred_zoom or recommended_zoom(self.catalogue.get(self.draft.scenario_id))
        rows, selected = [], None
        rows.append(ImageryRow(key="mosaic", title="My imagery", meta=SEVERAL_SOURCES_HINT, disabled=True))
        for provider in (status.data_providers if status else []):
            key = f"provider:{provider.name}"
            row, chosen = self._provider_row(provider, choice, self.source_zoom.get((index, key)), recommended,
                                             credits_billing, preview=False)
            rows.append(row)
            if chosen:
                selected = key
        if self.chosen_image:
            rows.append(ImageryRow(key="catalog", title=self._catalog_choice(self.chosen_image).label,
                                   meta=SEVERAL_SOURCES_HINT, disabled=True))
        for offer in offers:
            row, chosen = self._tile_row(offer, choice, self.source_zoom.get((index, f"tile:{offer.layer_id}")),
                                         credits_billing)
            rows.append(row)
            if chosen:
                selected = row.key
        return rows, selected

    def _source_groups(self, status: Optional[UserStatus], credits_billing: bool, offers: List[TileOffer],
                       issues: List[Issue]) -> List[SourceGroupView]:
        """One group per source in index order, titled with the WD's label. A group's error is the first imagery
        issue about its source."""
        groups = []
        for index in range(self.draft.source_count):
            rows, selected = self._source_group_rows(index, status, credits_billing, offers)
            # An issue about two groups (the same imagery twice) shows once, under the later one
            error = next((i.text for i in issues if i.field == "imagery" and i.sources and index == max(i.sources)),
                         "")
            groups.append(SourceGroupView(self.draft.model.source_title(index), rows, selected, error))
        return groups

    def _previewing(self, choice: Optional[ImageryChoice]) -> Optional[bool]:
        """Whether the eye shows the chosen imagery's preview as on the map (None: no preview layer)."""
        key = self._preview_key(choice)
        return bool(self.layers.previews(key)) if key else None

    def _cost_view(self, status: Optional[UserStatus]) -> CostView:
        estimate = self.draft.estimate()
        if not status or status.billing is BillingType.none:
            return CostView(value="", formula="")
        if status.billing is BillingType.area:
            if not self.draft.aoi:
                return CostView(value="—", balance=f"{formatting.km2(status.remaining_area_km2)} left on your plan")
            area = self.draft.processed_area.area_km2      # for My imagery, the part inside the imagery
            left = status.remaining_area_km2 - area
            return CostView(value=formatting.km2(area), balance=f"{formatting.km2(max(left, 0))} left after this run")
        view = CostView(show_top_up=True)
        if estimate is None:
            view.balance = f"Balance: {status.remaining_credits:,} credits"
            return view
        parts = [f"{formatting.rate(estimate.model_price)} model"]
        if estimate.options_price:
            parts.append(f"{formatting.rate(estimate.options_price)} options")
        if estimate.imagery_price is not None:
            parts.append(f"{formatting.rate(estimate.imagery_price)} imagery")
        elif self.draft.imagery:
            parts.append("imagery")
        view.formula = f"{formatting.km2(estimate.billed_km2)} × ({' + '.join(parts)}) cr/km², rounded up"
        cost = self.server_cost if self.server_cost is not None else estimate.credits
        if cost is None:
            view.value = "…" if self.draft.imagery else "—"
        else:
            view.value = f"{'' if self.server_cost is not None else '≈ '}{cost:,} credits"
            view.balance = f"Balance after run: {status.remaining_credits - cost:,} credits"
        if self.cost_error:
            view.formula = self.cost_error
        if self.draft.source_count > 1 and self.cost_details is not None:
            titles = [day_text(c.wayback.captured) if c is not None and c.wayback else self.draft.model.source_title(i)
                      for i, c in enumerate(self.draft.source_choices())]
            view.by_source = formatting.cost_lines_by_source(titles, self.cost_details)
        return view

    def _maybe_request_cost(self, issues, status: Optional[UserStatus]) -> None:
        if not status or status.billing is not BillingType.credits:
            return
        blocking = [i for i in issues if i.field != "account" and i.code != WAITING]
        if blocking or not self.session.project:
            return
        area = self.draft.processed_area          # for My imagery, the part inside the imagery
        key = (self.draft.model.id, tuple(sorted(self.draft.options)), area.area_km2,
               str(area.geometry)[:200], tuple(c.identity for c in self.draft.source_choices()))
        if key == getattr(self, "_cost_key", None):
            return
        self._cost_key = key
        self.server_cost, self.cost_details, self.cost_error = None, None, ""
        self.cost_token += 1
        self.processings.request_cost(self.draft, self.cost_token)

    @guarded
    def on_cost(self, token: int, value, error: str) -> None:
        if token != self.cost_token:
            return
        self.server_cost = value
        self.cost_details = None
        self.cost_error = self._cost_error_text(error) if error else ""
        self.refresh_run(keep_name=True)

    @guarded
    def on_cost_details(self, token: int, details: Optional[CostDetails], error: str) -> None:
        """The answer of a model with several sources: the total is the cost, the parts are shown per source."""
        if token != self.cost_token:
            return
        self.cost_details = details
        self.server_cost = details.total if details is not None else None
        self.cost_error = self._cost_error_text(error) if error else ""
        self.refresh_run(keep_name=True)

    def _cost_error_text(self, error: str) -> str:
        """Mapflow's answer when the chosen imagery is gone (a deleted collection, a catalog image no longer
        sold, a source taken off the plan) is a raw 404 from its data catalog: said here in words instead."""
        lowered = error.lower()
        if "not found" not in lowered and "404" not in lowered and "notfound" not in lowered:
            return f"Cost check: {error}"
        if self.draft.source_count > 1:
            return "A chosen imagery source is no longer available. Check each image."
        kind = self.draft.imagery.kind if self.draft.imagery else ""
        return {"my_imagery": "This My imagery collection or image is no longer there. Choose the imagery again.",
                "catalog": "This catalog image is no longer available. Search the catalog and choose another.",
                "provider": "This imagery source is no longer available to you. Choose another one.",
                "tile": "Mapflow can't read this tile layer any more. Choose the imagery again."
                }.get(kind, "The chosen imagery is no longer available. Choose the imagery again.")

    # ---------- run ----------

    @guarded
    def run(self) -> None:
        project, status = self.session.project, self.session.status
        issues = self._issues(project, status)
        if issues or self.starting:
            return
        credentials, skip_alert = None, False
        choice = self.draft.imagery
        if self.draft.source_count > 1:
            credentials, skip_alert = self._several_credentials()
            if credentials is None:
                return
        elif choice is not None and choice.kind == "tile" and choice.tile_params.has_login:
            # The login leaves the machine with the processing: the user agrees first, unless they chose not to be
            # asked again. Cancel changes nothing.
            if not self.settings.flag(SKIP_TILE_LOGIN_ALERT):
                send, skip_alert = self._ask_tile_login(choice.tile_name)
                if not send:
                    return
            credentials = self.layers.tile_credentials(choice.tile_layer_id)
            if credentials is None:
                self.notify(f"The login of the layer “{choice.tile_name}” could not be read.",
                            Qgis.MessageLevel.Warning)
                return
        self.starting = True
        self.content.run.set_issues([], busy=True)
        self._link_model(project)
        self.processings.start(self.draft, credentials)
        if skip_alert:
            # Stored last: a login that could not be read sends nothing, so it must not turn the alert off
            self.settings.setValue(SKIP_TILE_LOGIN_ALERT, True)

    def _link_model(self, project) -> None:
        """A model the open project doesn't list joins it on Run, as Mapflow Web adds it when it is chosen. Mapflow
        runs it either way (it finds the model among all of the user's), but linked, the project shows it with its
        other models next time. Who may not change the project's models is told nothing: the run goes on."""
        model = self.draft.model
        if model is None or project is None or is_linked(model, project.models):
            return

        def linked(_answer) -> None:
            if not is_linked(model, project.models):
                project.models.append(model)

        self.api.link_model(project.id, model.id, linked, lambda _error: None)

    def _several_credentials(self) -> Tuple[Optional[Dict[int, Tuple[str, str]]], bool]:
        """The logins of the tile layers of a model with several sources, {source index: (login, password)}, and
        whether the user chose not to be asked again. One alert per layer with a login; cancel (or a login that
        can't be read) gives None and nothing starts."""
        found: Dict[int, Tuple[str, str]] = {}
        skip_alert = False
        for index, choice in enumerate(self.draft.source_choices()):
            if choice is None or choice.kind != "tile" or not choice.tile_params.has_login:
                continue
            if not self.settings.flag(SKIP_TILE_LOGIN_ALERT):
                send, skip = self._ask_tile_login(choice.tile_name)
                if not send:
                    return None, False
                skip_alert = skip_alert or skip
            login = self.layers.tile_credentials(choice.tile_layer_id)
            if login is None:
                self.notify(f"The login of the layer “{choice.tile_name}” could not be read.",
                            Qgis.MessageLevel.Warning)
                return None, False
            found[index] = login
        return found, skip_alert

    @guarded
    def on_started(self, processing: Optional[Processing]) -> None:
        self.starting = False
        # the next run gets its own name; this one's name and description went with it
        self.draft.name, self.draft.name_edited, self.draft.description = "", False, ""
        self.refresh_run()
        self.session.refresh_status()
        name = processing.name if processing else self.draft.effective_name()
        self.notify(f"“{name}” started. It's in Processings; we'll tell you when it's done.", Qgis.MessageLevel.Success)
        self.content.go(PROCESSINGS)
        if processing:
            self.content.processings.expand(processing.id)

    @guarded
    def on_start_failed(self, text: str) -> None:
        self.starting = False
        self.refresh_run(keep_name=True)
        self.content.run.issues.set("error", text)
        self.notify(f"The processing didn't start: {text}", Qgis.MessageLevel.Critical, duration=10)

    # ---------- processings ----------

    @guarded
    def on_processings(self, items) -> None:
        self.render_processings()
        running = [p for p in items if p.is_running]
        percent = int(sum(p.percent for p in running) / len(running)) if running else 0
        self.content.set_running(len(running), percent)

    def render_processings(self) -> None:
        project = self.session.project
        in_map = self.results.in_map()
        p = self.processings
        searching = p.viewing                       # a search, or another order than newest first
        known = [*p.items, *p.found, *([p.opened] if p.opened else [])]
        busy = {x.id for x in known if self.results.is_busy(x.id)}
        self.content.processings.mosaic_names = self.imagery.mosaic_names()
        self.content.processings.ratings = {**{x.id: x.rating for x in known if x.rating}, **self._ratings()}
        # The page shows the matches while a search is on. The Start tab reads the full listing, which stays loaded;
        # the notices come from every list the poll watches.
        shown = (p.found, p.found_total, p.found_loading, p.found_loading_more, p.found_loaded,
                 p.found_failed) if searching else (p.items, p.total, p.loading, p.loading_more, p.loaded,
                                                    p.load_failed)
        self.content.processings.set_items(shown[0], in_map, busy, project.role.can_manage if project else False,
                                           loading=shown[2], total=shown[1], loading_more=shown[3],
                                           loaded=shown[4], failed=shown[5],
                                           can_run=project.role.can_run if project else False,
                                           terms=p.terms, opened=None if p.terms else p.opened, planned=p.planned)
        self.content.start.set_recent(project.title if project else "", p.items, in_map)

    @guarded
    def on_finished(self, processing: Processing) -> None:
        self.session.refresh_status()
        auto = self.settings.flag("auto_load", True) and processing.id in self.processings.started_here
        if auto:
            self.results.add_to_map(processing)
            self.notify(f"“{processing.name}” is ready. Adding the results to the map…", Qgis.MessageLevel.Success)
        else:
            self.notify(f"“{processing.name}” is ready.", Qgis.MessageLevel.Success,
                        action=("Add to map", lambda: self.results.add_to_map(processing)))

    @guarded
    def on_failed(self, processing: Processing) -> None:
        self.notify(f"“{processing.name}” failed. See the reason in Processings.", Qgis.MessageLevel.Warning,
                    action=("Show", lambda: self.open_processing(processing.id)))

    @guarded
    def open_processing(self, processing_id: str) -> None:
        """"Show" in a notice: the processing's card, fetched by id when it is not on the loaded pages."""
        self.content.go(PROCESSINGS)
        fetching = self.processings.open(processing_id)
        self.content.processings.expand(processing_id, fetching=fetching)    # this clears the search field

    @guarded
    def add_to_map(self, processing_id: str) -> None:
        processing = self.processings.get(processing_id)
        if processing:
            self.results.add_to_map(processing)

    @guarded
    def on_results_loaded(self, processing_id: str, layer_ids) -> None:
        processing = self.processings.get(processing_id)
        name = processing.name if processing else "Results"
        where = "" if self.results.mode == "tiles" else f" Files are in {self.results.output_dir}."
        self.notify(f"“{name}” is on the map, in the Mapflow group.{where}", Qgis.MessageLevel.Success)
        self.compare_images(processing_id)
        self.render_processings()

    @guarded
    def show_on_map(self, processing_id: str) -> None:
        self.layers.zoom_to(self.layers.layers_for(processing_id))
        self.compare_images(processing_id)

    def compare_images(self, processing_id: str) -> None:
        """The map now shows this processing. For change detection it is split between the two images, as in
        Mapflow Web; for another one, a split that an earlier processing left ends."""
        pair = self.layers.compared_layers(processing_id)
        if pair is None:
            self.compare.close()
            return
        self.layers.raise_compared(pair, processing_id)
        self.layers.switch_on(pair)
        self.compare.open(*pair, tuple(layer.customProperty(config.CAPTION_PROPERTY) for layer in pair))

    @guarded
    def on_results_failed(self, processing_id: str, text: str) -> None:
        self.notify(text, Qgis.MessageLevel.Warning, duration=10)
        self.render_processings()

    @guarded
    def save_geojson(self, processing_id: str) -> None:
        processing = self.processings.get(processing_id)
        if not processing:
            return
        from .qgis_bridge.layers import safe_filename
        suggested = self.results.output_dir / f"{safe_filename(processing.name)}.geojson"
        path, _ = QFileDialog.getSaveFileName(self.content, "Save results as GeoJSON", str(suggested),
                                              "GeoJSON (*.geojson)")
        if path:
            self.results.save_geojson(processing, path,
                                      lambda saved: self.notify(f"Saved to {saved}", Qgis.MessageLevel.Success))

    @guarded
    def restart(self, processing_id: str) -> None:
        project, processing = self.session.project, self.processings.get(processing_id)
        # The button is hidden otherwise: this stops a stale signal, or a status that changed since the last render
        if project and project.role.can_run and processing and processing.status.can_restart:
            self.processings.restart(processing)

    @guarded
    def rename(self, processing_id: str) -> None:
        processing = self.processings.get(processing_id)
        if not processing:
            return
        dialog = RenameDialog(processing.name, processing.description or "", self.iface.mainWindow())
        if dialog.exec():
            name, description = dialog.values()
            if name and (name, description) != (processing.name, processing.description or ""):
                self.processings.rename(processing, name, description)

    @guarded
    def move_processing(self, processing_id: str) -> None:
        """“Move to another project…”: the user picks one of their projects, and PUT /processings/{id} links the
        processing to it. It leaves the open project's list once Mapflow has moved it; its layers stay on the map."""
        processing = self.processings.get(processing_id)
        project = self.session.project
        if not processing or not project or not project.role.can_manage:
            return
        dialog = MoveDialog(processing.name, project.id, self.iface.mainWindow(), home=self.session.default_project)

        def load(query: str, offset: int = 0) -> None:
            if self._move_request:
                self.api.abort(self._move_request)

            def done(projects, total) -> None:
                self._move_request = 0
                if dialog.search.text().strip() == query:
                    dialog.set_projects(projects, total, append=offset > 0)

            def failed(error) -> None:
                self._move_request = 0
                if error.kind != "auth":
                    dialog.set_failed(error.message)

            self._move_request = self.api.projects_page(self.session.email, done, failed, query=query,
                                                        offset=offset, limit=config.PROJECTS_PAGE_SIZE)

        dialog.queryChanged.connect(guarded(load))
        dialog.moreRequested.connect(guarded(lambda offset: load(dialog.search.text().strip(), offset)))
        load("")
        accepted = dialog.exec()
        dialog.stop()
        if self._move_request:
            self.api.abort(self._move_request)
            self._move_request = 0
        target = dialog.chosen() if accepted else None
        dialog.deleteLater()
        if target is None:
            return

        def moved(item: Processing, to) -> None:
            where = HOME if to.is_default else f"“{to.name}”"
            self.notify(f"“{item.name}” is moved to {where}.", Qgis.MessageLevel.Success,
                        action=(f"Open {HOME}" if to.is_default else "Open project",
                                lambda: self.session.select_project(to.id)))

        self.processings.move(processing, target, moved)

    @guarded
    def delete(self, processing_id: str) -> None:
        processing = self.processings.get(processing_id)
        if not processing:
            return
        answer = QMessageBox.question(self.content, "Delete processing",
                                      f"Delete “{processing.name}” and its results from Mapflow? "
                                      "Layers already in this QGIS project stay.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.processings.delete(processing)

    @guarded
    def rate(self, processing_id: str, value: int) -> None:
        """A star was clicked: nothing is sent until the feedback form is."""
        processing = self.processings.get(processing_id)
        if not processing:
            return
        dialog = FeedbackDialog(processing.name, value, self.content)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            rating, comment = dialog.values()
            self.processings.rate(processing, rating, comment)
        else:
            self.render_processings()           # the stars go back to what was sent before

    @guarded
    def on_rated(self, processing_id: str, rating: int) -> None:
        ratings = self._ratings()
        ratings[processing_id] = rating
        self.settings.setValue("ratings", json.dumps(dict(list(ratings.items())[-500:])))
        self.render_processings()
        self.notify("Thanks! Your feedback helps us improve the models.", Qgis.MessageLevel.Success, duration=3)

    def _ratings(self) -> Dict[str, int]:
        """Ratings sent from this computer: Mapflow keeps them but doesn't send them back with the list."""
        try:
            stored = json.loads(self.settings.value("ratings", "{}") or "{}")
        except (TypeError, ValueError):
            stored = {}
        return {str(k): int(v) for k, v in stored.items() if str(v).isdigit()} if isinstance(stored, dict) else {}

    @guarded
    def open_in_web(self, processing_id: str) -> None:
        processing = self.processings.get(processing_id)
        project = processing.project_id if processing and processing.project_id else (
            self.session.project.id if self.session.project else "")
        url = (f"{self.session.config.web_url}/projects/{project}?processing={processing_id}" if project
               else self.session.config.web_url)
        QDesktopServices.openUrl(QUrl(url))

    @guarded
    def open_planned(self, planned_id: str) -> None:
        """Open the planned search in Mapflow Web."""
        row = next((x for x in self.processings.planned if x.id == planned_id), None)
        project = row.project_id if row and row.project_id else (
            self.session.project.id if self.session.project else "")
        web = self.session.config.web_url
        url = f"{web}/projects/{project}?processing={planned_id}" if project else web
        QDesktopServices.openUrl(QUrl(url))

    @guarded
    def download_aoi(self, processing_id: str) -> None:
        """The processing's area from Mapflow, saved as GeoJSON and added to the map."""
        processing = self.processings.get(processing_id)
        if not processing:
            return
        folder = self.results.output_dir
        safe = "".join(ch if ch.isalnum() or ch in " -_." else "_" for ch in processing.name).strip() or "area"
        path, _ = QFileDialog.getSaveFileName(self.content, "Download the processing's area",
                                              str(Path(folder) / f"{safe} · area.geojson"), "GeoJSON (*.geojson)")
        if not path:
            return

        def save(collection: dict) -> None:
            if not collection.get("features"):
                self.notify("Mapflow sent no area for this processing.", Qgis.MessageLevel.Warning)
                return
            for feature in collection["features"]:
                feature.setdefault("properties", {})["processing"] = processing.name
            Path(path).write_text(json.dumps(collection), encoding="utf-8")
            layer = QgsVectorLayer(path, f"Area · {processing.name}", "ogr")
            if layer.isValid():
                layer.loadNamedStyle(str(config.RESOURCES / "styles" / "aoi.qml"))
                self.layers.add(layer)
                self.layers.zoom_to([layer])
            self.notify(f"The area is saved to {path} and added to the map.", Qgis.MessageLevel.Success)

        self.api.processing_aois(processing.id, save,
                                 lambda error: self.notify(f"The area didn't download: {error.message}",
                                                           Qgis.MessageLevel.Warning))

    @guarded
    def duplicate(self, processing_id: str) -> None:
        """Run again: same model, options and imagery; the saved area comes back as a layer."""
        processing = self.processings.get(processing_id)
        project = self.session.project
        if not processing or not project:
            return
        model = self._model(project, processing.model_id) or next(
            (m for m in self._models(project) if m.name == processing.model_name), None)
        self.draft.model = model
        self.draft.options = set(processing.enabled_blocks) & {b.name for b in model.options} if model else set()
        # What can't be set again, said once, in words: the form shows each step it left empty
        gone: List[str] = []
        if model is None:
            gone.append(f"the model “{plain(processing.model_name) or 'of that run'}” is no longer in this project")
        else:
            dropped = sorted(set(processing.enabled_blocks) - {b.name for b in model.blocks})
            if dropped:
                gone.append(f"{'option' if len(dropped) == 1 else 'options'} {', '.join(dropped)} "
                            f"{'is' if len(dropped) == 1 else 'are'} no longer available, so the run goes without")
        match = scenario_for_model(self.catalogue, model, list(self.draft.options)) if model else None
        self.draft.scenario_id = match.id if match else None
        # The imagery and the area of the form before are never kept: a run on them would be paid for and
        # wrong. Whatever can't be restored stays empty until the user chooses it.
        self._restoring += 1
        restoring = self._restoring
        self.draft.imagery = None
        self.draft.extra_imagery = []
        self.wayback_picks.clear()
        self._wayback_restored.clear()
        source = processing.sources[0].info if processing.is_multi_source else processing.source
        several = bool(model and processing.is_multi_source and model.source_count == len(processing.sources))
        if processing.is_multi_source and not several:
            # the model is gone or has another number of sources: only the first one comes back
            gone.append("the other sources can't be chosen again here")
        if several and self.draft.change_detection:
            # Change detection runs on two dates of Esri Wayback (spec/002_G § Change detection)
            for index, item in enumerate(processing.sources):
                reason = (self._restore_wayback(index, item.info) if item.info.is_wayback
                          else "change detection runs on two dates of Esri Wayback")
                if reason:
                    gone.append(f"image {index + 1}: {reason}")
        elif several:
            for index, item in enumerate(processing.sources):
                reason = (self._restore_source(index, item.info) if item.info.kind in ("provider", "custom")
                          else "its imagery can't be chosen again here")
                if reason:
                    gone.append(f"source {model.source_title(index)}: {reason}")
        elif source.is_wayback:
            reason = self._restore_wayback(0, source)
            if reason:
                gone.append(reason)
        elif source.kind in ("provider", "custom"):
            reason = self._restore_source(0, source)
            if reason:
                gone.append(reason)
        elif source.kind == "my_imagery" and (source.mosaic_id or source.image_ids):
            self._restore_my_imagery(source.mosaic_id, source.image_ids[0] if source.image_ids else None,
                                     restoring)
        elif source.kind == "catalog" and source.image_ids and source.image_ids[0]:
            # The run form's imagery row is built from the chosen image, so it is set with the draft's imagery
            self.chosen_image = self._restored_catalog_image(source)
            self.draft.imagery = self._catalog_choice(self.chosen_image)
            self.render_search_results()
        else:
            gone.append("its imagery can't be chosen again here")
        if self.chosen_image is not None and (self.draft.imagery is None or self.draft.imagery.kind != "catalog"):
            # The row of the catalog image of an earlier Run again (or search) must not stay when the imagery
            # restored is something else: one click would run this processing on that image
            self.chosen_image = self._restored_image = None
            self.render_search_results()
        self._imagery_to_choose = self.draft.imagery is None
        if gone:
            # My imagery is restored later (its collection may need looking up) and says so itself
            what = "the imagery" if self.draft.imagery is None and source.kind != "my_imagery" else "what's missing"
            self.notify(f"Run again “{processing.name}”: " + "; ".join(gone) + f". Choose {what} in the form.",
                        Qgis.MessageLevel.Warning, duration=10)
        self.draft.name, self.draft.name_edited = processing.name, True

        # The area comes from Mapflow, not from the map: the layer it was drawn on may be gone or changed.
        # Until it arrives the form has no area, so the run can't start on whatever area was set before.
        self._watch_layer(None)
        self.draft.aoi = None

        def with_area(collection: dict):
            if restoring != self._restoring:
                return                                  # another Run again came after this one
            layer = aoi_tools.geojson_layer(collection, f"Area · {processing.name}")
            if layer is None:
                self.notify("Mapflow sent no area for this processing. Choose the area again.",
                            Qgis.MessageLevel.Warning)
            else:
                self.layers.add(layer)
                self.set_aoi_layer(layer)
                self.layers.zoom_to([layer])
            self.refresh_run()
            self.render_imagery_area()

        self.api.processing_aois(processing.id, with_area,
                                 lambda error: self.notify(f"The area didn't load: {error.message}",
                                                           Qgis.MessageLevel.Warning))
        self.content.open_run()
        self.refresh_run()

    def _restore_source(self, index: int, source: SourceInfo) -> str:
        """The imagery of source `index` of an earlier processing, as far as it is a data provider or a QGIS tile
        layer of this project: set in the draft, with its zoom remembered. Returns why it can't be, "" when it is."""
        status = self.session.status
        several = self.draft.source_count > 1
        if source.kind == "provider" and status:
            provider = next((p for p in status.data_providers if p.name == source.provider), None)
            if provider is None:
                return (f"the imagery source “{_provider_name(source.provider) or 'of that run'}” is no "
                        "longer available to you")
            zoom = source.zoom or provider.nearest_zoom(None)
            if several:
                self.source_zoom[(index, f"provider:{provider.name}")] = zoom
            else:
                self.provider_zoom[provider.name] = zoom
            self.draft.set_source(index, ImageryChoice.from_provider(provider, source.zoom))
            return ""
        if source.kind == "custom" and source.url:
            # The QGIS tile layer of the project with the same address and source type
            offer = match_offer(self._tile_offers(), source.url, source.source_type)
            if offer is None:
                return "its QGIS tile layer is not in this project"
            choice = ImageryChoice.from_tile(offer, source.zoom)
            if several:
                self.source_zoom[(index, f"tile:{offer.layer_id}")] = choice.zoom
            else:
                self.tile_zoom[offer.layer_id] = choice.zoom
            self.draft.set_source(index, choice)
            return ""
        return "its imagery can't be chosen again here"

    def _restore_my_imagery(self, mosaic_id: Optional[str], image_id: Optional[str], restoring: int,
                            image=None) -> None:
        """My imagery of an earlier processing: a whole collection, or one image (the API keeps only the
        image id then, so its collection is looked up). The image found that way isn't put in the collection's
        cached image list: that list would then look complete with one image in it."""
        if restoring != self._restoring:
            return                                      # another Run again came after this one
        if image_id and image is None:
            image = next((i for images in self.imagery.images.values() for i in images if i.id == image_id), None)
            if image is None:
                def found(found_image):
                    if found_image.mosaic_id:
                        self._restore_my_imagery(found_image.mosaic_id, image_id, restoring, found_image)
                    elif restoring == self._restoring:
                        self.notify("The image of that processing is no longer in My imagery. Choose the imagery.",
                                    Qgis.MessageLevel.Warning)

                def missing(_error):
                    if restoring == self._restoring:
                        self.notify("The image of that processing is no longer in My imagery. Choose the "
                                    "imagery.", Qgis.MessageLevel.Warning)
                self.api.mosaic_image(image_id, found, missing)
                return
        if image is not None:
            mosaic_id = image.mosaic_id or mosaic_id
        mosaic = self.imagery.get_mosaic(mosaic_id)
        if mosaic is None and mosaic_id:
            # Not on the loaded pages: asked for by id. Gone (404), it isn't chosen: the cost check and the run
            # would fail on Mapflow's side
            def found(_mosaic) -> None:
                self._restore_my_imagery(mosaic_id, image_id, restoring, image)

            def missing() -> None:
                if restoring == self._restoring:
                    self.notify("The My imagery collection of that processing is no longer there. Choose the "
                                "imagery.", Qgis.MessageLevel.Warning, duration=10)
                    self._imagery_to_choose = True
                    self.refresh_run()
            self.imagery.fetch_mosaic(mosaic_id, found, missing,
                                      lambda text: restoring == self._restoring and self.notify(
                                          f"The collection of that processing didn't load: {text}",
                                          Qgis.MessageLevel.Warning))
            return
        self.draft.imagery = ImageryChoice.from_mosaic(mosaic_id, mosaic.name if mosaic else "My imagery",
                                                       image_id, image.filename if image else "")
        self._imagery_to_choose = False
        self.refresh_run()

    # ---------- imagery tab ----------

    @guarded
    def open_search(self) -> None:
        self.content.go(IMAGERY)
        self.content.imagery.show_tab(imagery_tabs.SEARCH)
        self.render_imagery_area()

    def render_imagery_area(self) -> None:
        page = self.content.imagery
        aoi = self.draft.aoi
        page.set_layers([(layer.id(), layer.name()) for layer in aoi_tools.polygon_layers()],
                        aoi.layer_id if aoi else None)
        if aoi:
            parts = [_count(aoi.layer_features or aoi.polygons, "polygon")]
            if aoi.selected:
                parts.append(f"{_count(aoi.selected, 'polygon')} selected")
            parts.append(formatting.km2(aoi.area_km2))
            page.set_area(" · ".join(parts), True)
        else:
            page.set_area("Choose a layer, or use the map view.", False)
        self._follow_area_in_search()

    def _follow_area_in_search(self) -> None:
        """A search on the list follows its area: when the area changes (polygons selected or unselected on the
        area layer, another layer chosen), the same search runs again over the new area, once the selection
        has settled (shift-clicking several polygons is one search, not one for each click)."""
        aoi, searched = self.draft.aoi, self._searched_aoi
        if aoi is None or searched is None or aoi.geometry == searched:
            self._research_timer.stop()
            return
        self._research_timer.start()

    @guarded
    def _search_again(self) -> None:
        aoi = self.draft.aoi
        if aoi is None or self._searched_aoi is None or aoi.geometry == self._searched_aoi:
            return
        self._searching()
        self._searched_aoi = aoi.geometry
        if not self.imagery.search_area(aoi.geometry):
            self.content.imagery.set_searching(False)

    @guarded
    def clear_search(self) -> None:
        """Forget the search results and take their footprints off the map. An image already chosen
        for the run stays chosen."""
        self.imagery.clear_results()
        self._searched_aoi = None
        self._research_timer.stop()
        for layer in QgsProject.instance().mapLayersByName("Mapflow · search results"):
            QgsProject.instance().removeMapLayer(layer.id())
        self.iface.mapCanvas().refresh()            # else the footprints stay drawn until the map moves
        self.footprints = None
        self._pictures = {}
        self.content.imagery.forget_thumbnails()
        self.content.imagery.show_search_message("")
        self.render_search_results()

    @guarded
    def search(self, params: dict) -> None:
        if not self.draft.aoi:
            self.content.imagery.show_search_message("Set an area first.", "warn")
            return
        self._searching()
        self._searched_aoi = self.draft.aoi.geometry
        self._research_timer.stop()
        self.imagery.search(self.draft.aoi.geometry, params["date_from"], params["date_to"], params["max_cloud"],
                            params["min_off_nadir"], params["max_off_nadir"], params["product_types"],
                            params.get("min_coverage"), bool(params.get("hide_unavailable")))

    def _searching(self) -> None:
        self.content.imagery.set_searching(True)
        self.content.imagery.show_search_message("")
        self.content.imagery.forget_thumbnails()
        self._pictures = {}
        # Loaded tiles stay; one still loading may never answer (a sign-out aborts it): asked for again
        self._world_tiles = {url: tile for url, tile in self._world_tiles.items() if isinstance(tile, bytes)}

    @guarded
    def filter_search_types(self, product_types: list) -> None:
        """Mosaics or Scenes clicked: the results on the list follow, by the same search with that type. Before
        any search, the choice waits for "Search imagery"."""
        if self.imagery.types_differ(product_types or None):
            self._searching()
            self.imagery.search_types(product_types or None)

    @guarded
    def on_search_done(self, images, total: int) -> None:
        page = self.content.imagery
        page.set_searching(False)
        if not images:
            page.show_search_message("No images match. Widen the dates or allow more cloud cover.", "info")
        self.render_search_results()
        self._show_footprints()
        self._load_thumbnails(images)

    @guarded
    def more_results(self) -> None:
        self.imagery.search_more()
        self.render_search_results()

    @guarded
    def on_more_results(self, images, total: int) -> None:
        self.render_search_results()
        self._show_footprints()
        self._load_thumbnails(images)

    def _show_footprints(self) -> None:
        images = self.imagery.results
        features = [{"type": "Feature", "geometry": i.footprint,
                     "properties": {"id": i.key, "provider": i.provider,
                                    "date": i.acquired.isoformat() if i.acquired else None, "cloud": i.cloud}}
                    for i in images if i.footprint]
        self.footprints = self.layers.footprints_layer({"type": "FeatureCollection", "features": features})

    def _load_thumbnails(self, images) -> None:
        for image in images:
            if not image.preview_url or self.content.imagery.has_thumbnail(image.key):
                continue
            if self._picture_preview(image):
                # Silent on purpose: a missing picture leaves the card's placeholder, and a line for each card of
                # the list would bury the list's own message. Http logs the failure.
                self.api.preview(image.preview_url,
                                 lambda data, key=image.key: self._set_thumb(key, data), lambda _e: None)
            elif image.preview_type in ("xyz", "tms"):
                # A tiled preview (ArcGIS): its whole-world tile, so the card isn't empty (as Mapflow Web does)
                self._world_tile(re.sub(r"\{-?[xyz]\}", "0", image.preview_url), image.key)

    def _world_tile(self, url: str, key: str) -> None:
        """The 0/0/0 tile as a result's thumbnail. Results of one provider share it: asked for once, and
        every card waiting for it gets it."""
        known = self._world_tiles.get(url)
        if isinstance(known, bytes):
            self._set_thumb(key, known, keep=False)
            return
        if known is not None:                       # on its way
            known.append(key)
            return
        self._world_tiles[url] = [key]

        def done(data: bytes) -> None:
            waiting = self._world_tiles.get(url)
            self._world_tiles[url] = data
            for waiting_key in waiting if isinstance(waiting, list) else []:
                self._set_thumb(waiting_key, data, keep=False)

        self.api.preview(url, done, lambda _e: self._world_tiles.pop(url, None))

    @staticmethod
    def _picture_preview(image: CatalogImage) -> bool:
        return image.preview_type in ("png", "jpg", "jpeg", "")

    def _set_thumb(self, image_id: str, data: bytes, keep: bool = True) -> None:
        """`keep`: the picture is also what the eye puts on the map."""
        pixmap = QPixmap()
        if pixmap.loadFromData(data):
            if keep:
                self._pictures[image_id] = data
            self.content.imagery.set_thumbnail(image_id, pixmap)

    def _search_previewing(self) -> set:
        return {i.key for i in self.imagery.results if self.layers.previews(f"catalog:{i.key}")}

    def render_search_results(self) -> None:
        self.content.imagery.set_results(self.imagery.results, self.imagery.total,
                                         self.chosen_image.key if self.chosen_image else None,
                                         self._search_previewing(), self.imagery.loading_more)

    @guarded
    def on_search_failed(self, text: str) -> None:
        self.content.imagery.set_searching(False)
        too_large = search_area_text(text)
        if too_large:
            self.content.imagery.show_search_message(too_large, "warn",
                                                     ("Open Mapflow Web", self.session.config.links.web))
        else:
            self.content.imagery.show_search_message(text, "error")

    @guarded
    def show_image(self, image_key: str) -> None:
        """The eye on a search result (by CatalogImage.key): its preview on the map (or off, if it is there),
        and its footprint selected and zoomed to."""
        image = self.imagery.get_result(image_key)
        layer = getattr(self, "footprints", None)
        if image is None:
            return
        key = f"catalog:{image.key}"
        shown = self.layers.previews(key)
        if shown:
            self.layers.remove(shown)                   # the eyes follow through layersRemoved
            return
        if layer is not None:
            try:
                ids = [f.id() for f in layer.getFeatures() if f["id"] == image_key]
                layer.selectByIds(ids)
                if ids:
                    self.iface.mapCanvas().zoomToSelected(layer)
            except RuntimeError:
                pass
        name = f"Preview · {_provider_name(image.provider)} {image.id[:8]}" + \
            (f" · z{image.zoom}" if image.key != image.id else "")
        if image.parts:
            self._preview_parts(image, key, name)
        elif image.preview_url and image.preview_type in ("xyz", "tms"):
            url = image.preview_url.replace("{y}", "{-y}") if image.preview_type == "tms" else image.preview_url
            preview = self.layers.tile_raster(url, name)
            if preview:
                self.layers.add(preview, position=len(self.layers.group().children()), preview=key)
        elif image.preview_url and self._picture_preview(image):
            def add(data: bytes) -> None:
                self._pictures[image.id] = data
                if self.layers.previews(key):
                    return
                picture = self.layers.picture_on_footprint(data, image.footprint, name, image.id)
                if picture is None:
                    self.notify("This image's preview can't be placed on the map.", Qgis.MessageLevel.Info)
                    return
                self.layers.add(picture, position=0, preview=key)   # on top: a preview is to be looked at

            data = self._pictures.get(image.id)
            if data:
                add(data)
            else:
                self.api.preview(image.preview_url, add,
                                 lambda error: self.notify(f"The preview didn't load: {error.message}",
                                                           Qgis.MessageLevel.Warning))

    def _preview_parts(self, image: CatalogImage, key: str, name: str) -> None:
        """A preview in several pictures, each on its own footprint (Roscosmos): all of them, as one layer."""
        pictures: Dict[int, bytes] = {}
        failed: List[str] = []

        def got(index: int, data: bytes) -> None:
            pictures[index] = data
            if len(pictures) < len(image.parts) or self.layers.previews(key):
                return
            layer = self.layers.pictures_on_footprints(
                [(pictures[i], footprint) for i, (_url, footprint) in enumerate(image.parts)], name, image.id)
            if layer is None:
                self.notify("This image's preview can't be placed on the map.", Qgis.MessageLevel.Info)
                return
            self.layers.add(layer, position=0, preview=key)

        def error(problem) -> None:
            if not failed:                          # one message, however many parts fail
                self.notify(f"The preview didn't load: {problem.message}", Qgis.MessageLevel.Warning)
            failed.append(problem.message)

        for index, (url, _footprint) in enumerate(image.parts):
            self.api.preview(url, lambda data, i=index: got(i, data), error)

    @guarded
    def use_image(self, image_key: str) -> None:
        image = self.imagery.get_result(image_key)
        if image is None:
            return
        self.chosen_image = image
        self.draft.imagery = self._catalog_choice(image)
        self.render_search_results()
        self.content.open_run()
        self.refresh_run()

    @guarded
    def on_mosaics(self, mosaics) -> None:
        self._render_mosaics()
        name = self._choose_uploaded
        if name and self.uploading is None:
            uploaded = [m for m in self.imagery.mosaics if m.name == name]
            if uploaded:
                self._choose_uploaded = None
                self.use_mosaic(max(uploaded, key=lambda m: str(m.created or "")).id)

    @guarded
    def on_mosaics_failed(self, text: str) -> None:
        """A listing nobody waited on failed: what was marked as waiting for it is cleared, so the control that
        set it works again."""
        self._choose_uploaded = self._select_in_picker = None
        if text:
            self.notify(text, Qgis.MessageLevel.Warning)

    def _show_storage_limits(self) -> None:
        limits = self.imagery.limits
        self.content.imagery.set_upload_limit(limits.max_upload_bytes or config.UPLOAD_LIMIT_BYTES)
        self.content.imagery.set_storage_usage(limits.storage_used_bytes, limits.storage_limit_bytes)

    @guarded
    def on_limits_failed(self, reason: str) -> None:
        """The account's upload limits didn't load. Uploads go on, with the built-in limits: the line says so."""
        self.notify(f"Your upload limits didn't load: {reason} The standard limits apply: "
                    f"{formatting.size_limit(config.UPLOAD_LIMIT_BYTES)} a file, "
                    f"{config.MAX_SIDE_PIXELS:,} px a side.", Qgis.MessageLevel.Warning)

    @guarded
    def on_images_failed(self, mosaic_id: str, text: str, tell: bool) -> None:
        """An image list did not load. A click that waited for it is cleared; the picker says so in its box."""
        if self._use_pending == mosaic_id:
            self._use_pending = None
        choice = self.draft.imagery
        if self._extent_pending and choice and choice.kind == "my_imagery" and choice.mosaic_id == mosaic_id:
            self._extent_pending = False
        picker = self.mosaic_picker
        if picker is not None and picker.current == mosaic_id:
            picker.set_images_failed(mosaic_id, text)
        if tell:
            self.notify(f"The images didn't load: {text}", Qgis.MessageLevel.Warning)
        self._mosaic_render.start()

    @guarded
    def on_project_gone(self, project_id: str, error) -> None:
        """The open project answered 403 or 404 (deleted or unshared): open the default one and say so."""
        project = self.processings.project
        name = project.name if project is not None and project.id == project_id else ""
        opened = self.session.open_default_project(project_id)
        self.notify(project_gone_text(name, opened), Qgis.MessageLevel.Warning, duration=10)

    def _show_mosaics(self, chosen: Optional[str]) -> None:
        """The My imagery tab's collections: the pages loaded, of all there are. With a search or another order
        on, the tab's own list (`view`) instead."""
        i = self.imagery
        if i.viewing:
            self.content.imagery.set_mosaics(i.view, chosen, i.view_total, i.view_loading,
                                             loaded=not i.view_loading and not i.view_failed, failed=i.view_failed,
                                             query=i.view_query)
            return
        self.content.imagery.set_mosaics(i.mosaics, chosen, i.mosaics_total, i.loading_mosaics,
                                         loaded=i.mosaics_loaded, failed=i.mosaics_failed)

    @guarded
    def _render_mosaics(self) -> None:
        choice = self.draft.imagery
        self._show_mosaics(choice.mosaic_id if choice and choice.kind == "my_imagery" else None)
        picker = self.mosaic_picker
        if picker is not None:
            listed = {m.id for m in picker.mosaics}
            select = self._select_in_picker
            new = next((m for m in self.imagery.mosaics if m.id == select or (m.id not in listed and m.name == select)),
                       None) if select else None
            changed = ({m.id for m in self.imagery.mosaics} != listed or picker.total != self.imagery.mosaics_total
                       or picker.loading != self.imagery.loading_mosaics
                       or picker.loaded != self.imagery.mosaics_loaded or picker.failed != self.imagery.mosaics_failed)
            if changed or new is not None:
                picker.set_collections(self.imagery.mosaics, picker.chosen_mosaic, picker.chosen_image,
                                       self.imagery.mosaics_total, self.imagery.loading_mosaics,
                                       loaded=self.imagery.mosaics_loaded, failed=self.imagery.mosaics_failed)
                if new is not None:
                    self._select_in_picker = None
                    picker.open_collection(new.id)
                elif picker.current and self.imagery.get_mosaic(picker.current) is None:
                    picker.open_collection(None)            # deleted (it may be on no loaded page otherwise)
            picker.update_counts()
        self.refresh_run(keep_name=True)

    @guarded
    def on_mosaic_images(self, mosaic_id: str, images) -> None:
        self._mosaic_render.start()
        if self._use_pending == mosaic_id:             # a collection was chosen before its images were known
            self._use_pending = None
            self.use_mosaic(mosaic_id)
        choice = self.draft.imagery
        if self._extent_pending and choice and choice.kind == "my_imagery" and choice.mosaic_id == mosaic_id:
            self.use_imagery_extent()
        picker = self.mosaic_picker
        if picker is not None and picker.current == mosaic_id:
            picker.set_images(mosaic_id, images)
            for image in images:
                if image.preview_s:
                    # Silent on purpose: a missing thumbnail leaves the placeholder; Http logs the failure
                    self.api.preview(image.preview_s, lambda data, iid=image.id: self._set_picker_thumb(iid, data),
                                     lambda _e: None)

    def _set_picker_thumb(self, image_id: str, data: bytes) -> None:
        pixmap = QPixmap()
        if self.mosaic_picker is not None and pixmap.loadFromData(data):
            self.mosaic_picker.set_thumbnail(image_id, pixmap)

    @guarded
    def pick_my_imagery(self) -> None:
        """My imagery's button on the run form: with collections, the picker; with none yet ("Add imagery…"),
        there is nothing to pick, so the My imagery tab, where uploads are."""
        if self.imagery.mosaics:
            self.open_mosaic_picker()
            return
        self.content.go(IMAGERY)
        self.content.imagery.show_tab(imagery_tabs.MINE)
        self._refresh_mosaics()

    @guarded
    def open_mosaic_picker(self, mosaic_id: Optional[str] = None) -> None:
        """Choose a My imagery collection, or one image of it."""
        if self._stopped:
            return
        self._refresh_mosaics()
        if self.mosaic_picker is None:
            picker = MosaicPicker(self.iface.mainWindow(), self.session.config.my_data_url)
            picker.collectionOpened.connect(guarded(lambda mid: self.imagery.load_images(mid, waiting=True)))
            picker.chosen.connect(self._mosaic_chosen)
            picker.showRequested.connect(self.show_mosaic)
            picker.uploadRequested.connect(guarded(lambda target: self.upload(target or None)))
            picker.layerUploadRequested.connect(
                guarded(lambda ids, target: self.upload_layers(ids, mosaic_id=target or None)))
            picker.createRequested.connect(self.create_collection)
            picker.renameCollectionRequested.connect(self.rename_collection)
            picker.deleteCollectionRequested.connect(self.delete_collection)
            picker.downloadImageRequested.connect(self.download_image)
            picker.deleteImageRequested.connect(self.delete_image)
            picker.geotiff_layers = lambda: [(layer.id(), layer.name()) for layer in rasters.geotiff_layers()]
            picker.parse_drop = rasters.dropped_geotiffs
            picker.filesDropped.connect(guarded(lambda items, target: self.upload_dropped(items, target or None)))
            picker.lookup = self.imagery.get_mosaic
            picker.queryChanged.connect(guarded(self.imagery.search_mosaics))
            picker.moreRequested.connect(guarded(lambda query: self.imagery.search_mosaics(query, more=True) if query
                                         else self.imagery.load_more_mosaics()))
            self.mosaic_picker = picker
        choice = self.draft.imagery
        chosen_mosaic = choice.mosaic_id if choice and choice.kind == "my_imagery" else None
        chosen_image = choice.image_ids[0] if chosen_mosaic and choice.image_ids else None
        self.mosaic_picker.set_collections(self.imagery.mosaics, chosen_mosaic, chosen_image,
                                           self.imagery.mosaics_total, self.imagery.loading_mosaics,
                                           loaded=self.imagery.mosaics_loaded, failed=self.imagery.mosaics_failed)
        # Nothing selected unless asked for: a selection is also where uploads go
        self.mosaic_picker.open_collection(mosaic_id or chosen_mosaic)
        self.mosaic_picker.set_upload(self.uploading)
        self.mosaic_picker.show()
        self.mosaic_picker.raise_()
        self.mosaic_picker.activateWindow()

    @guarded
    def _mosaic_chosen(self, mosaic_id: str, image_id: str) -> None:
        mosaic = self.imagery.get_mosaic(mosaic_id)
        if mosaic is None:
            return
        if not image_id and self._empty_collection(mosaic):
            self._refuse_empty(mosaic)
            return
        image = self.imagery.get_image(mosaic_id, image_id) if image_id else None
        self.draft.imagery = ImageryChoice.from_mosaic(mosaic.id, mosaic.name, image.id if image else None,
                                                       image.filename if image else "")
        if self.mosaic_picker is not None:
            self.mosaic_picker.accept()
        self._show_mosaics(mosaic.id)
        self.content.open_run()
        self.use_imagery_extent()
        self._preview_my_imagery()
        self.refresh_run()

    @guarded
    def show_mosaic(self, mosaic_id: Optional[str], zoom: bool = True) -> None:
        """A My imagery collection on the map: once, at the bottom of the Mapflow group."""
        mosaic = self.imagery.get_mosaic(mosaic_id)
        if mosaic is None:
            return
        key = f"mosaic:{mosaic.id}"
        shown = self.layers.previews(key)
        if shown:                                   # already there: show it rather than add another
            for layer in shown:
                node = QgsProject.instance().layerTreeRoot().findLayer(layer.id())
                if node is not None:
                    node.setItemVisibilityChecked(True)
            if zoom:
                self.layers.zoom_to(shown)
            return

        def add(tilejson: Optional[dict]):
            if self.layers.previews(key):           # two requests crossed
                return
            layer = self.layers.tile_raster(mosaic.tile_url, self.layers.mosaic_layer_name(mosaic.name),
                                            bounds_extent((tilejson or {}).get("bounds")) if tilejson else None)
            if layer:
                self.layers.add(layer, position=len(self.layers.group().children()), preview=key)
                if zoom:
                    self.layers.zoom_to([layer])

        if mosaic.tilejson_url:
            self.api.tilejson(mosaic.tilejson_url, add, lambda _e: add(None))
        else:
            add(None)

    @guarded
    def _empty_collection(self, mosaic) -> Optional[bool]:
        """True if the collection has no images, None while that isn't known yet."""
        if mosaic.id in self.imagery.images:
            return not self.imagery.images[mosaic.id]
        return None if mosaic.image_count is None else mosaic.image_count == 0

    def _refuse_empty(self, mosaic) -> None:
        my_data = self.session.config.my_data_url
        self.notify(f"“{mosaic.name}” has no images, so it can't be processed. Add images to it in Mapflow Web, "
                    "or upload a GeoTIFF on the Imagery sources tab.", Qgis.MessageLevel.Critical,
                    ("Mapflow Web", lambda: QDesktopServices.openUrl(QUrl(my_data))), duration=10)

    @guarded
    def use_mosaic(self, mosaic_id: str) -> None:
        mosaic = self.imagery.get_mosaic(mosaic_id)
        if mosaic is None:
            return
        empty = self._empty_collection(mosaic)
        if empty is None:                               # decided once its image list arrives
            self._use_pending = mosaic.id
            self.imagery.load_images(mosaic.id, waiting=True)
            return
        if empty:
            self._refuse_empty(mosaic)
            return
        if (mosaic.image_count or 0) > 1:
            self.open_mosaic_picker(mosaic.id)          # several images: the whole collection, or one of them
            return
        if mosaic:
            self.draft.imagery = ImageryChoice.from_mosaic(mosaic.id, mosaic.name)
            self._show_mosaics(mosaic.id)
            self.content.open_run()
            self.use_imagery_extent()
            self._preview_my_imagery()
            self.refresh_run()

    @guarded
    def _upload_progress(self, percent: Optional[int]) -> None:
        """The upload's progress, on Imagery sources and in the run form's My imagery row."""
        self.uploading = percent
        if percent is not None:
            self.content.imagery.set_upload(percent)
            if self.mosaic_picker is not None and percent > 0:     # 0 keeps "Checking…"
                self.mosaic_picker.set_upload(percent)
        self.refresh_run()

    def upload(self, mosaic_id: Optional[str] = None) -> None:
        """Upload GeoTIFFs, one or several picked together: into the collection `mosaic_id`, or into a new one."""
        if self.uploading is not None or self.imagery.uploading:
            return
        paths, _ = QFileDialog.getOpenFileNames(self.mosaic_picker if self._picker_open() else self.content,
                                                "Upload GeoTIFFs to My imagery", "", "GeoTIFF (*.tif *.tiff)")
        self.upload_files([p for p in paths or [] if p], mosaic_id=mosaic_id)

    def _picker_open(self) -> bool:
        return self.mosaic_picker is not None and self.mosaic_picker.isVisible()

    @guarded
    def upload_layer(self, layer_id: str, choose: bool = False, mosaic_id: Optional[str] = None) -> None:
        self.upload_layers([layer_id], choose, mosaic_id)

    @guarded
    def upload_layers(self, layer_ids: List[str], choose: bool = False, mosaic_id: Optional[str] = None) -> None:
        """Upload the files of GeoTIFF layers of the project: into `mosaic_id`, or as one new collection, named
        as the layer is when there is one."""
        layers = [QgsProject.instance().mapLayer(layer_id) for layer_id in layer_ids]
        paths = [rasters.geotiff_path(layer) for layer in layers]
        for layer, path in zip(layers, paths):
            if not path:
                self._upload_refused(f"“{layer.name() if layer else 'this layer'}”: only a layer read from a "
                                     "GeoTIFF file can be uploaded")
                return
        self.upload_files(paths, layers[0].name() if len(layers) == 1 else "", choose, mosaic_id)

    @guarded
    def upload_dropped(self, items: List[Tuple[str, str]], mosaic_id: Optional[str] = None) -> None:
        """GeoTIFF layers or files dragged onto My imagery, as (file, name): one is named as it is."""
        self.upload_files([path for path, _name in items], items[0][1] if len(items) == 1 else "",
                          mosaic_id=mosaic_id)

    def upload_files(self, paths: List[str], name: str = "", choose: bool = False,
                     mosaic_id: Optional[str] = None) -> None:
        """Ask Mapflow for the account's limits, check the files against them, here and with Mapflow, then upload
        them into the collection `mosaic_id`, or as one new collection. `choose`: use the new collection as the
        imagery once Mapflow lists it."""
        if not paths or self.uploading is not None or self.imagery.uploading:
            return
        # Busy at once: the limits take a round trip, and a second start must not slip in meanwhile
        self.content.imagery.set_upload(0, "Checking…")
        if self.mosaic_picker is not None:
            self.mosaic_picker.set_upload(0, "Checking…")
        self._upload_progress(0)
        try:
            self.imagery.load_limits(lambda limits: self._upload_checked(paths, name, choose, mosaic_id, limits),
                                     waiting=True)
        except Exception:
            self._upload_idle()
            raise

    def _upload_checked(self, paths: List[str], name: str, choose: bool, mosaic_id: Optional[str],
                        limits: StorageLimits) -> None:
        """The limits are known (or the built-in ones apply): check the files, then start. Every way out clears
        the busy state that `upload_files` set, an exception included."""
        try:
            self._upload_start(paths, name, choose, mosaic_id, limits)
        except Exception:
            self._upload_idle()
            if choose and not mosaic_id:
                self._choose_uploaded = None
            raise

    def _upload_start(self, paths: List[str], name: str, choose: bool, mosaic_id: Optional[str],
                      limits: StorageLimits) -> None:
        checked = [rasters.geotiff_metadata(p, limits.max_upload_bytes or config.UPLOAD_LIMIT_BYTES,
                                            limits.max_side_pixels or config.MAX_SIDE_PIXELS) for p in paths]
        problem = next((f"{meta['filename']}: {why}" for meta, why in checked if why), "") \
            or (rasters.mixed([meta for meta, _why in checked]) if len(checked) > 1 else "")
        if problem:
            self._upload_refused(problem, busy=True)
            return
        duplicates_allowed: Set[str] = set()
        if mosaic_id:
            # Files the collection already has (by name, as far as its image list is known here): asked about
            # before any bytes go. Mapflow checks again, and the same question comes if it finds one.
            mosaic = self.imagery.get_mosaic(mosaic_id)
            known = {(i.filename or "").lower() for i in self.imagery.images.get(mosaic_id, [])}
            repeated = [p for p in paths if Path(p).name.lower() in known]
            if repeated:
                choice = self._ask_duplicate([Path(p).name for p in repeated], mosaic.name if mosaic else "")
                if choice == "cancel":
                    self._upload_idle()
                    return
                if choice == "skip":
                    keep = [p not in repeated for p in paths]
                    paths = [p for p, k in zip(paths, keep) if k]
                    checked = [c for c, k in zip(checked, keep) if k]
                    if not paths:
                        self._upload_refused(f"nothing new: “{mosaic.name if mosaic else 'the collection'}” "
                                             f"already has {', '.join(Path(p).name for p in repeated)}", busy=True)
                        return
                else:
                    duplicates_allowed = {Path(p).name for p in repeated}
        folder = Path(paths[0]).parent.name
        name = name or (Path(paths[0]).stem if len(paths) == 1 else (folder or Path(paths[0]).stem))
        needed = sum(meta["file_size"] for meta, _why in checked)
        if limits.free_bytes is not None and needed > limits.free_bytes:
            free = formatting.size(limits.free_bytes)
            self._upload_refused(
                f"“{name}”: it needs {formatting.size(needed)}, and only {free} of your storage is free"
                if len(paths) == 1 else
                f"these {len(paths)} files: together they need {formatting.size(needed)}, and only {free} "
                "of your storage is free", busy=True)
            return
        self._choose_uploaded = name if choose and not mosaic_id else None
        if self._choose_uploaded:
            self.notify(f"Uploading “{name}” to My imagery. It becomes the imagery when it's ready.",
                        Qgis.MessageLevel.Info, duration=6)
        if not mosaic_id and self._picker_open():
            self._select_in_picker = name           # the new collection is selected once listed

        def validated(problems: List[str], warnings: List[str]) -> None:
            if problems:
                self._choose_uploaded = None
                self._upload_refused("; ".join(problems[:3]), busy=True)
                return
            if warnings:
                self.notify("Mapflow: " + "; ".join(warnings[:3]), Qgis.MessageLevel.Info, duration=8)
            if mosaic_id:
                self.imagery.upload_into(mosaic_id, paths, duplicates_allowed)
            elif len(paths) == 1:
                self.imagery.upload(paths[0], name)
            else:
                self.imagery.upload_many(paths, name)

        # Into an existing collection, Mapflow also checks the image fits it (CRS, bands, resolution)
        extra = {"mosaic_id": mosaic_id} if mosaic_id else {}
        self.imagery.validate([(meta["filename"], {**rasters.validation_request(meta), **extra})
                               for meta, _why in checked], validated)

    def _upload_idle(self) -> None:
        """An upload ends before it sends anything: nothing is busy any more."""
        self._upload_progress(None)
        self.content.imagery.set_upload(None)
        if self.mosaic_picker is not None:
            self.mosaic_picker.set_upload(None)

    # ---------- the Layers panel's Mapflow actions ----------

    @guarded
    def use_layer_as_aoi(self, layer_id: str) -> None:
        """“Use as AOI in Mapflow” on a polygon layer: it becomes the run form's area."""
        layer = QgsProject.instance().mapLayer(layer_id)
        if not aoi_tools.is_polygon_layer(layer):
            self.notify("Only a polygon layer can be the area to process.", Qgis.MessageLevel.Warning)
            return
        if self.session.state != SIGNED_IN:
            self._after_sign_in = ("aoi", layer_id)
            return
        self.set_aoi_layer(layer)
        self.content.open_run()
        self.refresh_run()
        self.render_imagery_area()

    @guarded
    def use_layer_as_imagery(self, layer_id: str) -> None:
        """“Use as imagery in Mapflow” in the Layers panel. A GeoTIFF layer is uploaded to My imagery, then chosen as
        the imagery. An XYZ/TMS tile layer is chosen as it is, as in the run form's "QGIS tile layers"."""
        layer = QgsProject.instance().mapLayer(layer_id)
        is_file = bool(rasters.geotiff_path(layer))
        if not is_file and self._tile_offer(layer_id) is None:
            self.notify("Only a GeoTIFF file layer or an XYZ/TMS tile layer can be the imagery in Mapflow.",
                        Qgis.MessageLevel.Warning)
            return
        if self.session.state != SIGNED_IN:
            self._after_sign_in = ("imagery", layer_id)
            return
        if not is_file:
            self._use_tile_layer(layer_id)
            return
        if self.uploading is not None or self.imagery.uploading:
            self.notify("Another upload is running. Try again when it's done.", Qgis.MessageLevel.Info)
            return
        self.content.open_run()
        self.upload_layer(layer_id, choose=True)

    @guarded
    def create_collection(self) -> None:
        """“Create collection” in My imagery: a name and tags; the new collection is selected, ready for uploads."""
        dialog = CollectionDialog(self.mosaic_picker if self._picker_open() else self.iface.mainWindow())
        if not dialog.exec():
            return
        name, tags = dialog.values()
        picker = self.mosaic_picker

        def created(mosaic_id: str) -> None:
            self._select_in_picker = mosaic_id or name
            if picker is not None:
                picker.set_upload(None, f"“{name}” is created. Upload GeoTIFFs into it.", "info")

        def failed(message: str) -> None:
            if picker is not None:
                picker.set_upload(None, f"Couldn't create “{name}”: {message}", "error")
            self.notify(f"Couldn't create the collection “{name}”: {message}", Qgis.MessageLevel.Warning)

        self.imagery.create_collection(name, tags, created, failed)

    @guarded
    def rename_collection(self, mosaic_id: str) -> None:
        """“Rename…” in a collection's ⋯ menu: its name and tags. Nothing is sent for an empty name or no change."""
        mosaic = self.imagery.get_mosaic(mosaic_id)
        if mosaic is None:
            return
        dialog = CollectionDialog(self.mosaic_picker if self._picker_open() else self.iface.mainWindow(),
                                  title="Rename collection", action="Save", name=mosaic.name, tags=mosaic.tags)
        if not dialog.exec():
            return
        name, tags = dialog.values()
        old = mosaic.name
        if not name or (name, tags) == (old, mosaic.tags):
            return

        def done(old_name: str) -> None:
            choice = self.draft.imagery
            if choice and choice.kind == "my_imagery" and choice.mosaic_id == mosaic_id:
                choice.with_collection_name(old_name, name)
            for layer in self.layers.previews(f"mosaic:{mosaic_id}"):
                layer.setName(self.layers.mosaic_layer_name(name))
            if self.mosaic_picker is not None:
                self.mosaic_picker.collection_renamed(mosaic_id, self.imagery.mosaics, self.imagery.found_query,
                                                      self.imagery.found)
            self._picker_note(f"“{old_name}” is renamed to “{name}”.")
            self.render_processings()
            self.refresh_run()

        def failed(message: str) -> None:
            self._picker_note(f"Couldn't rename “{old}”: {message}", "error")
            self.notify(f"Couldn't rename “{old}”: {message}", Qgis.MessageLevel.Warning)

        self.imagery.rename_collection(mosaic_id, name, tags, done, failed)

    def _confirm_delete(self, title: str, text: str, detail: str, parent=None) -> bool:
        box = QMessageBox(parent or (self.mosaic_picker if self._picker_open() else self.iface.mainWindow()))
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        box.setInformativeText(detail)
        delete = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is delete

    def _picker_note(self, text: str, kind: str = "info") -> None:
        if self.mosaic_picker is not None:
            self.mosaic_picker.set_upload(None, text, kind)

    @guarded
    def delete_collection(self, mosaic_id: str) -> None:
        mosaic = self.imagery.get_mosaic(mosaic_id)
        if mosaic is None:
            return
        count = mosaic.image_count
        images = "its image" if count == 1 else f"its {count} images" if count else "its images"
        if not self._confirm_delete("Delete collection", f"Delete “{mosaic.name}”?",
                                    f"The collection and {images} are deleted from Mapflow. This can't be undone."):
            return
        name = mosaic.name

        def done() -> None:
            choice = self.draft.imagery
            if choice and choice.kind == "my_imagery" and choice.mosaic_id == mosaic_id:
                self.draft.imagery = None           # nothing to process any more: the user chooses again
            self.layers.remove(self.layers.previews(f"mosaic:{mosaic_id}"))   # its map preview is gone too
            self._picker_note(f"“{name}” is deleted.")
            self.refresh_run()

        def failed(message: str) -> None:
            self._picker_note(f"Couldn't delete “{name}”: {message}", "error")
            self.notify(f"Couldn't delete “{name}”: {message}", Qgis.MessageLevel.Warning)

        self.imagery.delete_mosaic(mosaic_id, done, failed)

    @guarded
    def delete_image(self, mosaic_id: str, image_id: str) -> None:
        mosaic = self.imagery.get_mosaic(mosaic_id)
        image = self.imagery.get_image(mosaic_id, image_id)
        if mosaic is None or image is None:
            return
        last = len(self.imagery.images.get(mosaic_id, [])) == 1
        filename = image.filename or image.id
        if not self._confirm_delete("Delete image", f"Delete “{filename}” from “{mosaic.name}”?",
                                    "This can't be undone." + (" The collection stays, empty, for other uploads."
                                                               if last else "")):
            return

        def done() -> None:
            choice = self.draft.imagery
            if choice and choice.kind == "my_imagery" and choice.image_ids == [image_id]:
                self.draft.imagery = None           # that image was the imagery: the user chooses again
            picker = self.mosaic_picker
            if picker is not None and picker.chosen_image == image_id:
                picker.chosen_mosaic = picker.chosen_image = None
            self._picker_note(f"“{filename}” is deleted from “{mosaic.name}”.")
            self.refresh_run()

        def failed(message: str) -> None:
            self._picker_note(f"Couldn't delete “{filename}”: {message}", "error")
            self.notify(f"Couldn't delete “{filename}”: {message}", Qgis.MessageLevel.Warning)

        self.imagery.delete_image(mosaic_id, image_id, done, failed)

    @guarded
    def download_image(self, mosaic_id: str, image_id: str) -> None:
        """"Download…" in an image's ⋯ menu: the original file, saved where the user chooses."""
        image = self.imagery.get_image(mosaic_id, image_id)
        if image is None or not image.available_for_download:
            return
        name = image.filename or image.id
        if self.imagery.is_downloading(image_id):
            self.notify(f"“{name}” is already downloading.")
            return

        def choose(filename: str) -> str:
            suggested = Path(self.results.output_dir) / filenames.safe_filename(filename, image.filename)
            parent = self.mosaic_picker if self._picker_open() else self.iface.mainWindow()
            path, _ = QFileDialog.getSaveFileName(parent, "Download the image", str(suggested))
            if path:
                self._picker_note(f"Downloading “{name}”…")
            return path

        def done(path: str) -> None:
            self._picker_note(f"Image saved to {path}")
            self.notify(f"Image saved to {path}", Qgis.MessageLevel.Success)

        def failed(message: str) -> None:
            self._picker_note(f"Couldn't download “{name}”: {message}", "error")
            self.notify(f"Couldn't download “{name}”: {message}", Qgis.MessageLevel.Warning)

        self.imagery.download_image(image_id, choose, done, failed)

    def _ask_duplicate(self, files: List[str], collection: str) -> str:
        """A collection already has these files: "upload" them again, "skip" them, or "cancel" the upload."""
        names = ", ".join(f"“{f}”" for f in files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
        where = f"“{collection}”" if collection else "this collection"
        box = QMessageBox(self.mosaic_picker if self._picker_open() else self.iface.mainWindow())
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Already in the collection")
        box.setText(f"{where} already has {names}.")
        box.setInformativeText("Upload again to add another copy, or skip "
                               + ("it." if len(files) == 1 else "them and upload the rest."))
        upload = box.addButton("Upload again", QMessageBox.ButtonRole.AcceptRole)
        skip = box.addButton("Skip", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(skip)
        box.exec()
        clicked = box.clickedButton()
        return "upload" if clicked is upload else "skip" if clicked is skip else "cancel"

    def _upload_refused(self, problem: str, busy: bool = False) -> None:
        """`busy`: `upload_files` marked an upload as running; this ends it."""
        if busy:
            self._upload_progress(None)
        text = f"Can't upload {problem}."
        self.content.imagery.set_upload(None, text, "error")
        if self.mosaic_picker is not None:
            self.mosaic_picker.set_upload(None, text, "error")
        self.notify(text, Qgis.MessageLevel.Warning)


def _count(value: int, noun: str) -> str:
    return f"{value:,} {noun}" + ("" if value == 1 else "s")


def _zoom_meta(zoom: Optional[int]) -> str:
    resolution = {17: "1.2 m", 18: "0.6 m", 19: "0.3 m", 20: "0.15 m", 21: "0.075 m"}.get(zoom or 0)
    return f"≈ {resolution} per pixel" if resolution else ""


def _provider_name(name: str) -> str:
    readable = (name or "Catalog").replace("_", " ").title()
    return {"my_imagery_images": "My", "my_imagery_mosaics": "My"}.get(name, readable)
