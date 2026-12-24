# Removing a Feature

Features, seasonal themes, and event landmark packs are isolated behind registries so they can be removed cleanly without touching the engine, UI shell, profiles, or stats store.

## Removing a Farm Feature (e.g. `auto_mine`)

1. Delete the feature folder: `src/rbx_manager/features/<id>/`
2. Delete its import and entry (1 line) in `src/rbx_manager/features/registry.py`
3. Delete its tests and fixtures: `tests/features/<id>/`
4. Run verification:
   ```powershell
   .\.venv\Scripts\python.exe -m compileall -q .\src .\tests .\scripts .\main.py
   .\.venv\Scripts\python.exe -m pytest -q
   .\.venv\Scripts\python.exe main.py
   ```
5. Bump `APP_VERSION` in `src/rbx_manager/app/version.py` and publish a hot-patch (or rebuild the `.exe` if dependencies changed).

### Saved Data Safety
- Old profiles whose `task` / `active_task` points to the removed `<id>` automatically fall back to `DEFAULT_FEATURE_ID` with a warning log.
- Unknown keys under `features.<id>` in `data/profiles/*.json` and `data/farm_stats.json` are ignored without crashing and preserved rather than wiped.

## Removing a Seasonal Theme (e.g. `christmas`)

1. Delete the seasonal theme folder: `src/rbx_manager/ui/themes/seasonal/<id>/`
2. Remove its import and entry in `src/rbx_manager/ui/themes/registry.py`
3. Delete its tests: `tests/features/<id>_theme/`
4. Verify with `pytest -q` and launch the app.

### Saved Data Safety
- Users whose saved `skin` references the removed theme automatically fall back to **Dark** mode on startup.
- Unknown top-level theme options in `accounts.json` are stored in `Storage.theme_options` without error.

## Removing an Event Landmark Pack (e.g. `xmas_event`)

If an in-game map/event ends:
1. Delete `src/rbx_manager/vision/landmarks/<event>.py`
2. Remove its registration line from `src/rbx_manager/vision/landmarks/__init__.py`
3. Remove or update any event-specific landmark fixtures/tests in `tests/unit/test_nogo_landmarks.py`
4. Run `pytest -q`.
