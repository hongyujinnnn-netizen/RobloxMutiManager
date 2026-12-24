# Refactor: Project Restructure (Feature-Based, Easy Removal)

> Status: **Completed (Phases 0–9)**
> Created: 2026-12-24  ·  Previous feature (Christmas UI Theme) archived in [`tasks_done_xmas_theme.md`](tasks_done_xmas_theme.md)

---

## 1. Goal

Every game feature (Auto Mine, Fishing, Switch-Hit/Hunt, Christmas theme) lives in **its own folder** and can be removed by **deleting that folder plus one line in a registry**. Event features (e.g. Auto Mine, whose game event has ended) must be removable without touching the engine, Farm view, models, or storage.

| Requirement | Approach |
|---|---|
| Professional, clear layout | `src/rbx_manager/` package split into `app/`, `roblox/`, `platform/`, `vision/`, `farm/`, `features/`, `storage/`, `updater/`, `ui/` |
| Easy feature removal | One folder per feature + `features/registry.py` as the only on/off switch |
| Seasonal/event code isolated | Xmas theme → `ui/themes/seasonal/xmas/`; event landmarks → `vision/landmarks/xmas_event.py` |
| Old saved data keeps working | Unknown task IDs fall back to default; unknown config/stats keys are ignored |
| No big-bang rewrite | 9 incremental phases, app runs and tests pass after each |

---

## 2. Current Problems

| File | Lines | Problem |
|---|---|---|
| `ui.py` | 7,007 | App shell, dialogs, all views, and Xmas theme hooks (209 refs) in one file |
| `farm_view.py` | 4,328 | Switch-Hit, Fishing, Auto Mine panels + status panel in one class (`_sh_*`, `_fi_*`, `_am_*`) |
| `core/engine.py` | 2,645 | One `FarmEngine` contains every task loop (`_run_loop`, `_run_fishing_loop`, `_run_mine_loop`, `_run_movement_loop`) |
| `core/navigation.py` | 3,390 | Shared vision + monster detection + **event-specific** landmarks (brazier, snowflake exchange, portal) mixed |
| `core/models.py` | 620 | Configs for every feature (`AutoMineConfig`, `FishingConfig`, `TaskMode.AUTO_MINE`…) in one file |
| `theme_xmas.py` | 2,789 | Seasonal theme imported directly by `ui.py`, `theme.py`, `storage.py`, `main.py` |
| root | — | 13 loose `.py` files, 82 MB `RobloxMultiManager.exe`, `.pytest_cache` |

**Auto Mine currently touches 11+ files:** `core/mining.py`, `core/engine.py` (91 refs), `core/models.py`, `core/farm_stats.py`, `core/storage.py`, `core/capture.py`, `farm_controller.py`, `farm_view.py`, `ui.py`, `tests/test_mine.py`, `tests/fixtures/ore/`.

---

## 3. Target Architecture

```mermaid
flowchart TD
    main["app/main.py"] --> shell["ui/app_shell.py"]
    shell --> views["ui/views/*"]
    shell --> farmview["ui/views/farm/farm_view.py (generic)"]
    farmview --> registry["features/registry.py"]
    engine["farm/engine.py (generic runner)"] --> registry
    registry --> sh["features/switch_hit/"]
    registry --> fi["features/fishing/"]
    registry --> am["features/auto_mine/  ← delete to remove"]
    sh --> shared["shared: vision/, platform/, farm/base.py"]
    fi --> shared
    am --> shared
    shell --> themes["ui/themes/registry.py"]
    themes --> xmas["ui/themes/seasonal/xmas/  ← delete to remove"]
```

**Rule:** shared code (`platform/`, `vision/`, `farm/`, `ui/`) **never imports a feature**. Only `features/registry.py` and `ui/themes/registry.py` know which features exist.

### 3.1 Target Folder Layout

```text
Muti_Roblox/
├─ src/rbx_manager/
│  ├─ app/
│  │  ├─ main.py               # entry point (from main.py)
│  │  ├─ bootstrap.py
│  │  ├─ single_instance.py    # from mutex.py
│  │  └─ version.py
│  ├─ roblox/
│  │  ├─ api.py                # from roblox_api.py
│  │  └─ launcher.py
│  ├─ platform/                # Windows/OS layer, no game knowledge
│  │  ├─ window_manager.py
│  │  ├─ capture.py
│  │  ├─ input_controller.py
│  │  ├─ hotkeys.py
│  │  ├─ keybinds.py
│  │  └─ hotkey_registry.py
│  ├─ vision/                  # reusable detection (split navigation.py)
│  │  ├─ matcher.py
│  │  ├─ hotbar.py
│  │  ├─ obstacles.py          # ObstacleMap, choose_safe_direction, WallStuckHelper
│  │  ├─ monsters.py           # MonsterDetector, MonsterAppearanceDetector, TargetTracker, KillConfirmer
│  │  ├─ movement.py           # vector_to_wasd, pick_patrol_step
│  │  └─ landmarks/
│  │     ├─ base.py            # Landmark, LandmarkDetector, NoGoMemory (generic)
│  │     └─ xmas_event.py      # brazier / snowflake exchange / portal  ← event pack
│  ├─ farm/                    # generic automation framework
│  │  ├─ base.py               # FarmFeature / FarmTask contract + TaskContext
│  │  ├─ engine.py             # thread lifecycle, start/stop, pause, status emit ONLY
│  │  ├─ controller.py         # from farm_controller.py (generic parts)
│  │  ├─ stats.py              # generic stats store, per-feature sections
│  │  └─ respawn.py
│  ├─ features/                # ONE FOLDER PER GAME FEATURE
│  │  ├─ registry.py           # the only on/off switch
│  │  ├─ switch_hit/  (__init__, config, task, hunt, panel)
│  │  ├─ fishing/     (__init__, config, detector, task, panel)
│  │  └─ auto_mine/   (__init__, config, detector, state_machine, task, panel)  ← event feature
│  ├─ storage/
│  │  ├─ app_storage.py        # from storage.py
│  │  ├─ profiles.py           # from core/storage.py
│  │  └─ paths.py
│  ├─ updater/updater.py
│  └─ ui/
│     ├─ app_shell.py          # window, sidebar, view routing (rest of ui.py)
│     ├─ widgets/              # Tooltip, FloatingMenu, shared cards
│     ├─ dialogs/              # AccountDialog, SaveServerDialog, GameDialog
│     ├─ views/
│     │  ├─ accounts.py, friends.py, saved_servers.py, activity.py, settings.py
│     │  └─ farm/ (farm_view.py generic, target_card.py, status_panel.py)
│     └─ themes/
│        ├─ registry.py
│        ├─ base.py            # from theme.py
│        └─ seasonal/xmas/     # from theme_xmas.py  ← delete to remove
├─ tests/
│  ├─ unit/
│  └─ features/<feature_id>/   # tests + fixtures per feature
├─ assets/  data/  scripts/  docs/
├─ packaging/RobloxMultiManager.spec
├─ pyproject.toml
└─ .gitignore                  # add: *.exe, .pytest_cache/, dist/, build/
```

### 3.2 Feature Contract

```python
# farm/base.py
class FarmFeature(Protocol):
    id: str                      # "auto_mine"
    label: str                   # "Auto Mine"
    config_cls: type             # has to_dict / from_dict
    stats_keys: tuple[str, ...]

    def create_task(self, ctx: TaskContext) -> "FarmTask": ...
    def build_panel(self, parent, ctx: PanelContext) -> "FeaturePanel": ...

class FarmTask(Protocol):
    def run(self, stop_event: threading.Event) -> None: ...
    def on_config_changed(self, cfg) -> None: ...

# TaskContext: input controller, capture, emit_status, log, stats, settings
```

```python
# features/registry.py  ← the ONLY place to turn features on/off
from .switch_hit import FEATURE as SWITCH_HIT
from .fishing import FEATURE as FISHING
from .auto_mine import FEATURE as AUTO_MINE   # remove when event ends

FEATURES = [SWITCH_HIT, FISHING, AUTO_MINE]
FEATURES_BY_ID = {f.id: f for f in FEATURES}
DEFAULT_FEATURE_ID = SWITCH_HIT.id
```

Generic code uses the registry instead of `if task == TaskMode.AUTO_MINE`:

```python
# farm/engine.py
feature = FEATURES_BY_ID.get(task_id) or FEATURES_BY_ID[DEFAULT_FEATURE_ID]
self._task = feature.create_task(ctx)
self._task.run(self._stop_event)

# ui/views/farm/farm_view.py
task_picker.values = [f.label for f in FEATURES]
panel = feature.build_panel(panel_host, ctx)
```

**Saved data compatibility:**
- Profile `task: "auto_mine"` not registered → fall back to `DEFAULT_FEATURE_ID`
- Config & stats stored per feature: `{"features": {"auto_mine": {...}}}`; unknown keys ignored (no crash, not overwritten)

### 3.3 Runtime Flow

```mermaid
sequenceDiagram
    participant U as User
    participant FV as FarmView
    participant R as features.registry
    participant C as FarmController
    participant E as FarmEngine
    participant T as Feature Task
    U->>FV: pick "Fishing" + Start
    FV->>R: FEATURES_BY_ID["fishing"]
    FV->>C: start(feature_id, config)
    C->>E: start(feature, ctx)
    E->>T: feature.create_task(ctx).run(stop_event)
    T-->>E: ctx.emit_status / ctx.stats.add(...)
    E-->>FV: status callback (generic)
    U->>FV: Stop / hotkey
    FV->>C: stop()
    C->>E: stop_event.set()
```

### 3.4 Removing a Feature (after restructure)

```mermaid
flowchart LR
    A["Event ended"] --> B["Delete features/auto_mine/"]
    B --> C["Delete 1 line in features/registry.py"]
    C --> D["Delete tests/features/auto_mine/"]
    D --> E["Run pytest + launch app"]
    E --> F["Bump version, build patch"]
```

Same for Christmas: delete `ui/themes/seasonal/xmas/` + its registry line (and `vision/landmarks/xmas_event.py` if the map is gone).

---

## 4. Tasks

> One phase = one commit/PR. After each phase: `pytest` passes and the app launches.

### Phase 0: Clean Up
- [x] Add `*.exe`, `.pytest_cache/`, `dist/`, `build/` to `.gitignore`; untrack `RobloxMultiManager.exe`
- [x] Move `agent/` notes and design refs → `docs/`
- [x] Move `RobloxMultiManager.spec` → `packaging/`
- [x] Add `pyproject.toml` (pytest config, `src` layout)

### Phase 1: Package Skeleton (move files unchanged)
- [x] Create `src/rbx_manager/` with `app/`, `roblox/`, `platform/`, `storage/`, `updater/`
- [x] Move `main.py`, `bootstrap.py`, `mutex.py`, `version.py` → `app/`
- [x] Move `roblox_api.py`, `launcher.py` → `roblox/`
- [x] Move `window_manager`, `capture`, `input_controller`, `hotkeys`, `keybinds`, `hotkey_registry` → `platform/`
- [x] Move `storage.py`, `core/storage.py`, `core/paths.py` → `storage/`
- [x] Move `core/updater.py` → `updater/`
- [x] Fix all imports; update `.spec`, `build-exe.yml`, `publish-patch.yml`, `scripts/build_patch.py`
- [x] Verify hot-patch updater still finds files in the new layout

### Phase 2: Feature Contract & Registry
- [x] Add `farm/base.py` (`FarmFeature`, `FarmTask`, `TaskContext`, `PanelContext`)
- [x] Add `features/registry.py`
- [x] Engine dispatches via registry (old loops wrapped as tasks, still inside engine for now)
- [x] Farm view task picker built from `FEATURES`
- [x] Profile/config loading falls back to default for unknown task IDs; ignores unknown keys
- [x] Stats stored per feature section; old flat keys migrated on load

### Phase 3: Extract Auto Mine (pilot)
- [x] `features/auto_mine/config.py` ← `AutoMineConfig`, `AUTO_MINE_WAIT_PRESETS` from `core/models.py`
- [x] `features/auto_mine/detector.py` + `state_machine.py` ← `core/mining.py`
- [x] `features/auto_mine/task.py` ← `engine._run_mine_loop`, `_execute_mine_wall_escape`, `_maybe_save_mine_debug`
- [x] `features/auto_mine/panel.py` ← `farm_view._build_auto_mine_panel` + `_am_*`, `on_mine_test_result`
- [x] Move mine test hook out of `farm_controller.py` and the `"farm_mine_test"` branch out of `ui.py`
- [x] Move `tests/test_mine.py`, `tests/fixtures/ore/` → `tests/features/auto_mine/`
- [x] **Verify removal:** comment out the registry line → app runs, no Auto Mine anywhere, old profile loads

### Phase 4: Extract Fishing
- [x] `config.py` ← `FishingConfig`, `FISHING_PRESETS`
- [x] `detector.py` ← `core/fishing.py`
- [x] `task.py` ← `engine._run_fishing_loop`, `resolve_fishing_point`, `_wait_for_error_banner_clear`
- [x] `panel.py` ← `farm_view._fi_*`; fishing history rendering from status panel
- [x] Move `tests/test_fishing.py`

### Phase 5: Extract Switch-Hit / Hunt
- [x] `config.py` ← `SwitchHitConfig`, `MoveMode`, `HitMode`, `SwitchMethod`
- [x] `hunt.py` ← `core/hunt.py`
- [x] `task.py` ← `engine._run_loop`, `_run_movement_loop`, `_execute_wall_escape`, `_safe_move`, switch/rule actions
- [x] `panel.py` ← `farm_view._sh_*`
- [x] Move `tests/test_hunt.py`, `tests/fixtures/monster/`
- [x] `farm/engine.py` now only has lifecycle (start/stop/pause/status) — target < 400 lines

### Phase 6: Split `navigation.py`
- [x] `vision/obstacles.py` ← `ObstacleMap`, `choose_safe_direction`, `WallStuckHelper`, `PortalInfo`
- [x] `vision/monsters.py` ← `MonsterDetector`, `MonsterAppearanceDetector`, `TargetTracker`, `KillConfirmer`, snowflake/particle filters
- [x] `vision/movement.py` ← `vector_to_wasd`, `pick_patrol_step`
- [x] `vision/landmarks/base.py` ← `Landmark`, `LandmarkDetector`, `NoGoMemory`
- [x] `vision/landmarks/xmas_event.py` ← brazier / snowflake exchange / portal profiles
- [x] Move `tests/test_nogo_landmarks.py`, `tests/fixtures/nogo/`

### Phase 7: Split `ui.py`
- [x] `ui/widgets/` ← `_Tooltip`, `FloatingMenu`, shared card helpers
- [x] `ui/dialogs/` ← `AccountDialog`, `SaveServerDialog`, `GameDialog`
- [x] `ui/views/` ← accounts, friends, saved servers, activity, settings
- [x] `ui/views/farm/` ← generic `farm_view.py`, `target_card.py`, `status_panel.py`
- [x] `ui/app_shell.py` keeps window, sidebar, routing only

### Phase 8: Theme Registry
- [x] `theme.py` → `ui/themes/base.py`
- [x] `theme_xmas.py` → `ui/themes/seasonal/xmas/`
- [x] Add `ui/themes/registry.py`; remove every direct `import theme_xmas`
- [x] Saved theme `"christmas"` not registered → fall back to Dark
- [x] Move `tests/test_theme_xmas.py`

### Phase 9: Tests & Docs
- [x] Final test layout: `tests/unit/`, `tests/features/<id>/`
- [x] Update README "Project Structure" + "Architecture Overview"
- [x] Add `docs/adding_a_feature.md` and `docs/removing_a_feature.md`

---

## 5. Quick Path: Remove Auto Mine Now (without restructure)

Use this only if Auto Mine must go before Phase 3. Order keeps the app runnable at every step.

1. [ ] **Data safety:** `core/models.py` / `core/storage.py` fall back to default task when `task == "auto_mine"`; ignore unknown config keys
2. [ ] **`farm_view.py`:** remove "Auto Mine" from task selector (`_task_label`, `_task_mode_from_label`, `_sync_task_panel`); delete `_build_auto_mine_panel` + all `_am_*` (~L2481–2924); delete `on_mine_test_result`; remove `AUTO_MINE_WAIT_PRESETS` import
3. [ ] **`ui.py`:** delete `"farm_mine_test"` branch (~L6103)
4. [ ] **`farm_controller.py`:** remove `OreDetector` import, mine test method, auto-mine config save/load (16 refs)
5. [ ] **`core/engine.py`:** delete `_maybe_save_mine_debug`, `_execute_mine_wall_escape`, `_run_mine_loop` (~L2056–2454); remove `AUTO_MINE` dispatch and `from core.mining import ...`
6. [ ] **`core/farm_stats.py`:** remove mine counters (25 refs); loader tolerant of old keys
7. [ ] **`core/models.py`:** remove `TaskMode.AUTO_MINE`, its label, `AUTO_MINE_WAIT_PRESETS`, `AutoMineConfig`
8. [ ] **Delete `core/mining.py`** — first check nothing in `core/navigation.py` becomes dead code that Hunt still needs
9. [ ] **Misc:** `core/capture.py` (1 ref), `data/profiles/farm_default.json`, README Auto Mine section
10. [ ] **Tests:** delete `tests/test_mine.py`, `tests/fixtures/ore/`
11. [ ] **Verify:** search `mine|ore_` in `*.py` → nothing relevant; `pytest`; launch app and load an old profile that had Auto Mine selected

---

## 6. Acceptance Criteria

- [x] Removing a feature = delete its folder + 1 registry line + its tests; no other file edits
- [x] `platform/`, `vision/`, `farm/`, `ui/` contain zero imports of `features.*`
- [x] Features don't import each other
- [x] Old `data/` profiles and stats from previous versions load without errors
- [x] All existing tests pass; `.exe` build and hot-patch publish workflows succeed
- [ ] No source file > ~800 lines (except generated/asset-like code) — tracked as warnings by `tests/unit/test_architecture.py::test_file_size_warning_report` (13 legacy files moved verbatim remain > 800 lines)

---

## 7. Risks & Notes

- **Hot-patch updater:** file paths change in Phase 1 → old clients must receive a full `.exe` update (bump `RUNTIME_VERSION`), not a patch.
- **PyInstaller hidden imports:** registry-based imports are static, so PyInstaller still sees them; re-check `.spec` after each phase.
- **Shared vision code:** Auto Mine reuses `navigation.py` helpers (wall escape, obstacle map). Move shared helpers to `vision/` *before* deleting a feature.
- **Engine thread safety:** keep the existing `_lock` / `_stop_event` / `_input_paused` semantics inside `TaskContext`; don't change behavior while moving code.
- **Do Phase 3 first among features:** Auto Mine is the pilot; once extracted, removing it is trivial.

---

## 8. AI Subagent Prompts

> How to use: give a subagent **8.1 Base Rules** + **exactly one** phase prompt from 8.2. Run one phase at a time. After every phase, run the **8.3 Verifier** prompt with a *different* subagent before starting the next phase. Never run two phases in parallel; they edit the same files.

### 8.1 Base Rules (paste at the top of every prompt)

```text
You are refactoring the Python desktop app in d:\App-EXE\Muti_Roblox (Windows, PowerShell 5.1,
CustomTkinter UI, PyInstaller build). The full plan is in agent/tasks.md — read sections 1–4 and 7
before doing anything.

HARD RULES
1. Scope: do ONLY the phase you are given. Do not start other phases, do not "improve" unrelated code.
2. Behavior must not change. This is a MOVE/REWIRE refactor: copy code verbatim, then fix imports.
   No renaming of public functions/fields, no logic changes, no reformatting of moved code.
   Exception: only the changes the phase explicitly lists.
3. Before moving any symbol, find ALL its usages:
     Select-String -Path *.py,core\*.py,src\**\*.py,tests\*.py,scripts\*.py -Pattern '<Symbol>'
   Update every usage. Also check string references (getattr, "kind" strings, JSON keys, .spec hiddenimports).
4. Work in small steps. After EACH file move: run the import check and tests (see VERIFY). If anything
   fails, fix it before continuing. Never leave the repo broken between steps.
5. Do not delete any file until its contents exist in the new location AND tests pass.
6. Do not touch: RobloxMultiManager.exe, .venv/, data/farm_stats.json (user data), tests/fixtures/ contents
   (move allowed, edit not allowed).
7. Use `git mv` for moves so history is preserved. Commit nothing; the user reviews and commits.
8. If something is ambiguous or a step would require a behavior change, STOP and report the question
   instead of guessing.
9. Saved user data (profiles, settings, stats JSON) must still load. Never change a JSON key name
   without a backward-compatible loader.

VERIFY (run all, every step; must be green)
  .\.venv\Scripts\python.exe -m compileall -q .\src . 2>&1 | Select-String -NotMatch '\.venv'
  .\.venv\Scripts\python.exe -m pytest -q
  .\.venv\Scripts\python.exe -c "import importlib,sys; sys.path.insert(0,'src'); [importlib.import_module(m) for m in sys.argv[1:]]" <every module you touched>

FINAL REPORT (required format)
  - Phase: <n>  Status: DONE | BLOCKED
  - Files moved (old -> new)
  - Files edited (one line each: what changed)
  - Symbols moved (symbol: old -> new)
  - Verify output: pytest summary line + import check result
  - Checklist: copy the phase checkboxes from agent/tasks.md section 4, ticked [x] only if verified
  - Open questions / risks
Then tick the completed checkboxes in agent/tasks.md section 4.
```

### 8.2 Phase Prompts

#### Phase 0: Clean Up
```text
Do Phase 0 of agent/tasks.md.
- Append to .gitignore (if missing): *.exe, .pytest_cache/, dist/, build/, __pycache__/
- `git rm --cached RobloxMultiManager.exe` (keep the file on disk).
- git mv agent/ -> docs/agent/ (keep all files). git mv RobloxMultiManager.spec -> packaging/.
- Update every path that referenced the .spec or agent/ (search .github/workflows/*.yml, scripts/*.py,
  README.md, the .spec itself — note .spec paths are relative to the spec file location: fix `pathex`,
  `datas`, icon paths).
- Add pyproject.toml with [tool.pytest.ini_options] testpaths=["tests"], pythonpath=[".","src"].
- Do NOT move any .py source yet.
Done when: pytest green, `pyinstaller packaging/RobloxMultiManager.spec --noconfirm` builds (or, if
PyInstaller is too slow, `--log-level WARN` run starts analysis without missing-file errors).
```

#### Phase 1: Package Skeleton
```text
Do Phase 1 of agent/tasks.md. Move files UNCHANGED into src/rbx_manager/ per section 3.1.
Order (one group at a time, VERIFY after each group):
  1. platform/: core/window_manager.py, capture.py, input_controller.py, hotkeys.py, keybinds.py, hotkey_registry.py
  2. storage/: core/paths.py -> paths.py, core/storage.py -> profiles.py, storage.py -> app_storage.py
  3. roblox/: roblox_api.py -> api.py, launcher.py
  4. updater/: core/updater.py -> updater.py
  5. app/: version.py, mutex.py -> single_instance.py, bootstrap.py, main.py
- Create __init__.py in every new package (empty).
- Use absolute imports: `from rbx_manager.platform.capture import ...`.
- Leave a thin root `main.py` shim that runs `rbx_manager.app.main` so double-click/run-from-source still works.
- Files not listed (engine, farm_view, ui, theme, navigation, mining, fishing, hunt, models, matcher, hotbar,
  farm_stats, respawn, farm_controller) stay where they are this phase; only fix their imports.
- core/paths.py computes paths relative to __file__ / sys._MEIPASS: after moving, re-check every path it
  returns (assets/, data/, profiles) still points to the SAME directory as before. Print them before/after
  and compare.
- Update packaging/RobloxMultiManager.spec (pathex add 'src', entry script, hiddenimports),
  .github/workflows/*.yml, scripts/build_patch.py (it imports version).
- Updater: check core/updater.py patch file lists / paths; list in the report every path that changed so
  RUNTIME_VERSION can be bumped by the user.
Done when: VERIFY green, `python main.py` starts the window (launch, wait 5s, close; report any traceback).
```

#### Phase 2: Feature Contract & Registry
```text
Do Phase 2 of agent/tasks.md.
- Create src/rbx_manager/farm/base.py with FarmFeature, FarmTask (typing.Protocol), TaskContext and
  PanelContext (dataclasses) exactly as in section 3.2. TaskContext must expose what the current loops use
  from FarmEngine: controller (RobloxInputController), stop_event, input_paused, lock, emit_status, log,
  stats, get_settings(). Read core/engine.py fully to list these; do not invent extras.
- Create src/rbx_manager/features/registry.py and one folder per feature (switch_hit, fishing, auto_mine)
  whose __init__.py exports FEATURE. For now each FEATURE.create_task() returns an adapter that calls the
  EXISTING engine method (_run_loop / _run_fishing_loop / _run_mine_loop). No loop code moves yet.
- FarmEngine.start(): replace the TaskMode if/elif dispatch with registry lookup + fallback to
  DEFAULT_FEATURE_ID. Keep TaskMode enum values as feature ids ("switch_hit"? check actual values in
  core/models.py TaskMode and use them verbatim as FEATURE.id so saved profiles keep matching).
- farm_view.py task picker: build values from FEATURES labels; map label->id via registry.
- Loading: unknown task id -> DEFAULT_FEATURE_ID (log a warning, don't crash). Unknown config keys ignored.
- Add tests/unit/test_registry.py: (a) all ids unique, (b) unknown id falls back, (c) a profile JSON with
  task "auto_mine" loads when AUTO_MINE is removed from FEATURES (monkeypatch the list).
Done when: VERIFY green, app starts, each task can be selected and started/stopped in the UI (manual check
listed in report as "needs user confirmation" if you cannot run Roblox).
```

#### Phase 3: Extract Auto Mine (pilot)
```text
Do Phase 3 of agent/tasks.md. Move everything Auto Mine into src/rbx_manager/features/auto_mine/.
1. Inventory first: run
     Select-String -Path *.py,core\*.py,src\**\*.py -Pattern 'mine|Mine|MINE|ore_|Ore|OreDetector'
   and paste the list in your report grouped by file. Every hit must end up either moved, deleted
   (dispatch branch now handled by registry), or explained as a false positive.
2. Moves:
   - config.py  <- AutoMineConfig, AUTO_MINE_WAIT_PRESETS (core/models.py)
   - detector.py, state_machine.py <- core/mining.py (OreDetector / MineStateMachine; split by class)
   - task.py    <- FarmEngine._run_mine_loop, _execute_mine_wall_escape, _maybe_save_mine_debug, turned
                   into class AutoMineTask(FarmTask). Replace `self.<engine attr>` with `ctx.<attr>`;
                   change NOTHING else in the logic.
   - panel.py   <- FarmView._build_auto_mine_panel, all _am_* methods, on_mine_test_result as class
                   AutoMinePanel. Replace `self.<view attr>` with panel ctx; keep widget layout identical.
   - mine test: move farm_controller mine-test method into the feature; replace ui.py "farm_mine_test"
     branch with a generic "feature_event" dispatch that forwards to the active panel.
   - stats: mine counters live in the feature's stats section; old flat keys migrated on load.
3. Helpers from core/navigation.py used by mining: do NOT copy them; import them (they become vision/
   in Phase 6).
4. git mv tests/test_mine.py and tests/fixtures/ore/ -> tests/features/auto_mine/ (fix fixture paths).
5. Removal drill (mandatory): temporarily remove AUTO_MINE from FEATURES, run VERIFY + start the app,
   confirm no Auto Mine UI and no import errors, then restore it. Report the result.
6. After the move, the inventory search in step 1 must return hits ONLY inside features/auto_mine/,
   tests/features/auto_mine/, registry.py, and compatibility loaders. Paste the final search output.
```

#### Phase 4: Extract Fishing
```text
Do Phase 4 of agent/tasks.md, following EXACTLY the same procedure as Phase 3 (inventory -> move ->
ctx rewrite -> tests move -> removal drill -> final inventory), for Fishing:
  config.py <- FishingConfig, FISHING_PRESETS; detector.py <- core/fishing.py (ClickFastDetector etc.);
  task.py <- _run_fishing_loop, resolve_fishing_point, _wait_for_error_banner_clear;
  panel.py <- _build_fishing_panel (find exact name) + all _fi_* + fishing history render
  (_st_update_fishing_history, _st_render_fishing_items, _st_on_fi_view_changed).
Inventory pattern: 'fish|Fish|FISH|ClickFast|_fi_'. Fishing history in farm_stats (MAX_FISHING_HISTORY)
moves to the feature stats section with a backward-compatible loader.
```

#### Phase 5: Extract Switch-Hit / Hunt
```text
Do Phase 5 of agent/tasks.md, same procedure as Phase 3, for Switch-Hit/Hunt. This is the largest and
riskiest phase: work in 3 sub-steps with VERIFY after each:
  5a. config.py (SwitchHitConfig, MoveMode, HitMode, SwitchMethod) + hunt.py (core/hunt.py)
  5b. task.py: _run_loop, _run_movement_loop, _execute_wall_escape, _safe_move, _rotate_cam,
      execute_switch_step, execute_rule_action, test_single_rule, _maybe_run_screen_match,
      _maybe_save_hunt_debug, _maybe_save_nogo_debug. The movement thread must still be started/stopped
      exactly as before (same thread name "AutoMoveWorker", same daemon flag, same join on stop).
  5c. panel.py: _build_switch_hit_panel + all _sh_*.
Afterwards core/engine.py (or farm/engine.py) must contain only lifecycle: __init__, is_running,
pause_input, resume_input, update_config, load_stats, reset_stats, _log, _emit_status, start, stop.
Move it to src/rbx_manager/farm/engine.py; farm_controller.py -> farm/controller.py; core/farm_stats.py
-> farm/stats.py; core/respawn.py -> farm/respawn.py. Report final line count of engine.py (target < 400).
tests/test_hunt.py, test_fast_hop.py?, fixtures/monster -> check which feature each test covers before moving.
```

#### Phase 6: Split navigation.py
```text
Do Phase 6 of agent/tasks.md. Split core/navigation.py into src/rbx_manager/vision/ per section 4 Phase 6.
- First produce a table: every top-level class/function/constant in navigation.py -> target module, and
  which other modules use it. Private helpers (_name) go with their only caller; if shared, put in
  vision/_common.py.
- Watch module-level caches/LUTs (_build_sector_lut, _build_hunt_masks): they must be built once, in the
  module that owns them; no circular imports (vision modules may import _common and each other only
  downward: _common <- movement <- obstacles <- landmarks <- monsters; verify no cycles).
- Xmas-event specifics (brazier, snowflake exchange station, portal arch, christmas color thresholds)
  -> vision/landmarks/xmas_event.py, registered into LandmarkDetector, not hard-coded in base.py.
- Update imports in features/*, tests, matcher/hotbar (move matcher.py, hotbar.py to vision/ too).
- Keep core/navigation.py as a temporary re-export shim ONLY if needed to keep tests green; list it in
  the report so it can be deleted in Phase 9.
- Run tests/test_nogo_landmarks.py and tests/test_hunt.py and report their counts before vs after (must match).
```

#### Phase 7: Split ui.py
```text
Do Phase 7 of agent/tasks.md. Split ui.py (~7,000 lines) into src/rbx_manager/ui/ per section 3.1.
- First list every class and every App method with line ranges, and assign each to a target file:
  widgets/, dialogs/, views/<name>.py, views/farm/, app_shell.py. Put the table in the report.
- Views become classes that receive `app` (the App instance) in __init__; inside moved methods replace
  `self.` with `self.app.` ONLY for attributes that belong to App. Grep each attribute to decide.
- Keep App public method names unchanged (other modules and callbacks use them).
- farm_view.py -> ui/views/farm/farm_view.py; split out target_card.py (build_target_card, refresh_targets,
  _update_window_info, _on_target_changed, _on_detect_window, _on_focus_window) and status_panel.py
  (_build_status_panel, _st_*). Farm view must not import any feature module directly — only registry.
- Tkinter `after()` callbacks and bound events: make sure every `after_cancel` / `unbind` still refers to
  the same object after the move.
Done when: VERIFY green, app launches, every sidebar view opens without traceback (click through all,
report each).
```

#### Phase 8: Theme Registry
```text
Do Phase 8 of agent/tasks.md.
- theme.py -> ui/themes/base.py; theme_xmas.py -> ui/themes/seasonal/xmas/ (split into tokens.py,
  decorations.py, apply.py if it helps; keep public function names).
- Create ui/themes/registry.py: THEMES = {"light":..., "dark":..., "christmas": XMAS}; get_theme(name)
  falls back to "dark" for unknown names.
- Replace EVERY `import theme_xmas` / `theme_xmas.` usage (ui, storage, main, bootstrap, build_patch)
  with registry calls or optional hooks (theme.decorate(widget, role) that is a no-op for themes without
  decorations). Afterward: `Select-String -Path src\**\*.py -Pattern 'xmas'` must only hit
  ui/themes/seasonal/xmas/, registry.py, and vision/landmarks/xmas_event.py.
- Removal drill: remove "christmas" from THEMES, set saved theme to "christmas", launch -> app opens in
  Dark without errors. Restore.
- Move tests/test_theme_xmas.py -> tests/features/xmas_theme/.
```

#### Phase 9: Tests & Docs
```text
Do Phase 9 of agent/tasks.md.
- Move remaining tests into tests/unit/ or tests/features/<id>/; delete temporary shims (core/navigation.py,
  root re-exports) and the empty core/ package; VERIFY.
- Write an import-rule test tests/unit/test_architecture.py that parses every .py under src/rbx_manager
  (ast) and fails if: platform/, vision/, farm/, ui/ import rbx_manager.features (except
  ui/views/farm/farm_view.py and farm/engine.py may import features.registry only); or any
  features/<a>/ imports features/<b>/.
- Add a size check test that lists .py files > 800 lines (warning only, not failing).
- Update README "Project Structure" and "Architecture Overview" to match the real tree
  (generate the tree, don't hand-write it). Write docs/adding_a_feature.md and docs/removing_a_feature.md
  using section 3.4 as the base.
- Tick section 6 Acceptance Criteria items that you verified, with evidence in the report.
```

#### Quick Path: Remove Auto Mine Now
```text
Do section 5 "Quick Path: Remove Auto Mine Now" of agent/tasks.md, steps 1→11 in order, on the CURRENT
layout (no restructure). Apply Base Rules, except that this task DOES change behavior (Auto Mine goes away).
- Before step 1, run the inventory search
    Select-String -Path *.py,core\*.py,tests\*.py -Pattern 'mine|Mine|MINE|ore_|Ore'
  and save it in the report. Line numbers in section 5 are approximate: locate by method name, not line.
- Step 8: before deleting core/mining.py, list each name it imports from core/navigation.py and confirm
  (by search) whether hunt.py/engine.py still use it. Do NOT delete anything from navigation.py.
- After step 11, the inventory search must return only false positives (e.g. "determine", "more");
  list each remaining hit with a reason.
- Write a test proving an old profile/settings JSON containing task "auto_mine" and an "auto_mine"
  config block loads and falls back to the default task.
```

### 8.3 Verifier Prompt (run after every phase, with a fresh subagent)

```text
You are a strict reviewer for a refactor in d:\App-EXE\Muti_Roblox. Read agent/tasks.md sections 3–4 and
8.1. Phase <N> was just completed (uncommitted changes). Do NOT edit code; only report.

Check:
1. `git status` and `git diff --stat`: every change is inside Phase <N> scope. Flag anything else.
2. Moved code is verbatim: for each moved function/class, compare old (git show HEAD:<old path>) vs new;
   report any logic difference other than self.->ctx./import changes.
3. No dangling references: search for every old module path / moved symbol name; nothing still imports
   the old location (except documented shims).
4. Run VERIFY from 8.1 and paste results. Also run `python main.py`, wait 5 s, close, report tracebacks.
5. Phase checkboxes in section 4 that are ticked are actually done; list any ticked-but-not-done.
6. Data compatibility: load data/profiles/farm_default.json and any JSON test fixtures through the app's
   loaders; report errors.
7. Architecture rules (section 6): no forbidden imports introduced.

Output: PASS or FAIL, then a numbered list of findings with file:line and a suggested fix for each.
```
