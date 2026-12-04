---
name: mapflow-parity
description: Use when comparing what the Mapflow QGIS plugin (mapflow-qgis, mapflow_next/) and Mapflow Web (mapflow-client) send to or show from the Mapflow backend — starting a run, the price, imagery and zoom, My imagery, projects, results — or when someone reports that the plugin and the web disagree (a different price, zoom, options, area, missing AOI names, a run that works in one and fails in the other).
---

# Mapflow parity: plugin vs web vs backend

## Core principle

**The backend decides; the web is a witness, not the reference.** A difference matters only when the
backend treats the two requests differently, or when the user sees different things for the same choice.
Either client can be the wrong one.

Where everything lives in the three repos, the traps and the divergences already found: [map.md](map.md).
Read it first — it saves the whole search. Re-check any line you build a finding on: the code moves.

## Method

1. **Name the user action(s)** in scope: "start a run", "see the price", "pick My imagery", …
2. **For each action, fill every row of the dimension table below, on both sides.** The question names one
   slice; the bug is usually in a row nobody asked about. A row with nothing to compare gets "same" or
   "n/a" — never leave it out.
3. **Settle each difference at the backend** (`white-maps-backend`, `origin/master` — see map.md for how to
   read it): what does it accept, what does it do with each variant, what does it default to when a field is
   absent.
4. **Classify** each difference by its effect on the user (impact classes below). A wire difference the
   backend treats identically is not a finding — list it under "Same in effect".
5. **Write the report** in the shape given under Report.

### Dimensions (all required, per action)

| # | Dimension | What to compare |
|---|---|---|
| D1 | Endpoint | method, path, version (`/v2`), query string |
| D2 | Body shape | every field and its JSON type; what is omitted vs sent as null/empty |
| D3 | **Pre-filled values** | what the form sets before the user touches it: default options (`defaultEnabled`), zoom, name, project, imagery |
| D4 | Calls before the request | price, zoom check (`/select_zoom`), image validation, limits — and what each blocks |
| D5 | Area | which geometry: drawn, layer, selected features, clipped to imagery; `geometry` vs `aoiDetails`; MultiPolygon split; overlaps |
| D6 | What is shown from the answer | rounding, local estimates, which answer wins when several are in flight |
| D7 | Errors and refusals | what the user sees on 4xx/5xx, a late answer, sign-out mid-request |

### Impact classes (rank findings in this order)

- **MONEY** — the price shown, or what is run and charged, differs for the same choice.
- **DATA** — something stored differs or is lost (AOI names, metadata, params a later "Run again" reads).
- **UX** — different defaults, warnings or checks; the user can end up somewhere the other client prevents.
- Same in effect — the wire differs, the backend treats it the same. Not a finding.

### Evidence (every finding carries one)

- **LIVE** — seen in a real request or stored processing (how: map.md § Checking live).
- **CODE** — traced in both clients *and* in the backend code.
- **CLIENT-ONLY** — traced in the clients, backend behaviour inferred. Say what would settle it.

## Proposing fixes

- Plugin: `spec/` is its contract (`AGENTS.md` § SPECIFICATION GUIDELINES). A fix that contradicts a spec file
  is a **spec delta for the user to approve**, not a code change — name the spec section. A fix that changes
  what is sent also changes `tests/mock_server.py` (the mock must model the backend) and the tests that assert
  the body (`tests/test_core.py`, `tests/e2e_flow.py`).
- Web: in the run wizard, `$params` is the source of truth for `sourceParams`; launch and price build the body
  separately and must stay in step (map.md).
- A fix may belong on the web side, or in the backend. Say which and why.

## Report

The report is, in this order:

1. **Verdict** — one or two sentences: do the clients agree for this action, and the most serious difference.
2. **Findings**, most severe first. Each one:
   ```
   ### <n>. <what differs, in user terms> — MONEY|DATA|UX · LIVE|CODE|CLIENT-ONLY
   Plugin: <behaviour> (`path:line`)
   Web: <behaviour> (`path:line`)
   Backend: <what it does with each> (`path:line` on origin/master)
   User sees: <concrete scenario: choice → what each client shows/does>
   Fix: <side, change, spec section if any>
   ```
3. **Same in effect** — one line each: the difference and why the backend makes it harmless.
4. **Dimension table** — the D1–D7 grid for each action, "same" / "n/a" / finding number.
5. **Not checked** — what you could not verify and what would settle it.

Write it in the language the person asked in.

## Common mistakes

| Mistake | Instead |
|---|---|
| Treating the web as correct and listing "plugin differs" | Ask the backend; the web has its own bugs (map.md lists some) |
| Answering only the slice in the question | Fill D1–D7; pre-filled values (D3) is the row most often missed |
| Ranking a type difference the backend accepts above a price difference | Rank by impact class; same-in-effect goes to its own section |
| "Backend must support it, the web sends it" | Read the case class on origin/master; deployed duty/prod can lag |
| Testing the plugin live in QGIS without checking which checkout QGIS loads | map.md § Checking live |
