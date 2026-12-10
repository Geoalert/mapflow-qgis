Run the Mapflow QGIS plugin's linters and fix what they find.

Checkout `R`: $ARGUMENTS if given; else this repository's root. Run in a subshell `(cd "$R" && …)`; `T=~/.local/share/mapflow-plugin-tools/bin`.

1. `$T/python tools/qt6_check.py --fix mapflow_next tests tools` — rewrites unscoped Qt enum names (`Qt.AlignLeft` → `Qt.AlignmentFlag.AlignLeft`); then run it again without `--fix`.
2. `$T/flake8 --max-line-length=120 mapflow_next tests tools`
3. `$T/bandit -r mapflow_next --quiet`
4. `$T/detect-secrets-hook $(find mapflow_next tests tools -type f)`
5. Fix each finding in code and re-run until clean. Rules (the plugin's `AGENTS.md` § STATIC ANALYSIS):
   - never add `extend-ignore` / `ignore` to `.flake8`;
   - a bandit suppression only with a reason: `# nosec B105  # reason`;
   - a detect-secrets hit in a test fixture: change the value, don't widen the baseline.
6. Show `git -C "$R" diff --stat` and summarize what changed. Don't commit.
