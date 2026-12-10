---
name: plugin-check
description: Use after changing the Mapflow QGIS plugin (mapflow_next/) and before a commit or PR, or when asked to run the plugin's tests, lint or Qt 6 checks locally — the plugin's equivalent of /done.
---

# Plugin check (Mapflow QGIS plugin)

Runs the plugin's CI checks on a developer's Mac without `agent-make` (not installed) and, for the end-to-end test,
with Docker when it is running. Same tool versions as `Dockerfile.tests`, so green here predicts green in CI
and a clean scan at plugins.qgis.org.

## Which checkout

The argument, if given (a path); otherwise this repository's root. Call it `$R`. Say which one you checked, its branch and commit
(`git -C "$R" log -1 --format='%h %s'`), in the report.

Run every command with absolute paths and `git -C "$R"` — **don't `cd` into the plugin repo and run raw
`git`/`make`/`python3`**: its `.claude/settings.json` denies them when the session starts there.

## Tools (macOS with QGIS-LTR; on another install, find the same pieces)

- `Q=/Applications/QGIS-LTR.app/Contents/MacOS/bin/python3` — QGIS 3.40's Python (3.9, has pytest).
  Needs `PROJ_DATA=/Applications/QGIS-LTR.app/Contents/Resources/proj` and
  `GDAL_DATA=/Applications/QGIS-LTR.app/Contents/Resources/gdal`, or GDAL prints "Cannot find proj.db".
- `T=~/.local/share/mapflow-plugin-tools/bin` — venv with flake8 7.3.0, bandit 1.9.4, detect-secrets 1.5.0
  (the `Dockerfile.tests` pins), pytest, PyQt6. If it is missing, recreate it:
  `python3 -m venv ~/.local/share/mapflow-plugin-tools && ~/.local/share/mapflow-plugin-tools/bin/pip install -q flake8==7.3.0 bandit==1.9.4 detect-secrets==1.5.0 pytest PyQt6`.
  If `Dockerfile.tests` pins other versions, follow the file.

## Steps (run all, even after a failure — report every result)

Run each from `$R` as the working directory via a subshell (`(cd "$R" && …)`), with `-p no:cacheprovider`
on pytest so no `.pytest_cache` appears in the repo.

| # | Check | Command | Time |
|---|---|---|---|
| 1 | Core tests (pure Python + source checks) | `PROJ_DATA=… GDAL_DATA=… QT_QPA_PLATFORM=offscreen $Q -m pytest -q -p no:cacheprovider tests/test_core.py` | ~7 s |
| 2 | flake8 | `$T/flake8 --max-line-length=120 mapflow_next tests tools` | ~5 s |
| 3 | bandit (blocking at qgis.org) | `$T/bandit -r mapflow_next --quiet` — "nosec encountered … but no failed test" warnings are noise | ~5 s |
| 4 | detect-secrets (blocking at qgis.org) | `$T/detect-secrets-hook $(find mapflow_next tests tools -type f)` | ~5 s |
| 5 | Qt 6 static check | `$T/python tools/qt6_check.py mapflow_next tests tools` | ~2 s |
| 6 | Pages on Qt 6 | `QT_QPA_PLATFORM=offscreen $T/python -m tests.qt6_ui` ("N/N checks passed on Qt 6") | ~10 s |
| 7 | End-to-end, QGIS 3.28 + QGIS 4 | Docker only, see below | minutes |

### Step 7: end-to-end

`tests/e2e_flow.py` does **not** run on a local macOS QGIS: `tests/qgis_env.py` stops it ("Stopped: the test
would use your real QGIS settings…") because QGIS 3.40 on macOS ignores the temporary profile folder. That
guard protects the real profile and auth database — never bypass it.

- `docker info` succeeds → run `make -C "$R" test-qgis3` and `make -C "$R" test-qgis4` (each builds its image
  first; the first build downloads the qgis/qgis images, several GB — say so before starting it).
- Docker not running → don't start it on your own; report step 7 as **not run** and offer `open -a Docker`.

## Report

One table: check, result (pass / FAIL / not run), and for a failure the first relevant lines and the
`file:line`. Then:
- the checkout, branch and commit checked;
- for each failure, the cause in one line, and whether this change caused it: is the failing file, or what
  it tests, in `git -C "$R" diff --stat` (or in the branch's diff against `origin/dev`)?;
- what was not run and why.

Do not fix anything unless asked. A lint finding is fixed in code, not with `extend-ignore` (the plugin's
`AGENTS.md` § STATIC ANALYSIS). A `# nosec` takes the form `# nosec B105  # reason`.
