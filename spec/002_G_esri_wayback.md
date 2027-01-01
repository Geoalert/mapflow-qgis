# 002_G Esri Wayback

## Purpose
Esri World Imagery Wayback is Esri's archive of World Imagery: one **release** each time Esri republished it,
about 200 since 2014. Mapflow runs a model on a release as XYZ tiles. The user picks a **capture date**, never a
release number.

The plugin offers it in two ways:
- **One image** for any model that runs on tiles: "Esri Wayback" in the run form's imagery list.
- **Change detection**: two images of one place, on two dates.

Mapflow Web does the same (mapflow-client, branch `feat/wayback-server-metadata`, December 2026). The plugin follows
it rule for rule, so one area gives the same dates, the same default choice and the same request in both clients.

## What Mapflow accepts

### The source
```json
{"imagerySearch": {"dataProvider": "esri_wayback", "imageIds": ["48232"], "zoom": 17, "acquisitionDate": "2013-10-14"}}
```
- Only as `imagerySearch`, only in the v2 API, with exactly one release: a positive integer as a string. Anything
  else is a 400 (`EsriWayback.scala` on backend `origin/master`). Mapflow builds the tile URL itself.
- `zoom` is the zoom the model gets (§ Zoom).
- `acquisitionDate` (`YYYY-MM-DD`) is written into the result's features (§ The date sent with the run). Absent →
  the features have no date. A malformed one is a 400.
- One image: `params.sourceParams`. Change detection: `params.sources`, two such items, **the older image first**.

### The provider row
`esri_wayback` is also a row of `/user/status` › `dataProviders` ("Esri Wayback", default for every account,
`pricePerMp` 0), but Mapflow refuses it as `dataProvider`: "Esri Wayback is available only as imagerySearch in the
v2 API". The plugin never offers that row as a basemap: the run form's provider list skips it, and the "Esri
Wayback" entry of § One image takes its place.

### Price
The imagery is free (`pricePerMp` 0, decision of 15–16 Dec 2026): the cost is the model's alone, asked with the same
body as the start (`002_B_processing_api.md` § `POST /processing/cost/v2`).

## The hosts
| What | Address |
|---|---|
| Release list | `https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/WMTSCapabilities.xml` |
| Releases that changed at a point | `https://{wayback,wayback-a,wayback-b}.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tilemap/{release}/{z}/{row}/{col}` |
| Capture dates | Mapflow Web's relay `{web_url}/api/wayback-metadata/World_Imagery_Metadata_{YYYY}_r{NN}/MapServer/{layer}/query` |
| Tiles (the preview layer) | `https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/default028mm/MapServer/tile/{release}/{z}/{y}/{x}` — the row before the column |

- **No requests carry Mapflow credentials** (`Http` with `authorize=False`): none of these hosts is the Mapflow API.
- **The release list comes from `WMTSCapabilities.xml`**, not Esri's `waybackconfig.json` on S3: S3 is blocked from
  most Russian networks, this host is not (checked 14 Dec 2026). Each `<Layer>` gives the title, the identifier
  `WB_{YYYY}_R{NN}` and the release number (in its `ResourceURL`, `/MapServer/tile/{release}/`). The metadata
  service of `WB_2018_R08` is `World_Imagery_Metadata_2018_r08`.
- **Capture dates go through Mapflow's server** (decision of 24 Dec 2026). Esri's metadata host is a single origin
  in us-west-2. From the user's network a new connection to it often stalls for 4–22 s, and sometimes for over a
  minute. From Mapflow's server, the same requests took 3–21 s, and none of 240 stalled (measured 22 Dec 2026).
  The relay takes the same path and the same form as Esri, and passes Esri's answer through. It accepts only
  Wayback metadata layers and does not cache. `{web_url}` follows the domain (`002_api.md` § The `mapflow.ru`
  domain). The relay ships with Mapflow Web's MR !325; until it is deployed, the plugin has no dates.
- **Metadata layer for a zoom**: `23 − zoom`, at most 13 (z10 and coarser).

## Zoom
- **The model's zoom**: `requirements › sources › xyz › recommended › max_zoom`, else 18, clamped into
  `requirements › sources › xyz › required` (`min_zoom`, `max_zoom`). Models that list only the required range
  ("General change detection 14zoom": 14–15, Aero: 19–21) failed on a fixed 18.
  This differs from the basemap rows, which take the lowest recommended zoom (`002_api.md`).
- **The search zoom**: the model's zoom, at most 17. Esri's older images exist only up to z17: at 5 of 6 test points
  the oldest image had no z18.
- One release can hold different images at different zooms: at z15 and z17, the dates differed in 6 of 10 cities.
  So the dates are searched on the zoom the model gets, and an image found only at the search zoom is sent at
  the search zoom.

## Finding the images of an area
1. **The point**: a point inside the area (`pointOnSurface`), rounded to 6 decimals.
2. **The chain** at the search zoom, from the newest release:
   - Ask the release's `tilemap`. If `data[0]` is 0, there is no tile: the chain ends.
   - Otherwise, `select[0]` is the release where the tile last changed. That release is an image. The chain
     goes on from the release just older than it.
   - Releases with the same tile `size` are the same image: keep the oldest of them.
   - Each request has 6 s, and up to 3 attempts, one on each subdomain. Mostly it is the connection that hangs;
     on a new connection the answer comes in under a second.
   - A release that never answers is skipped. If two releases in a row get no answer, and Esri has not answered
     anything yet, the search stops with "Esri Wayback is not answering" and Try again. Before this rule, that
     error came after 185 s.
   - The whole chain has 90 s.
3. **A second chain at the model's zoom**, when it is above 17. It marks which images the model gets in full
   detail. The others are **"less detail"**: they go to the model at the search zoom.
4. **The date of each image**: a metadata query at the point, at the search zoom. The answer gives `SRC_DATE2`
   (milliseconds UTC → `YYYY-MM-DD`), the resolution and the provider.
   - Releases with the same date are one image; the newest release is kept.
   - Each date is asked as soon as the chain finds its release, not at the end of the chain.
   - Each query has 45 s and 2 retries: the first query of a release can take about 30 s, a repeat 0.3 s.
   - At most 6 metadata queries at a time. The query of § The date sent with the run goes first.
5. **The end**: after 15 s without any answer from Esri, the search counts as finished. Late answers still add
   their dates.
6. **The release list** has 15 s and 3 attempts. With Esri down, the error comes in under a minute.
7. **The list**: one row per capture date, newest first, with the resolution and a "less detail" mark. Release
   numbers are never shown.

Nothing is cached between QGIS sessions (`003_local_storage.md`). Within a session, the answers for one point and
zoom are reused.

## One place
Esri dates are searched at one point, but one release is sent for every part of the area. A part in another city
has other dates in the same release (test 22 Dec 2026: Moscow and Munich).

**Rule**: one Esri Wayback processing is one place. A part of the area more than **10 km** from the search point is
another place. The distance is measured from the point to the part's bounding box.

- **Change detection**: no search. The form says "Change detection on Esri Wayback compares two dates of one
  place, and parts of your area are N km apart. Run them as separate processings." Run stays disabled.
- **One image**: the run goes as usual, with a warning under the date: "Dates are for the part of your area at the
  search point. Other parts are up to N km away, and their images may be from other dates."

## The date sent with the run
The date of the list is the date at one point. A release can cover the area with photos from several days.
So, once an image is chosen, the plugin asks for its dates over the whole area:
- A `POST` form to the metadata layer of the image's zoom, with the area as `geometry` (Esri rings),
  `returnGeometry=true`, `maxAllowableOffset=0.00005` and `geometryPrecision=6`. Unsimplified footprints weigh
  1.2 MB per km²; simplified, 170 KB.
- The answer gives each date and its share of the area. A share under 0.1 % is a touch of the edge, and is ignored.

**Which date is sent**:
- **Change detection**: the older image gets its **earliest** date, the newer image its **latest**. So every real
  change lies between the two dates (decision of 14 Dec 2026).
- **One image**: one date → that date; several → no date. The features then have none (Fibery #9491).

Run waits for this answer while Esri is answering. It does not wait when the image already has its date (Run
again). If Esri does not answer, the run may still start, but the form says the features will have no date, and
offers Retry. When the area has several dates, the form lists them.

## One image (any tile model)
- **"Esri Wayback"** is a row of the imagery list, next to the basemaps, for every model that takes tiles.
- The default image is the newest one in full detail, else the newest.
- The dates are a drop-down. The chosen image is added to the map as a temporary XYZ layer of the plugin's group,
  as the other previews are.
- The "less detail" mark says the model gets this image at z17.

## Change detection
- **Which models**: any model with **exactly two sources**, whatever their labels. The new "Buildings change
  detection" names them `image1` and `image2`; `compares_before_after` (labels `before`, `after`) no longer finds
  it (decision of 17 Dec 2026).
- **The imagery**: Esri Wayback only (decision of 29 Dec 2026). The per-image pickers of 4.1 (basemaps, QGIS tile
  layers) stay for models with three sources or more. Run again of a change detection on other imagery restores
  the model and the area, not the imagery.
- **The order**: images go to the model older first. The user picks two dates. "Before" and "After" are not
  shown anywhere (decision of 11 Dec 2026). Each image is named by its capture date, or "Image 1" / "Image 2"
  while it has none.
- **The default pair**: the newest image, and the oldest one in full detail (else the oldest). An older image with
  less detail is the user's own choice.
- **One zoom**: both images go to the model on the same zoom, the lower of the two. At different zooms, a
  difference in detail would come out as changes. Backend `origin/master` does not check this (24 Dec 2026).
- **Comparing the images** (decision of 29 Dec 2026): "Compare on the map" adds both images as previews of the
  plugin's group, the newer one above, and splits the map between them as it does for the results of change
  detection: the older image on the left, the newer on the right, each named by its date. Pressed again, the split
  ends and its previews go. With another date chosen, only the image that changed is replaced.
- **The timeline.** The dates of the area are also shown as a strip over the bottom of the map: a dot per capture
  date, placed by time, dashed for "less detail". A click replaces the nearer of the two chosen dates; a chosen date
  can be dragged or moved one date at a time, never past the other. The strip and the drop-downs always show the same
  pair. The strip opens with the area and can be hidden. It is not shown on a map narrower than 480 px, when there
  are fewer than two images, or when the area is in several places. While the images are compared, a new date changes
  the split map and keeps the line in place.
- At fewer than two images, Run stays disabled and the form says so.

## The processing card
The card names each image by its date and source: "14 Oct 2013 · Esri Wayback, zoom 19". Run again and Duplicate
restore the releases, the zoom and the date.

## Errors
- Esri unavailable: a message in the form, with Try again. Never "Unexpected response from Mapflow"
  (`006_error_reporting.md`): these hosts are not Mapflow.
- No images at the point: "No Esri Wayback images of this area".
- Esri finds images but sends none of their dates: a message in the form, with Try again. Never "no images".
- A refused run (400) is shown as Mapflow's own message, as for any source.

## Open
- **Results of change detection**: colours and counts by image date, not "new" and "missing" (call of
  23 Dec 2026). Waiting for the object format from Eugene Sakharov and Fibery #9535.
- **The relay**: it lives in Mapflow Web. If the Mapflow API gets one, the plugin moves to it.
