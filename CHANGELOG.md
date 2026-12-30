## 4.2.0
    - Esri Wayback: any model on tile imagery can run on a dated image of Esri's World Imagery archive, free. Choose Esri Wayback with the imagery, then a capture date under it: the dates are those of your area, and the newest image in full detail is chosen first. The date of the image over your area goes with the run; with several dates over it, the features have none and the form says so
    - Change detection runs on two dates of Esri Wayback: the form finds the images of your area and chooses the newest and the oldest in full detail; choose other dates under Image 1 and Image 2. The older one goes first, both on one zoom. Compare on the map splits the map between the two dates
    - Change detection: the capture dates of your area are also a timeline over the bottom of the map. Click a date, drag a chosen one, or step with the arrow keys; while the two dates are compared, ‹ and › beside each date go to the date before or after, and the dividing line stays where you left it
    - Change detection results split the map between their two images, each named by its date; drag the line to compare
    - Mapflow's lab models, the change detection ones among them, are in the run form's list of models (named "… · lab") and are cards in the gallery's Custom models section, with a Lab chip; Run adds one to the project, as for any model the project doesn't list
    - The processing card names an Esri Wayback image by its date: "14 Oct 2013 · Esri Wayback, zoom 19". Run again brings back the dates of that run

## 4.1.0
    - Released as the `mapflow` plugin on plugins.qgis.org: it replaces the 3.x Mapflow plugin. QGIS 3.28 or later; sign in again, and set the output folder again if you changed it
    - Multi-source processings: choose one imagery source for each source of a multi-source model; the processing card shows every source and each source's raster layer is added to the map
    - Change detection: the run form titles its images Before and After and says that Before is the earlier one; the gallery card of a model with several images has a "2 images" chip
    - A model the open project doesn't list is added to the project when you run it, as in Mapflow Web
    - Projects and processings are listed newest first; a Sort button lists them oldest first or by name, and projects also by their last update
    - Move a processing to another project from its ⋯ menu
    - The default project is shown as Home, as in Mapflow Web: processings in no project, first in the Projects window and in Move
    - My imagery tab: Find by name, and a Sort button (newest or oldest first, by name, largest first)
    - The scenario gallery's Custom models section shows the custom models connected to your account, ready to run
    - Storage on My imagery opens My data in Mapflow Web; Plugin guide opens the Mapflow Next guide
    - Sign-in no longer asks for the QGIS master password or keychain access: the sign-in is kept in the plugin's settings. A sign-in saved by 4.0 asks you to sign in once more
    - macOS: the Projects window stays in front of the QGIS window
    - SkyWatch images named by their satellite (Spot, Pléiades, Pléiades Neo) are ordered through the SkyWatch provider of your plan
    - Imagery search: with polygons selected on the area layer, the search covers only those (all of them while none is selected), as processing does; a Select button on Search the catalog, and a change of selection runs the same search again once it settles
    - Clear takes the search footprints off the map at once, not after the map moves

## 4.0.0
    - A new plugin, Mapflow Next, replaces the 3.x code base in this repository. It is built around one flow: model, area, imagery, processing, results
    - Runs in QGIS 3.28 and later and in QGIS 4 (Qt 6)
    - Installs next to the 3.x Mapflow plugin. Its settings are not carried over: sign in again, and set the output folder again if you changed it
    - Its own Mapflow toolbar, and Check for updates in the plugin's menu (Plugins › Mapflow Next)
    - Dock panel with Start, Processings and Imagery sources tabs; a scenario gallery with 16 ready-made setups built on Mapflow models
    - Projects window: search, pin, rename or delete a project you own, see what's in each project and who it's shared with
    - Zoom z17–z21 with the scenario's recommended zoom; pick one image from a My imagery collection, whose extent becomes the area
    - Sign in with Mapflow in the browser and stay signed in across restarts; an API token as a fallback; both kept in the QGIS authentication database
    - Live cost estimate before every run; results load as styled GeoPackage layers or vector tiles
    - My imagery window: upload several GeoTIFFs at once from files or layers, or drag them in; create a collection, rename a collection (name and tags), download an original image, delete a collection or an image; collections are listed 50 at a time and searched on the server, by their name or by an image's file name
    - Run again on an image from the imagery search shows that image in the run form
    - The search in Processings runs on Mapflow's side and covers the whole project, not only the processings already loaded; the full list, the Start tab and the "is ready" notices stay current while you search
    - Your credentials go only to Mapflow's own address: a picture or a redirect to another address loads without them
    - Imagery search: a minimum area coverage filter; previews that come in several parts are shown whole
    - Imagery search: one off-nadir range slider, 0–30°, sends both its ends
    - Imagery search: an "Available for me" switch hides the images your account cannot process; off by default
    - Imagery search: date presets for the last 3 months, 6 months and year; a click on Mosaics or Scenes shows only that type in the results at once, and a second click shows both; an area too large for the search says its size and the limit, and that Mapflow Web can run the search in the background
    - An area smaller than the imagery's provider sells per order can be enlarged in one click: a rectangle over the whole area that meets the minimum, checked against the chosen image's footprint, with the area before a click away
    - A processing that waits for its imagery order shows "Awaiting", not "Running"
    - With one image chosen from the imagery search, the area is clipped to the image's footprint: the submitted geometry, the area shown, the cost and the limits use the part inside; an area outside the image blocks Run
    - Unloading or reloading the plugin closes its Projects, My imagery and scenario windows and stops everything it was doing
    - Preview pictures are kept in a private folder, under names that carry no server id; the folder is removed when the plugin unloads
    - A list that fails to load says so instead of looking empty; a refresh that keeps failing tells you once, and the default project opens when the open one is deleted in Mapflow Web
    - An upload that stalls ends with a message after an hour without progress, and the next upload can start
    - Uploads follow the file size and image size limits of your account and its free storage, as Mapflow reports them: an account with larger limits is not refused locally, and an upload larger than the free storage is refused before it is sent. If Mapflow does not answer, the plugin says so and uses the standard limits (2 GB, 30,000 px a side)
    - A GeoTIFF that is deleted or becomes unreadable after the check and before its upload ends the upload with a message that names the file, and the next upload can start
    - "Review this result in Mapflow Web" opens that processing in its project, on the web address the plugin is configured for, instead of the home page
    - Restart is offered for a failed or a cancelled processing, to everyone who may run a processing in the project, not only to maintainers and owners. A refused restart shows the message of Mapflow
    - A large result is converted to GeoPackage in the background: QGIS stays usable, and the task can be cancelled in the Tasks panel
    - An unexpected error shows a “Send a report” button: it opens a window with the details and your comment, and opens your mail program with the report to Mapflow support. Nothing is sent without you
    - When Mapflow expects a higher major version of the plugin, the plugin shows one page that asks to upgrade and opens the QGIS plugin manager, instead of working. A higher minor or patch version is not announced
    - The sign-in page has a "Terms of use" link that opens the terms in your browser
    - The XYZ/TMS tile layers of the QGIS project can be the imagery of a processing: the run form lists them under "QGIS tile layers", with the zooms of the layer (up to 21). A layer with a login (or a Basic authentication configuration) asks first, because the login goes to Mapflow with the processing; a layer on this computer or a private network, with a referer or other headers, or with another kind of authentication configuration is listed disabled, with the reason. The processing card shows "Custom tile layer" and the host, never the address. Run again chooses the project layer with the same address. The tile layers stay folded under their heading until you open it or choose one of them. A tile layer's "Use as imagery in Mapflow" in the Layers panel chooses it the same way
    - The panel fits a width of 320 px: a long project name in the header ends in "…" instead of widening it
    - The Processings tab shows planned searches first, with a "Planned search" mark, name and status. Clicking a row opens that search in Mapflow Web. The rows are hidden during a search or if they fail to load
    - My imagery shows used storage and the account limit next to Collections, with a link to billing
    - The QGIS global variable `mapflow_ru`, set to `true`, makes the plugin use the domain `mapflow.ru` in place of `mapflow.ai`: the API, the sign-in, Mapflow Web, the links, and the addresses in Mapflow's answers. Your saved sign-in stays valid when you turn it on or off. The plugin has no setting for it; support gives it to a user who needs it. E-mail addresses do not change
    - Not carried over yet: creating and managing planned processings (Mapflow Web does it), translations (es, pt, ru, zh; planned for 4.1)

## 3.6.3
    - Fix: downloading an image from My imagery could crash QGIS, or finish without saving anything — mostly for large images, whose download lasts long enough for Python's garbage collector to discard the code waiting for it to finish. The plugin now holds each download until it completes
    - Downloaded images are streamed to disk as they arrive instead of being held in memory, so multi-GB images (beyond Qt's 2 GiB buffer limit) can be saved. The file replaces the chosen path only once the download has succeeded: a failed download leaves no partial file and keeps any file already there

## 3.6.2
    - Fix: after logging in with OAuth2 the plugin did not know your email, so every shared project opened as read-only ("readonly, owner: ...") even for its owner. Your rights are now resolved correctly whichever way you log in

## 3.6.1
    - Fix: the area of an AOI layer with intersecting polygons (separate features, or parts of one multipolygon) was overstated — the shared area was counted once per polygon, inflating the Area shown, the price estimated from it and the area-limit checks. The overlap is now counted once, as the server counts it
    - Search results from My imagery are listed as "My Image" and "My Collection" instead of the internal provider names
    - The overlap is counted once even when one of the polygons is broken (self-intersecting): such a layer is repaired before the area is measured, instead of falling back to the doubled area

## 3.6.0
    - Planned processings (search templates):
        - Create a Planned Search that runs in the background and keeps finding new imagery; you are notified when results are ready
        - Enter a template to browse and manage its AOIs and processings without leaving QGIS (in-template navigation)
        - Manage template AOIs as interactive on-map sessions: add from a layer, draw on the map, update geometry, rename, delete, or exclude an AOI from the search
        - Template AOIs and their processings are grouped per AOI both on the map and in the Layers panel; processings not tied to any AOI appear in a "No AOI" group, added to the map on click
        - Start a planned processing from selected template search images
        - A Planned Search is offered automatically when the area of interest is too large for an immediate search
        - Filter a template's results by the selected AOIs
    - Imagery Search, reworked:
        - All imagery search now goes through the Mapflow catalog; the legacy Maxar/Sentinel search was removed
        - Sort results by clicking a column header (Provider, Sensor, Cloud %, Off-nadir, Date, Zoom, Resolution) — re-runs the search sorted server-side, for both regular and template search
        - Instant local filtering: adjusting the date, cloud cover, off-nadir, intersection, provider or product-type filters immediately greys out non-matching rows and sorts them to the bottom, with a (!) hint when a filter is wider than the last search
        - New Off-Nadir angle filter (two-boundary selector, 0–30°)
        - Your own imagery ("My imagery") now appears in search as image and mosaic providers; results with missing metadata (date, cloud, angle) are handled gracefully
        - Select several images for a single processing; per-provider minimum-area checks before starting
    - Projects:
        - The project list shows a combined State column — succeeded and failed processings plus the planned-processing count, with icons
    - Reliability and fixes:
        - AOI area limits (each AOI's lat-lon bounding box and the total processing area) are checked against your plan before starting, with a clear message; the area stays visible even when the processing is blocked by its size
        - No longer crashes when the working directory is unavailable (e.g. an unmounted external drive) — you are prompted to pick another, and the prompt explains why a directory is needed when saving results
        - No longer crashes when a processing produced no features (empty result)
        - The Start button reads "Start planned processing" only for imagery-search template runs, and "Start processing" otherwise
        - Times are shown in your local timezone (stored internally as UTC); imagery capture time stays UTC
        - Zoom selector is available for all providers
    - Under the hood:
        - Static analysis (ruff + pyright) and a Docker-based test runtime
## 3.5.2
    - Hotfix: Imagery Search multi-image selection
        - cost and create-processing requests now include every selected image (previously only the first)
        - block requests that mix different non-Mosaic providers in one selection (backend rejects them)
        - "See details" / Duplicate now restores all images from the original processing into the search table; AOI area + dataProvider are now correctly propagated to the recreated processing
        - provider minimum-area checks now operate on the user AOI intersected with the union of selected image footprints (the actually-processable area) instead of the raw AOI
        - confirmation dialog shows "(N images selected)" when more than one image is queued
        - /cost network call is skipped for non-credits billing, but the input validation chain still runs
        - provider minimum-area (minAreaSqkm) is now checked client-side on every selection/AOI change, so AREA-billed users see the error before starting the processing
## 3.5.1
    - Processing refactoring
    - Processing improvements: pagination, sorting and filtering
    - Image downloading from My imagery (if it was added not by user)
    - Null-polygon fixes
    - Instructions to increase timeout in QGIS network settings for failed image posting requests
## 3.5.0
    - Translations to Chinese, Spanish and Portuguese
    - Save results as GeoPackage, converting JSON fields to str
    - Save results of all geometry types as one file's layers
    - Fix rotated image preview (My imagery)
    - Tree crowns' style for forest
    - Water objects' style for land use
    - Active window icon and title for error message window
## 3.4.1
    - Stable version
## 3.4.0
    - Imagery search:
        - Preview images with multi image previews
        - Preview mosaics and their footprints from search results
        - Pass multiple images to start the processing
        - Add min area error for Imagery search providers
        - Button to see Imagery search table fromm processing's details
    - Fixes:
        - Show enabled model options in processing confirmation
        - Show user role as str values
        - Show user provider info w/o crs or zoom errors
        - Enable start button after duplication of processings ran from My imagery
        - Missed translations
    - Read processing results' style name from Processing schema
    - Reformat default api message parsing
## 3.3.1
    - Hotfix: processing review sumbmission
## 3.3.0
    - Processing API v2:
        - Start processing for DataProvider, MyImageryProvider, ImagerySearchProvider, UserDefinedProvider
        - Calculate costs for these providers
    - See details changes:
        - Show name if provider is DataProvider
        - Show image or mosaic id if provider is myImageryProvider
        - Add button to see mosaic or image in My imagery tab if provider is myImageryProvider
        - Add button to open Settings tab and provider info if provider is UserDefinedProvider
        - Text in ProcessingDetailsDialog is selectable
    - Restart processing
    - Duplicate processing
    - Rename image in My imagery
    - Styles:
        - Styles for open data downloading
        - Add styles to multiple result layers with different geometries
## 3.2.0
    - Projects:
        - Projects and their controls are moved to the first tab and shown as a table
        - Processing table moved 'inside' of Project table
    - My imagery:
	    - Simultaneous mosaic creation and file upload
    	- Mosaic images preview from mosaics table
        - Refreshing for My imagery tables
    	- Mosaics renamed to imagery collections
    - Imagery search:
	    - New preview column 
	    - Data provider filter (for available search providers)
    - Option in AOI-menu to create AOI layer from mosaic/image extent (instead of checkbox)
    - Confirmation of processing start (can be turned off/on)
    - Awaiting status added
## 3.1.2
    - New vector layer styles for trees and crowns
    - Fix Imagery search cloud cover
## 3.1.1
    Hotfix:
        - Allow zoom selection for user's data providers
        - Fix style for building heights and terms of use translated link
## 3.1.0
    - Imagery Search:
        - Allow processing with multiple search results if they have the same provider name, mosaic product type and zoom
        - Product type and availability filters
        - Pagination if there is more than 1000 results
        - Zoom to feature on preview
        - Opportunity to configure search table in Settings
    - My imagery:
        - Mosaic multiselect and multidelete
        - Sorting by name, date, size
        - Readable sizes from bytes
    - Filter projects and processings by name
    - Create temporary directory for image previews and search results inside user's output folder
    - Remember tables column configurations checked state from Settings tab
## 3.0.1
    Hotfix:
        - Forbid processing start if 'Imagery search' or 'My imagery' tables have no selection
	    - Fix error that appears when adding a new provider (stop clearing providers combo on update function)
## 3.0.0
    - Data catalog:
        - My imagery tab with user's mosaics and images
        - Mosaic's CRUD
        - Add images from TIF files or raster layers
        - My imagery data source that to run processing using selected imagery
    - Change data source combo from QgsMapLayerComboBox to QComboBox and forbid starting processing directly from raster layer
    - Fixed reloading zoom from settings on plugin start
    - Fixed downloading results error (use .geojson if unable to save .gpkg)

## 2.6.3
    - Added schemas for shared projects
    - Disabled certain buttons depending on user role in a project
## 2.6.2
    - Fixed preview georeference for Mapflow Imagery Search
    - Fixed search results filtering after search provider change
    - Search results are now cleared on exit from QGIS
    - Force clearing of temporary files from previous launch on plugin startup
    - Optimized imports via PyCharm to avoid circular dependency
## 2.6.1
    - Fix python error on logout/login
## 2.6.0
    - Allow to create, modify and delete projects
    - Rename processings
    - Download and display processing AOI
    - Show preview (or OpenStreetMap) on "magnifying glass" button beside data provider
    - Fix: now all changes to the AOI layer are applied immediately to the processing area calculation
## 2.5.0
    - Allow direct login to Mapflow via OAuth2 protocol, without token
    - Add Mapflow project selection. Note: these projects are from API, not from Mapflow Web!
    - Fixed UI bugs: 
        - zooming to the selected image on "preview" button is now working properly
        - search results are now really cleared on "clear" button, and will not appear after restart
## 2.4.0
    - Show processing results via vector tiles link. Experimental feature, may be turned off in "settings".
    - Add separate "save to file" button to directly download results to .geojson (not adding layer to the project)
    - Add "Draw polygon" to AOI menu
    - Minor bug fixes and translation additions
    - Remove QGIS pre-3.20 version support
## 2.3.0
    - Add "Imagery Catalog" to search and preview archive satellite imagert via Mapflow API.
    Requires commercial subscription to process this data.
    - You can disable auto addition of any vector layer to the AOI drop-down list. See "settings" tab
    - UI state (selected processing/aoi/name) is now preserved when closing&opening plugin window
    - (for MacOS users): click on the plugin button now moves plugin window on top
    - Fix bug when the download of the result silently fails
## 2.2.1
    Hotfix:
    - fix bug with unhandled exception on opening of the plugin with opened vector layers
    - add "forest with heights" style for Forest model when classes are present
## 2.2.0
    - Add "Model options" for the models that support setup
        - This will work in the same way as options in Mapflow Web
        - Options will be available for Buildings and Forest models
    - Use data providers that are set for the users at the server, instead of builtin default providers in the plugin.
        - Old API for the default providers will be deprecated
        - All users will have access to Mapflow and ArcGIS Satellite basemaps, 
          Satimagery basemaps will be available for payed customers
        - We pause support for Maxar Securewatch via Mapflow account; you still can use it with your own Maxar credentials
    - Add "See details" button to display processing options and data source
## 2.1.1
    Hotfix: adaptation to non-breaking API changes
## 2.1.0
    - Add visibility settings for "Processings" table (see "Settings" tab)
    - Add "Cost" and "ID" as processing columns
    - For enterprise customers: new "review workflow" enabled 
      to allow reject unsatisfying processing results
    - Show all the rasters in the "Data source" list, 
      and show the reason, if the raster cannot be processed
    - Fix: allow to use selected features for processing and search 
      even if the layer contains more than 10 features
## 2.0.0
    - Reflect breaking API changes: credits-based billing instead of area-based
    - Add new error descriptions
    - Improve UI:
        - more compact layout
        - icons style like in Mapflow web
        - providers setup moved to "settings"
        - remove doubling controls, like area for imagery search, image ID label, etc.
        - more intuitive drop-down list for processing rating
    - Display processing cost
    - Display warning with processing creation parameters
    - Add Top bar with the links to top up balance and billing history pages in Mapflow user profile

## 1.8.0:
    - Change UI
        - processing controls moved to left panel
        - processings table locks while loading results
        - not allow to load results of non-finished or failed processings
        - logout button moved to "settings" tab
    - Add "rate processing" function
    - handle errors that happened on data upload
    - Turn off Sentinel-2 data processing
    - Improve user data validation:
        - Not allow upload/processing of too big images
        - Not allow AOI out of projection bounds
    - Use tilejson for processing results extent: allows to zoom to raster layers with empty processing results
    - Changes for API updates on the server-side (team accounts)

 ## 1.7.0:
    - Improve data providers management
        - Builtin Maxar and Mapbox providers now cannot be reemoved or edited
        - Maxar with user's credentials is now a separate provider
    - Display selected ImageID for maxar/sentinel provider in Processings tab
    - Group finished/failed processings notifications into one messageBox
    - Add API version check and update notifications
    - Fix some rare bugs
## 1.6.5:
    - Remove WMS raster layer support
    - Fix raster provider preview for tms and quadkey
    - Remove previous Maxar and Sentinel-2 search results layer before the new search
    - Add new tool: creation of AOI layer from map extent and from vector file
    - Improve description and links in login dialog
    - Add more processing errors descriptions, fix some translations
    - Remove "use cache" option which did not work properly
## 1.6.4:
    - Show error description in failed processings message box and in the tooltip over the processing table row
    - Exclude Maxar Basemaps from the list of default basemaps for new installations (not supported anymore)
## 1.6.3:
    - Improve error reporting
    - Fix repeating alerts on processing completion
## 1.6.2:
    - Make model & source choice more intuitive
    - Improve catalog filters & UX
## 1.6.1:
    - Fix SecureWatch single-image processing error
    - Raise Sentinel metadata area size limits
## 1.6.0:
    - Add support for Sentinel imagery: Catalog & Processing
    - Add date, cloud & intersection filters to the Catalog for both Maxar and Sentinel
## 1.5.2: 
    - Limit Maxar max zoom to 12 to prevent accidental traffic wasting
    - Alert about an invalid GeoTIFF CRS
##  1.5.1:
    - Fix permission denied when processing Maxar w/ own account
    - Prompt to enter a Connect ID on preview and metadata requests when unset
    - Add a checkbox to provider credentials to make their use more explicit
## 1.5.0:
    - Proxy support: now you can work from behind a proxy/firewall
    - New Mapflow token format: log in with a single token
    - Own GeoTIFF: upload progress is displayed in the message bar
    (!) This version introduces some breaking changes. Please, do the following:
        - Re-issue your token at https://app.mapflow.ai/account/api
        - Re-add web tile providers & Maxar Connect IDs
    Sorry for the inconvenience, enjoy using Mapflow :-)
## 1.4.1:
    - Improve Maxar usage
    - Display remaining processing limit in sq km
## 1.4.0:
    UI:
    - Plugin window is now expandable and the contents scale together with its size
    - Plugin & table size customizations are kept between sessions
    - Double-click a Maxar metadata item to preview the image
    - Plugin informs you when a processing has finished
    Tile providers:
    - Tile providers are now customizable, including Maxar. 
    - Use the drop-down list in the dedicated Provider tab to add, edit or delete providers.
    - In the case of Maxar, you can change the product's Connect ID to your own.
    - If the provider requires authentication, you can fill out the credentials below the provider list
    - Don't have a Maxar account? Use ours: leave provider credentials blank to use Geoalert's Maxar account (see https://docs.mapflow.ai/api/qgis_mapflow#how-to-connect-to-maxar-securewatch for details on limitations)
## 1.3.1: Fix forest styles
##  1.3.0: 
    - Simplify Maxar URL forming: no 'Get URL' button anymore, just enter you credentials, and the link's there.
    - The plugin's version is displayed in Help in case you need it for a support request.
    - A registration link is added to the login dialog.
    - UI improved.
## 1.2.0: 
    - Remove the Feature ID field as unnecessary. The FID is added to the URL based on the metadata table selection.
## 1.1.2: 
    - Display an alert if no AOI is selected when requesting Maxar metadata.
## 1.1.1: 
    - Add missing translations.
## 1.1.0: 
    - Add support for QGIS 3.10, 3.12 and 3.14
