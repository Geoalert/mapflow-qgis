# 002_C My Imagery (Data Catalog) API

## Purpose
Define the REST API contracts for data catalog (My Imagery) management consumed by this plugin.

My Imagery is also reachable through **imagery search** (`002_D_search_api.md`), via the
`my_imagery_images` / `my_imagery_mosaics` providers on `POST /catalog/meta`. Those results
carry mostly-empty metadata and their `previewUrl` is on this data-catalog host, no auth required.

## Mosaic Endpoints

### `POST /rasters/mosaic`
Create an empty mosaic (imagery collection).

Request body:
```json
{"name": "string", "tags": ["string"]}
```

### `GET /rasters/mosaic`
List all user's mosaics. Not used by the plugin: an account can hold thousands of collections, and one
response with all of them is too slow and too large for the dock (see the paged listing below).

### `GET /rasters/mosaic/page`
One page of the user's mosaics.

Query parameters:
- `offset`, `limit`: the page.
- `sort`: `created_at` | `name` | `size_in_bytes`; `order`: `asc` | `desc`.
- `tags` (repeatable): only mosaics with these tags.
- `name_contains`: case-insensitive substring match against the mosaic's name **or the filename of any
  image in it**; combined with `tags` as AND. The backend rejects an empty string (`422`): omit the
  parameter to match all.

Response shape:
```json
{"items": [Mosaic, ...], "offset": 0, "limit": 50, "total": 0, "has_next": false}
```
Each item is the same mosaic object as the other endpoints return, with `status_summary`
(`total`, `ready`, `pending`, `in_progress`, `failed`): `status_summary.total` is the number of images.

#### Plugin behaviour
- Collections are listed **50 at a time, newest first** (`sort=created_at&order=desc`), with
  "Show more" while `has_next`. Counts shown to the user ("Collections · N") use `total`, not the
  number loaded.
- **Search is server-side**: the collection search sends `name_contains`, so it finds collections
  beyond the loaded pages and by the names of their images. A search is a separate listing with its
  own pages; clearing it returns to the full listing.
- The My imagery tab has a **Find by name** field (sent as `name_contains` once typing pauses for 400 ms)
  and a **Sort** button: Newest first (`created_at desc`, the default), Oldest first (`created_at asc`),
  Name A–Z (`name asc`) and Largest first (`size_in_bytes desc`). A search or an order other than Newest
  first is a listing of the tab's own, with its own pages, title ("Matching “…” · N") and "Show more"; the
  full listing stays newest first, so the Start tab and the default collection don't change. The order is
  not stored between sessions.
- A collection the plugin needs but hasn't listed (the imagery of a processing run again, a chosen
  collection that scrolled off) is fetched by id with `GET /rasters/mosaic/{id}`; a `404` there means it
  was deleted.
- The periodic refresh reloads the listing from the first page; collections already loaded beyond it stay.

### `GET /rasters/mosaic/{id}`
Get mosaic details (the same mosaic object as in the listings).

### `PUT /rasters/mosaic/{id}`
Update mosaic name/tags. The plugin offers it as "Rename…" in a collection's ⋯ menu (name and tags).

### `DELETE /rasters/mosaic/{id}`
Delete a mosaic and all its images.

### `POST /rasters/mosaic/{id}/image`
Upload an image to an existing mosaic. Multipart form data, 1h timeout. The timeout is a real limit, not
the absence of one: an upload on a dead connection ends after an hour with a message, and the upload
state is cleared so the next upload can start.

### `POST /rasters/mosaic/image`
Create a new mosaic and upload the first image in one request. Query params: `name`, `tags`.

### `GET /rasters/mosaic/{id}/image`
List images in a mosaic.

## Image Endpoints

### `GET /rasters/image/{id}`
Get image details.

Response shape (`ImageReturnSchema`):
```json
{
    "id": "uuid",
    "mosaic_id": "uuid",
    "image_url": "string",
    "preview_url_l": "string",
    "preview_url_s": "string",
    "uploaded_at": "datetime",
    "file_size": 0,
    "footprint": "WKT string",
    "filename": "string",
    "checksum": "string",
    "meta_data": {
        "crs": "string",
        "count": 0,
        "width": 0,
        "height": 0,
        "dtypes": ["string"],
        "nodata": 0.0,
        "pixel_size": [0.0, 0.0]
    },
    "cog_link": "string|null",
    "available_for_download": true
}
```

Field notes:
- `available_for_download`: boolean, defaults to `true` if absent from API response. Indicates whether the image can be downloaded by the user. Images not ingested via `load_data` workflow are not downloadable.

### `PUT /rasters/image/{id}`
Update image (rename). Query param: `name`. **Not used by the plugin**: renaming an image is done in
Mapflow Web.

### `DELETE /rasters/image/{id}`
Delete an image from its mosaic.

### `GET /rasters/image/{image_id}/download`
Returns a presigned S3 download URL for the requested image.

Parameters:
- `image_id`: UUID

Access rules:
- Requires authenticated user
- User must own the mosaic containing the image (returns `404` otherwise, to not reveal existence)
- Image must have been ingested via the `load_data` workflow (returns `403` otherwise)
- `data_available` must be `true` (returns `409` otherwise)

Response shape:
```json
{
    "download_url": "https://...",
    "filename": "image.tif",
    "expires_in": 3600
}
```

Errors:
- `404`: image not found or user has no access
- `403`: image is not downloadable (not ingested via `load_data`)
- `409`: image data is not yet available

Notes:
- The presigned URL allows direct download from S3 without credentials; no data transfer through the service.
- URL expiry is configurable via `DOWNLOAD_URL_EXPIRY` (default 3600 seconds).
- The download restriction to `load_data` images prevents misuse of the service as a general file exchange.

#### Client-side download (plugin behavior)
After receiving the response, the plugin asks the user where to save the image (the dialog suggests
`filename`) and fetches `download_url` directly, without Mapflow credentials.

- **Streamed to disk:** the response body is written to disk as it arrives. The plugin never holds the
  whole image in memory: images can be several GB, beyond what Qt5 can hold in one buffer (2 GiB).
- **Atomic replace:** data goes to a temporary file next to the target, which replaces the target only
  once the download has completed successfully. On any failure the target path is left untouched — no
  partial file is created, and a file already at that path is kept.
- **Completes however long it takes:** an in-flight download stays alive until it finishes; its
  completion is never lost, whatever the download's duration.
- **Target not writable:** if the target file cannot be opened for writing, the user is told why and no
  download request is sent.
- **Outcome shown to the user:** on success, a message-bar notice "Image saved to {path}". On a network,
  HTTP or disk error, a plain error message with the reason.

## Storage Endpoints

### `GET /rasters/memory`
Get user storage limits and usage.

Response shape (`UserLimitSchema`):
```json
{
    "memoryLimit": 0,
    "memoryUsed": 0,
    "memoryFree": 0,
    "maxUploadFileSize": 0,
    "maxPixelCount": 0
}
```

#### Plugin behaviour
- The plugin asks for the limits when My imagery opens and before an upload. `maxUploadFileSize` and
  `maxPixelCount` replace its built-in limits (2 GB, 30,000 px a side), which remain only as the fallback
  when the request fails: an account with larger limits must not be refused locally.
- An upload larger than `memoryFree` is refused before anything is sent, with a message that names the
  free space.
- My imagery shows a **Storage** badge next to Collections when the used storage and a positive
  limit are known. It shows used storage and the limit in GB, a usage bar, and a link to billing
  in Mapflow Web.
- The plugin requests fresh usage after successful uploads and every 20 seconds while My imagery
  is visible. A failed display refresh keeps the last known values.
- A negative `memoryFree` is valid when an account is over quota. Used storage is calculated as
  `max(0, memoryLimit - memoryFree)` when both values are available, with `memoryUsed` as the fallback.
  The badge shows the actual usage above the limit with a full bar. It has no separate free-space line.

## Error Model
Data catalog errors use format: `{"detail": {error_data}}`.
