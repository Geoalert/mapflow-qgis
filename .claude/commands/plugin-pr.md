Open a pull request for the current branch of the Mapflow QGIS plugin (github.com/Geoalert/mapflow-qgis), into the base branch.

Checkout `R`: $ARGUMENTS if given; else this repository's root.

1. **Base branch `BASE`:** `git -C "$R" fetch origin dev:refs/remotes/origin/dev master:refs/remotes/origin/master` (works on a single-branch clone). `BASE` = `dev` if `git -C "$R" ls-tree -d origin/dev mapflow_next` prints something, else `master` — as of 2026-12 `dev` is stale and has no `mapflow_next/`, so 4.x work branches from and merges into `master` (PRs #399, #402), despite `AGENTS.md`. Say which base you use and why.
   Branch `B` = `git -C "$R" branch --show-current`. Refuse on `dev`/`master`.
2. `git -C "$R" log --oneline origin/$BASE..HEAD` and `git -C "$R" diff --stat origin/$BASE...HEAD` — the full scope.
   If the log shows commits that aren't this work (the branch was cut from an old or unmerged branch), say so and stop.
3. Not pushed yet (`git -C "$R" status -sb` shows no upstream or "ahead") → run `/plugin-commit-push` steps 7–8 (ask first).
4. Title and body:
   - one commit → its subject and body;
   - several → title under 70 chars in the same `<type>: …` form; body: the WHY in a few lines, then `## Manual test` merged from the commits' sections, then `## Checks` (the `/plugin-verify` table).
   No `🤖 Generated with` line and no co-author line (the repo turns attribution off).
5. Show the title and body; wait for a yes.
6. Create it as a **draft** into `$BASE`:
   - `gh auth status` succeeds → `gh pr create --repo Geoalert/mapflow-qgis --base "$BASE" --head "$B" --draft --title … --body-file <scratch file>`; return the URL.
   - not logged in → give the person `https://github.com/Geoalert/mapflow-qgis/compare/$BASE...$B?expand=1` with the title and body ready to paste, and mention `! gh auth login` for next time.
