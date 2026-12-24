# Adding a Feature

Each game automation feature in Roblox Multi-Account Manager is an isolated plugin under `src/rbx_manager/features/<id>/`. Shared code (`platform/`, `vision/`, `farm/`, `ui/`, `storage/`) never imports concrete features directly — only `src/rbx_manager/features/registry.py` wires them together.

## 1. Create the Feature Folder

Create `src/rbx_manager/features/<id>/` with these files:

| File | Purpose |
|---|---|
| `config.py` | Feature config dataclass with `to_dict()` and `from_dict(data)` (ignore unknown keys safely). |
| `task.py` | Background worker implementing `FarmTask` from `rbx_manager.farm.base`. |
| `panel.py` | CustomTkinter UI implementing `FeaturePanel` from `rbx_manager.farm.base`. |
| `__init__.py` | Exports `FEATURE` implementing `FarmFeature` from `rbx_manager.farm.base`. |
| `detector.py` / `stats.py` *(optional)* | Pure detection logic and per-feature stats helpers (keep detectors free of `mss`/`win32gui`/`pynput`). |

## 2. Implement the Contract (`src/rbx_manager/farm/base.py`)

- **`FarmFeature`**:
  - `id: str` — unique, stable JSON key (e.g. `"my_event"`).
  - `label: str` — display label in the Farm task picker (e.g. `"My Event"`).
  - `config_cls: type` — config class exposing `to_dict()` / `from_dict()`.
  - `stats_keys: tuple[str, ...]` — keys owned in the feature's `farm_stats.json` section.
  - `create_task(ctx: TaskContext) -> FarmTask`
  - `build_panel(parent, ctx: PanelContext) -> FeaturePanel`
  - Optional: `build_status_group(parent, ctx)` returning a `FeatureStatusGroup` for the Live Status panel.
- **`FarmTask`**:
  - `run(stop_event: threading.Event) -> None` — runs on a worker thread; respect `stop_event` and `ctx.input_paused`, emit progress via `ctx.emit_status(...)`, log via `ctx.log(...)`, and read settings via `ctx.get_settings()` (never call Tkinter widgets from a worker thread).
  - `on_config_changed(cfg: Any) -> None` — update runtime config safely (avoid re-entrant lock deadlocks with `ctx.lock`).
- **`FeaturePanel`**:
  - Exposes `.frame` and `sync_from_config() -> None`. Use `ctx.post_event(...)` and `ctx.on_config_changed()` instead of modifying `App` internals.

## 3. Register the Feature

Add two lines in `src/rbx_manager/features/registry.py`:

```python
from .my_event import FEATURE as MY_EVENT

FEATURES = [SWITCH_HIT, FISHING, AUTO_MINE, MY_EVENT]
```

This is the **only** file outside your feature folder that needs editing.

- Profiles automatically store config under `features.<id>`.
- Stats automatically store counters under `features.<id>`.
- The Farm task picker and `FarmEngine` dispatch pick it up automatically.

## 4. Add Tests

Create `tests/features/<id>/` with unit tests (and any image/video fixtures in `tests/features/<id>/fixtures/`).

## 5. Verify

```powershell
.\.venv\Scripts\python.exe -m compileall -q .\src .\tests .\scripts .\main.py
.\.venv\Scripts\python.exe -m pytest -q
```

Key guardrails checked automatically:
- `tests/unit/test_architecture.py` ensures no cross-feature imports (`features/<a>` → `features/<b>`), no forbidden imports of concrete features from shared packages, and no legacy `core.*` imports.
- `tests/unit/test_registry.py` verifies all registered feature IDs are unique and unknown IDs fall back safely.
