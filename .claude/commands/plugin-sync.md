Bring the plugin checkout that QGIS runs up to date, so QGIS shows the latest code.

1. Find what QGIS runs: `readlink ~/Library/Application\ Support/QGIS/QGIS3/profiles/default/python/plugins/mapflow_next` → checkout `R` (the folder above `mapflow_next`). If $ARGUMENTS names a branch, that is the target branch; else the checkout's current branch.
2. `git -C "$R" status -sb`. Uncommitted changes → stop and show them; ask what to do (never stash or discard on your own).
3. `git -C "$R" fetch origin <branch>:refs/remotes/origin/<branch>` (works on a single-branch clone); if switching, `git -C "$R" switch <branch>` (create tracking if needed).
4. `git -C "$R" pull --ff-only`. Not fast-forward (local commits) → stop and explain; don't rebase or reset.
5. Report: branch, old → new commit, `git -C "$R" log --oneline <old>..HEAD` (up to 15 lines).
6. Tell the person to reload: Plugins → Plugin Reloader → `mapflow_next` → Reload, or restart QGIS if `plugin.py`, `metadata.txt` or resources changed (check with `git -C "$R" diff --stat <old>..HEAD`).
