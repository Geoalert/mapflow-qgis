Review the changes in the Mapflow QGIS plugin (or $ARGUMENTS: files, a branch, or a path to the checkout) for bugs a user would hit, and against the plugin's rules. Report first; fix only what the person approves.

## What to review

Checkout `R`: a path in $ARGUMENTS; else this repository's root. Use `git -C "$R"`.
- **Base branch `BASE`:** `git -C "$R" fetch origin dev:refs/remotes/origin/dev master:refs/remotes/origin/master` (works on a single-branch clone). `BASE` = `dev` if `git -C "$R" ls-tree -d origin/dev mapflow_next` prints something, else `master` — as of 2026-12 `dev` is stale and has no `mapflow_next/`, so 4.x work branches from and merges into `master` (PRs #399, #402), despite `AGENTS.md`. Say which base you use and why. Then the branch's diff `git -C "$R" diff origin/$BASE...HEAD` plus uncommitted `git -C "$R" diff HEAD`. Files named in $ARGUMENTS → only those.
- Read each changed file whole, and the code that calls the changed functions. Read the spec files the change touches (`spec/index.md` points to them) — the spec is the plugin's contract.

## Checklist

**Correctness (what users hit)** — the order of the plugin's `.claude/agents/release-reviewer.md`:
1. Money and the run: what is sent is what the form shows (model, options, area or its clipped part, imagery, zoom, name); no state carried over from an earlier form; Run disabled while something loads; price from the same area/source as the request.
2. Async callbacks: a late answer for an earlier request is dropped; busy flags come down on every exit (success, error, sign-out, project switch, unload); no re-entry through a synchronous cache.
3. Lists vs the server: no partial answer stored as complete; deletions disappear; paging doesn't hide items.
4. QGIS object lifetimes: compare layers by stored id (`layersRemoved` fires after deletion); disconnect only live objects; map tools, rubber bands, timers, dialogs, actions removed in `unload()`; reload leaves no duplicates.
5. Auth: tokens only in the QGIS auth database — never in settings, logs, URLs or reports.
6. API: request bodies match what the backend accepts (for a body the web also sends, the `mapflow-parity` skill).

**Rules**
- Qt 5 and 6 (`docs/DEVELOPMENT.md` § QGIS 3 and QGIS 4): Qt only via `qgis.PyQt`; scoped enums; `exec()`; menu items via `widgets.menu_action`; mouse positions via `widgets.event_pos`; geometry types from `qgis_bridge/compat.py`; nothing newer than `qgisMinimumVersion` (3.28).
- Layers: `core/` stays pure Python (no Qt, no QGIS); HTTP only in `api/`; state with signals in `services/`; map-side code in `qgis_bridge/`; UI built in code in `ui/`, colours and sizes from `ui/theme.py`.
- Tests: new behaviour has a check in `tests/test_core.py` or `tests/e2e_flow.py`; a changed request body is mirrored in `tests/mock_server.py`.
- Comments describe the code as it is, not its history (`instructions/delivery.md`); no debug output; `# nosec` only with a reason.
- Spec: behaviour that contradicts or goes beyond `spec/` is a finding — the fix is a spec delta for the person to approve, not silent code.

## Verify before reporting

For each finding: trace it from a user action (click, signal, network answer) to the line; look for the guard you might have missed; drop it if you find one. Never report a line you haven't read.

## Report

Findings most severe first, each: `CRITICAL|MAJOR|MINOR|NIT` · `path:line` · what goes wrong for the user (scenario) · the fix. CRITICAL = wrong paid run, data loss, crash/hang on sign-in/run/results, credentials exposed, plugin not loading on a supported QGIS. Then "Checked and fine" (one line per area) and "Not checked". Then ask which findings to fix; after fixing, run `/plugin-verify`.
