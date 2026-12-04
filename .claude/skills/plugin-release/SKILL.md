---
name: plugin-release
description: Use when preparing a release of the Mapflow QGIS plugin (mapflow_next/) — bumping the version, writing the changelog, building the release checklist of what to test by hand, reviewing the release candidate before the PR into master, or packaging the zip for plugins.qgis.org.
---

# Plugin release (Mapflow QGIS plugin)

Git flow: work merges into `dev`; a release is a PR `dev → master`, then a `v*` tag. On that PR, CI runs
`.github/workflows/release-review.yml` (the `release-reviewer` agent); a CRITICAL finding fails it. This skill
does the parts nobody automates and runs the same review locally first, so the PR isn't the first time
anyone sees the findings.

Checkout `$R`: the argument, else this repository's root — it must be a full clone with `dev`, `master` and
the tags (a `--single-branch` clone lacks them). Use `git -C "$R"` and absolute paths (the repo's
`.claude/settings.json` denies raw `git` in a session started inside it). `git -C "$R" fetch` first.

## 1. What is in this release

- Previous release `P`: the argument, else `git -C "$R" describe --tags --abbrev=0 --match 'v*' origin/master`.
- Candidate `C`: `origin/dev` (or the branch named). Commits: `git -C "$R" log --format='%h %s' P..C`.
- Flag commits that touch `Makefile` or `Dockerfile.tests`: they must reach `master` for `agent-make` to work
  (the plugin's `AGENTS.md` § BRANCH MODEL).

## 2. Manual test checklist

Each commit message has a `## Manual test` section ("new behaviour to try, regression surface, symptom to
watch for", or `none`). Collect them: `git -C "$R" log --format='--- %h %s%n%B' P..C`, take the text from
`## Manual test` to the next `##` or the end.

Produce the checklist:
- grouped by area of the plugin (sign-in, run form, imagery, My imagery, processings, results, projects,
  QGIS 3/4), not by commit;
- each item: what to do, what should happen, the commit `%h`;
- merge duplicates; drop `none`;
- a separate list: **commits with no `## Manual test` section** (not `none` — missing). Those are the gaps
  `AGENTS.md` warns about; ask the person whether each needs a test.
- mark items that need duty, a paid run, QGIS 4, or a specific account (team, read-only share).

## 3. Version and changelog

- `mapflow_next/metadata.txt`: `version=` (semver; minor for features, patch for fixes only),
  `experimental=`, `qgisMinimumVersion` / `qgisMaximumVersion`, and `changelog=` — newest version first,
  indented lines `- …`, written for users (what changed for them), not commit subjects.
- Draft the new changelog entry from the commits; show it to the person before writing it.
- Check that README's supported QGIS versions match `qgisMinimumVersion`.
- Version bump and changelog are a commit on a `chore/` branch into `dev` — ask before committing
  (and the plugin repo forbids `Co-Authored-By` trailers: `.claude/settings.json` turns them off).

## 4. Checks and review

1. Run the `plugin-check` skill on `C` (all steps; step 7 needs Docker).
2. Run the release review locally: dispatch a subagent with the content of
   `"$R"/.claude/agents/release-reviewer.md` as its instructions, the candidate checked out read-only (a
   worktree: `git -C "$R" worktree add <scratch>/rc C`), "Previous release: P". It returns
   Verdict BLOCK / SHIP WITH FIXES / SHIP and findings. Remove the worktree afterwards.
3. Optional, for MONEY-path changes: the `mapflow-parity` skill on what changed (run form, price, imagery).

## 5. Package

`make -C "$R" zip` → `mapflow_next-<version>.zip` (excludes `__pycache__`). Check it opens in QGIS:
Plugins → Install from ZIP, in a profile other than the person's main one, or tell them to.
**Never upload to plugins.qgis.org, push tags, or merge to master yourself** — those are the person's steps.

## Report

1. Release `P → C`: number of commits, version proposed, watched-file commits if any.
2. Changelog draft.
3. Manual test checklist (grouped) + commits missing a Manual test section.
4. plugin-check table and release-review verdict with CRITICAL/MAJOR titles.
5. What the person does next, in order (PR dev → master, wait for CI review, tag, upload zip).
