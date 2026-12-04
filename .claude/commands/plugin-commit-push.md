Commit and push changes in the Mapflow QGIS plugin — always confirm with the person before committing and again before pushing.

Checkout `R`: $ARGUMENTS if given; else this repository's root. Every git command as `git -C "$R" …`.

1. `git -C "$R" status -sb`, `git -C "$R" diff --stat`, `git -C "$R" diff` — understand what changed. `git -C "$R" log --oneline -10` for the style.
2. **Branch.** Never commit on `dev` or `master`, or on `feature/mapflow-next` unless the person says so. The repo's branch prefixes: `feature/`, `fix/`, `chore/`, `refactor/`, `test/` — cut from `origin/$BASE`. **Base branch `BASE`:** `git -C "$R" fetch origin dev:refs/remotes/origin/dev master:refs/remotes/origin/master` (works on a single-branch clone). `BASE` = `dev` if `git -C "$R" ls-tree -d origin/dev mapflow_next` prints something, else `master` — as of 2026-12 `dev` is stale and has no `mapflow_next/`, so 4.x work branches from and merges into `master` (PRs #399, #402), despite `AGENTS.md`. Say which base you use and why. If a new branch is needed, propose the name and ask.
3. If `/plugin-verify` hasn't run on these changes, run it. Report failures; don't commit over a failure without the person's go-ahead.
4. **Show the person** the files and the proposed message; wait for an explicit yes.
5. Stage explicit paths (`git -C "$R" add <paths>`), never `-A` blindly; never `.plans/`, zips, `test-results/`, `__pycache__`, screenshots under `docs/screens/` unless that is the change.
6. Message — the plugin's convention (`AGENTS.md` § WHERE THE WHY GOES):
   ```
   <type>: <what changed for the user>           (types: feat, fix, refactor, chore, docs, spec, test)

   <WHY: the cause, the constraint, the trade-off — not a list of what the diff already shows>

   ## Manual test
   <new behaviour to try; regression surface and the symptom to watch for — or "none">
   ```
   The `## Manual test` section is required (the release checklist is built from it). No `Co-Authored-By` trailer: the repo turns it off (`.claude/settings.json` `includeCoAuthoredBy: false`).
7. Commit with a HEREDOC message. Then **ask before pushing**, naming the branch.
8. `git -C "$R" push -u origin <branch>`. Never force-push; never push to `dev`/`master`.
9. Say what was pushed and offer `/plugin-pr`.
