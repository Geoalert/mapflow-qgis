# Map: where each side lives

Verified 2026-12-03 against plugin `origin/master` d2bd30a, web `fix/redesign-checklist-104` 27528d1b,
backend `origin/master` 5d9adc61. Line numbers drift; search by the name if a line doesn't match.

## The three repos

| Repo | Path | What to read |
|---|---|---|
| QGIS plugin | this repository (mapflow-qgis) | `mapflow_next/` only (`mapflow/` is the 3.x plugin, in history up to `v3.6.3`). Integration branch is `dev`, releases go to `master`; 4.x work lands on `master` via `feature/mapflow-next`. `git fetch` and read the branch you are asked about. |
| Web | a local clone of mapflow-client | `src/` |
| Backend | a local clone of white-maps-backend | the local checkout is often months old: `git fetch`, then `git show "origin/master:path"`. In zsh **quote the revision** — `$R:src/...` is mangled by zsh's `:s` modifier. |

## Starting a run (`POST /processings/v2`) and the price (`POST /processing/cost/v2`)

**Plugin**
- Body: `RunDraft.payload()` and `ImageryChoice.source_params()` — `mapflow_next/core/draft.py`. The price
  request sends the **same body** as the start (minus tile-layer credentials).
- Calls: `request_cost` / start in `mapflow_next/services/processings.py` (~607–646); HTTP in `mapflow_next/api/client.py`.
- Shown price: `_cost_view` in `mapflow_next/controller.py` (~1505); falls back to a local "≈" estimate
  (`Estimate` in `draft.py`) when the server answer is missing.
- Options: `Model.blocks_payload` (`core/models.py` ~124) sends every optional block as `{name, enabled}`.
  `Block.from_api` (~84) does not read `defaultEnabled`.
- Zoom: scenario's zoom or 18, clamped z17–21 (`core/scenarios.py`, `core/models.py`). No model
  `requirements`, no `/select_zoom`.
- Area: `processed_area` (`draft.py`) clips to My imagery or one catalog image; layer → one geometry in
  `qgis_bridge/aoi.py`. Overlap handling is a spec decision: `spec/002_B_processing_api.md` § AOI area measurement.

**Web**
- Start: `confirmSubmit` in `src/components/run-processing/index.tsx` (~310). Template run:
  `confirmSubmitTemplatePrcessing` (~519, always sends `imagerySearch`).
- Price: `useProcessingCost` in `src/components/run-processing/lib.ts` (~127); sends `geometry: costAoi ?? aoi`.
  `$costAoi` in `src/models/wizard/stores.ts` (~196).
- Area names: `selectedAoiListToAoiDetails` (`run-processing/lib.ts` ~76) — the start sends `aoiDetails`
  (one Polygon per feature, `properties.name`) and no `geometry`.
- Options: `defaultEnabled` applied in `src/shared/lib/model-catalog/lib.ts` (~47) and `setModel` in `src/models/wizard`.
- Zoom: `useRecommendedZoom` in `src/components/map-select-source/sidebar-select-source/step-select-source/use-zoom.ts`
  (model `requirements.sources.xyz|tms.recommended`); `/select_zoom` before a basemap run (`selectZoom` in `src/shared/api/client/index.ts` ~635).
- `$params` (wizard) is the source of truth for `sourceParams`; launch and price are two separate builders
  that have drifted before (empty `{myImagery: {}}` sent to cost, fixed in `bbee3386`).

**Backend** (`src/main/scala/io/geoalert/mapflow/...` on origin/master)
- Request: `CreateAndRunProcessingJsonV2` in `rest/json/ProcessingJson.scala` — `geometry` optional when
  `aoiDetails` is given. Price: `CalculateCostInputV2` in `rest/json/CalculateCostInput.scala` (`wdId`,
  `geometry`, `areaSqKm`, `params`, `blocks`, `aoiDetails`; **no `projectId`**).
- `model/SourceParams.scala` — exactly one branch; `myImagery` takes `imageIds` (≤1) **or** `mosaicId`;
  `zoom: Option[Int]` everywhere.
- Logic: `service/RunProcessingService.scala` (`createAndRunV2` ~349), `service/ProcessingService.scala`
  (`estimateCostDetailsV2` ~1086), `service/CostCalculatorService.scala`. Routes: `rest/ProcessingResource.scala`,
  `rest/CostCalculatorResource.scala`.
- Absent optional block → the model's `defaultEnabled` applies. Area under 1 km² is billed as 1 km²; imagery
  and processing parts are each rounded up.

## Traps

- **circe is lenient with numbers in strings:** `"zoom": "18"` decodes as `Int`. The plugin sends the basemap
  zoom as a string; it works. Not a finding unless something else reads it raw.
- **null siblings:** stored `sourceParams` come back with unused branches as explicit `null`, not absent.
- **Deployed lags master:** a field present on backend `origin/master` may not be on duty/prod yet.
- **QGIS loads a different checkout.** In `~/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/`,
  `mapflow_next` is a symlink that may point to another clone of mapflow-qgis, on
  another branch, than the one you edit. `ls -l` it and `git -C` that clone before trusting
  anything seen in QGIS.
- The plugin's `api/http.py` logs only failed requests (QGIS Log Messages panel), never request bodies.

## Checking live

- **Web:** `pnpm dev` in mapflow-client → `http://localhost:3000`, wired to the **duty** backend, already
  signed in in Chrome. Do the action, then read the request with Chrome MCP `read_network_requests`.
- **Plugin:** QGIS-LTR (`/Applications/QGIS-LTR.app`), after checking the symlink above. To see what was
  sent, start the run and read it back: `GET /rest/processings/{id}/v2` returns the stored `params`,
  `blocks`, `meta`, and `GET /rest/processings/{id}/aois` the areas and their names.
- **Price without starting:** send both bodies to `/rest/processing/cost/v2` on duty with the web's token —
  only if the person agrees; ask first.
- Plugin tests: `tests/mock_server.py` records request bodies, but the end-to-end flow needs Docker; core
  tests run locally — see the `plugin-check` skill. Getting the plugin in front of real QGIS: `plugin-live`.

## Known divergences (2026-12-03 — re-check before reporting)

| Area | Plugin | Web | Impact |
|---|---|---|---|
| Default-on options | ignores `defaultEnabled`, sends them `enabled: false` | pre-enables them | MONEY |
| Default zoom | scenario / 18 | model's recommended max_zoom | MONEY (imagery ≈4× per level) |
| Zoom check | none | `/select_zoom`, warns and lowers | UX |
| Area names | `geometry` only → names lost | `aoiDetails` | DATA |
| Price shown before answer | local "≈" estimate, rounds total once | none (0 + toast on error) | UX |
| Catalog multi-scene | one image | several; clips to union | MONEY on multi-scene |
| Basemap zoom type | string | number | same in effect |
