Quick check of the Mapflow QGIS plugin before a commit (~30 s). For the full run with Qt 6 pages and the end-to-end test, use the `plugin-check` skill.

Checkout `R`: $ARGUMENTS if given; else this repository's root. Use absolute paths and `git -C "$R"`; run commands in a subshell `(cd "$R" && …)`. Don't start a session-level `cd` into the plugin repo — its `.claude/settings.json` denies raw `git`/`python3` there.

Tools: `Q=/Applications/QGIS-LTR.app/Contents/MacOS/bin/python3`, `T=~/.local/share/mapflow-plugin-tools/bin` (paths for macOS with QGIS-LTR; missing → see the `plugin-check` skill to recreate it).

Run all, even after a failure:
1. Core tests: `PROJ_DATA=/Applications/QGIS-LTR.app/Contents/Resources/proj GDAL_DATA=/Applications/QGIS-LTR.app/Contents/Resources/gdal QT_QPA_PLATFORM=offscreen $Q -m pytest -q -p no:cacheprovider tests/test_core.py`
2. flake8: `$T/flake8 --max-line-length=120 mapflow_next tests tools`
3. bandit: `$T/bandit -r mapflow_next --quiet` (ignore "nosec encountered … no failed test" warnings)
4. detect-secrets: `$T/detect-secrets-hook $(find mapflow_next tests tools -type f)`
5. Qt 6: `$T/python tools/qt6_check.py mapflow_next tests tools`

Report a table: check → pass / FAIL (first relevant lines, `file:line`). Say the checkout, branch and commit. Don't fix anything unless asked; if asked, fix in code — never add `extend-ignore`.
