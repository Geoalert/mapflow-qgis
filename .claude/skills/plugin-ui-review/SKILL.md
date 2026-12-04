---
name: plugin-ui-review
description: Use after a UI change in the Mapflow QGIS plugin (mapflow_next/ui, theme, icons, texts) or when asked to review how the plugin's panel and dialogs look — clipped or wrapped labels, things that don't fit the narrow dock, uneven buttons, dark theme problems, missing loading/empty/error states.
---

# Plugin UI review (Mapflow QGIS plugin)

Render the plugin's pages, look at them as a user would, compare before and after the change, fix, and
render again. The plugin's UI is built in code (`mapflow_next/ui/`, no `.ui` files) and lives in a QGIS dock
that can be as narrow as **320 px**.

Checkout `$R`: the argument, else this repository's root.
Use `git -C "$R"` and absolute paths (its `.claude/settings.json` denies raw `git`/`python3` in a session
started inside it). Screenshots go to the scratchpad, never into the repo.

## Getting screenshots

| Source | Command | What you get |
|---|---|---|
| **Qt 6 pages** (no QGIS, no Docker — default) | `(cd "$R" && QT_QPA_PLATFORM=offscreen ~/.local/share/mapflow-plugin-tools/bin/python -m tests.qt6_ui <dir>)` | ~14 PNGs `q6-*.png` at 400 px wide: sign-in, start, run, tile layers, processings, imagery, My imagery, gallery, picker, projects, report dialog, dark theme. ~10 s |
| End-to-end flow (Docker running) | `make -C "$R" screens` → rewrites `"$R"/docs/screens/*.png` | the whole flow in real QGIS 3.28 offscreen (~25 screens, results on the map). Writes into the repo: copy out, then `git -C "$R" checkout -- docs/screens` unless updating them is the task |
| Real QGIS | the `plugin-live` skill; the person sends screenshots | true fonts, real dock width, real data |

The venv is set up by the `plugin-check` skill. The Qt 6 path draws through `tests/qt6_shim` (a stand-in for
QGIS), so fonts and native styling differ slightly from QGIS; layout, text and colours are faithful.

### Before and after

Render the base too, so a defect is judged against what was there:
`git -C "$R" worktree add <scratch>/base <base>` (base = `origin/dev`, or the branch the change starts from), run
the same command in it into `<scratch>/before`, and the change into `<scratch>/after`. Remove the worktree after.
Look at pairs with the same name. A defect present in both is "existing" — report it, don't fix it unless asked.

### The 320 px width

`qt6_ui` renders at 400 px. For the narrow dock, add a temporary script in the scratchpad (not the repo) that
imports the page the change touched, the way `tests/qt6_ui.py` builds it, resizes it to 320 wide and grabs it;
or ask the person to drag the dock to its narrowest in QGIS.

## What to look for

Read every screenshot the change could affect — whole page, not just the edited widget.

- **Text**: clipped or elided labels, a word wrapped alone, text running under an icon or the edge, mixed case
  or wording for the same thing on two pages, numbers without units or with inconsistent formatting.
- **Fit at 320 px**: nothing forces horizontal scrolling, buttons in a row don't squash their labels, long
  project/collection/model names elide instead of widening the panel.
- **Consistency**: sibling controls of the same kind share height, padding, corner radius, icon size and
  alignment; section headers align; spacing between cards is even.
- **States**: loading, empty, error, disabled, signed out, read-only project — each has a message and a way
  out; a disabled button says why.
- **Dark theme** (`q6-12-dark*.png`): text and icons readable, no light-only colours, borders visible.
- **Actions**: the main action is clear and one per area; destructive actions look different and confirm.

## Fixing

- Colours, sizes and fonts come from `mapflow_next/ui/theme.py`; icons from `ui/icons.py`. Reuse them, don't
  hard-code.
- Qt 5/6: scoped enums, `exec()`, Qt only through `qgis.PyQt` (`docs/DEVELOPMENT.md` § QGIS 3 and QGIS 4).
- A layout or text change can break e2e checks that read labels: run the `plugin-check` skill afterwards.
- Change only what the review found; ask before a redesign of a whole page.

## Report

1. Checkout, branch, base, and which screenshots were rendered (source and width).
2. Findings, most visible first: screen (`q6-…png`), what is wrong in user terms, new or existing, and the
   widget/file responsible. Show the image when it helps.
3. After fixes: the same screens re-rendered, each finding marked fixed / left (why).
