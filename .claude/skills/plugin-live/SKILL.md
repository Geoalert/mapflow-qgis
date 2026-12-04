---
name: plugin-live
description: Use when the Mapflow QGIS plugin change has to be seen in the real QGIS on a developer's Mac — "check it in QGIS", "reload the plugin", "why does QGIS still show the old behaviour", switching QGIS to another checkout or branch, or switching the plugin between production and duty.
---

# Plugin live in QGIS (macOS)

Tests run on a mock; this is how a change gets in front of a real QGIS and the real backend.

## Where things are (macOS, QGIS-LTR; check on your machine)

- QGIS: `/Applications/QGIS-LTR.app` (3.40). Profile: `~/Library/Application Support/QGIS/QGIS3/profiles/default/`;
  settings file: `…/default/qgis.org/QGIS3.ini`.
- Plugins folder: `…/default/python/plugins/`. **`mapflow_next` there is a symlink**, and it decides which code
  QGIS runs. It can point to a different clone of mapflow-qgis than the one you edit, on another branch and
  weeks behind — always check it.
  `mapflow-dev` / `mapflowDev` link to the 3.x plugin (`mapflow-qgis/mapflow`), `mapflow` is an installed 3.x copy.
- Plugin Reloader (`plugin_reloader`) makes reloads fast; install it from the plugin manager if missing.
- Environment: QGIS global variable `mapflow_env` (`production` when empty, or `duty`), stored under
  `[variables]` in `QGIS3.ini`; `mapflow_ru=true` switches the domain to mapflow.ru. Read in
  `mapflow_next/config.py`. Sign-in and tokens are kept per environment.

## Steps

1. **Which code will QGIS run?**
   `readlink ~/Library/Application\ Support/QGIS/QGIS3/profiles/default/python/plugins/mapflow_next`, then
   `git -C <that checkout> status -sb` and `git -C <that checkout> log -1 --format='%h %cs %s'`. Say it to the person:
   checkout, branch, commit, and how far behind its remote it is (`git -C … fetch` first).
2. **Point QGIS at the code to test**, if it isn't already:
   - same checkout, other branch: `git -C <checkout> switch <branch>` — only with a clean `status`; otherwise ask.
   - other checkout: `ln -sfn "<checkout>/mapflow_next" "…/plugins/mapflow_next"` (what `make link` does).
     Tell the person the old target, so they can switch back.
3. **Load it.** Changing the symlink or the branch does nothing to a running QGIS. Ask the person to either
   - Plugins → Plugin Reloader → choose `mapflow_next` → Reload (fast; a change to `plugin.py`, `metadata.txt` or
     resources may still need a restart), or
   - quit and reopen QGIS. Don't quit their QGIS yourself — unsaved projects.
4. **Environment.** If the test needs duty: Settings → Options → Variables → `mapflow_env` = `duty`, then reload.
   Reading `QGIS3.ini` is fine; don't edit it while QGIS is running (QGIS rewrites it on exit).
5. **Watch it.** Errors: View → Panels → Log Messages (the plugin logs failed requests there, never request
   bodies) and the Python error dialog. What was actually sent for a run: open the processing in Mapflow Web
   or `GET /rest/processings/{id}/v2` (stored `params`, `blocks`, `meta`) and `/aois`.
6. **Seeing the screen.** You can't see QGIS. Ask the person for a screenshot or to describe it; or, if
   the computer-use tools are available and they agree, take one.

## Report

Which checkout/branch/commit QGIS runs now, which environment, what the person needs to do (reload/restart),
and — after they try — what happened against what was expected.

## Common mistakes

| Mistake | Instead |
|---|---|
| Testing a fix in QGIS while the symlink points to another checkout | Step 1 every time |
| Switching branch with uncommitted changes in the linked checkout | `status` first; ask |
| Assuming the reload picked up a `plugin.py` or resource change | Restart QGIS |
| Testing on production what should be tried on duty | Check `mapflow_env` before a paid run |
