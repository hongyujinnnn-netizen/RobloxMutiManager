# Main Task: "Farm" sidebar page (Switch Hit + Fishing) powered by `./core`

> This file is the work plan for subagents. Each task says which files it owns, what to do,
> and how to check it is done. Do the tasks **in order of their dependencies** (see the graph).
> Do not change code that a task does not list as owned unless the task says so.

---

## 0. Context (read first: every subagent)

### 0.1 What already exists
| Area | File | Notes |
|---|---|---|
| App shell / sidebar | `ui.py` → `App._build()` (~L786–926) | Sidebar nav is made from `nav_items` + `_nav_icon_names` (~L819–863). Views are registered in `self._views[key]` and shown by `_switch_nav(key)` (~L1625). |
| View pattern | `ui.py` → `_build_activity_view` / `_build_settings_view` (~L1405–1623) | Header row (`row=0`, padx 20) + card/scroll (`row=1`). Cards: `fg_color=theme.CARD, border_color=theme.BORDER, border_width=1, corner_radius=12`. |
| Thread-safe UI messaging | `ui.py` → `post()`, `log()`, `_drain_queue()`, `_handle_msg()` (~L2961–3010) | Worker threads must **never** touch widgets. Use `self.post(kind, *args)` and handle the message in `_handle_msg`. |
| Toasts | `ui.py` → `show_toast(message, kind)` (~L1680) | kinds: `ok`, `err`, `warn`, `info`. |
| Icons | `theme.py` → `_render_vector_icon()` (~L280–455), `make_icon()` (~L458) | Nav icons are vector drawings: `nav_accounts`, `nav_friends`, ... |
| App close | `main.py` → `on_close()` (~L179) | Only releases the mutex now. |
| Farm engine | `core/engine.py` → `FarmEngine` | `start(switch_hit, screen_rule, settings, fishing, active_task)`, `stop(emergency)`, `update_config(...)`, `reset_stats()`, `is_running`. Callbacks `on_log(str)` and `on_status(EngineStatus)` are called **from worker threads**. |
| Models / presets | `core/models.py` | `TaskMode.SWITCH_HIT / FISHING`, `SwitchHitConfig`, `FishingConfig`, `AppSettings`, `FarmRule`, `HIT_MODE_LABELS`, `SWITCH_METHOD_LABELS`, `MOVE_MODE_LABELS`, `MOVE_MODE_DESCRIPTIONS`, `SPEED_PRESETS_MS`, `FISHING_PRESETS`, `HOTBAR_KEYS`. |
| Persistence | `core/storage.py` | `save_profile(name, switch_hit, screen_rule, settings, fishing, active_task)` / `load_profile(name)` → JSON in `data/profiles/` (`core/paths.py`). |
| Fishing detector | `core/fishing.py` → `ClickFastDetector.detect(img, annotate=False)` | Returns `(found, metrics, annotated_img)`. |
| Hotkeys | `core/hotkeys.py` → `GlobalHotkeyManager(on_toggle_start, on_quick_snip, on_emergency_stop)` | F6 start/stop, F7 snip, F8 emergency stop. Uses `pynput`. |
| Window lookup | `core/window_manager.py` → `find_roblox_window()` | Picks the **best scored** Roblox window (the focused one wins a tie). It has no way to pick one client by PID yet. |

### 0.2 Known gaps found in `./core` (must be handled)
1. **Missing dependencies**: `core` imports `mss`, `numpy`, `cv2` (opencv), `pynput`, but `requirements.txt` only lists `requests, pywin32, customtkinter, pillow`.
2. **`core` is not used anywhere yet**: nothing in `ui.py` / `main.py` imports it.
3. **Multi-client problem**: this app runs many Roblox clients. `find_roblox_window()` picks one by score. Input is sent with `SendInput`, which goes to the **foreground** window. So only **one client can be farmed at a time** (the focused one). The UI must say this clearly.
4. `core/window_manager.py` has `enable_dpi_awareness()` and `set_windows_app_id("EggFarmVision.App")`. **Do not call them**: `main.py` already sets DPI awareness.
5. `ui.py` is ~144 KB. Put the new page in a **new module** (`farm_view.py`), not inside `ui.py`.

### 0.3 Global rules for all subagents
- Python 3.13, CustomTkinter. Follow the style in `ui.py` (fonts `(self.font, size, "bold")`, theme tokens from `theme.py`, `corner_radius=8` for buttons, `12` for cards).
- Use only theme tokens (`theme.CARD`, `theme.CARD_2`, `theme.BORDER`, `theme.TEXT`, `theme.TEXT_DIM`, `theme.BLUE`, `theme.BLUE_HOVER`, `theme.GREEN`, `theme.RED`, `theme.RED_HOVER`, `theme.CHIP_RUN_BG/FG`, `theme.HOVER`, `theme.SIDE`). No hard-coded colors except `"#FFFFFF"` on filled buttons (same as the current code).
- The UI must work in **Light and Dark** theme.
- No widget access from worker threads. Use `app.post(...)`.
- Import `core.engine` **lazily** (inside a function/try). If the import fails (missing deps), the Farm page shows an error card instead of crashing the app.
- Do not rename or remove existing nav keys (`accounts`, `friends`, `saved`, `activity`, `settings`).

---

## 1. Dependency graph

```mermaid
flowchart TD
    T1["T1 Dependencies & packaging"] --> T3
    T2["T2 Sidebar entry + nav_farm icon"] --> T4
    T3["T3 FarmController (core adapter)"] --> T4
    T3b["T3b Target client by PID (window_manager)"] --> T3
    T4["T4 Farm page shell + layout"] --> T5
    T4 --> T6
    T4 --> T7
    T5["T5 Switch Hit panel"] --> T8
    T6["T6 Fishing panel"] --> T8
    T7["T7 Live status & stats panel"] --> T8
    T8["T8 Persistence (profile save/load)"] --> T9
    T9["T9 Hotkeys + app lifecycle"] --> T10
    T10["T10 QA / manual test pass"]
```

Can run in parallel: **T1, T2, T3b** (start together). Then **T3**. Then **T4**. Then **T5, T6, T7** in parallel (they own different files/sections). Then T8 → T9 → T10.

---

## 2. UI design: Farm page

### 2.1 Sidebar
New order (Farm goes right **under "Accounts"**):
```
[icon] Accounts        12
[icon] Farm             ●   <- small green dot when the engine is running, hidden when idle
[icon] Join friends     3
[icon] Saved servers    5
[icon] Activity
[icon] Settings
```
- key: `"farm"`, label: `"Farm"`, icon: `"nav_farm"` (new vector icon: a sprout/leaf, same stroke style as `nav_saved`).
- No number badge. Use a status dot label (`●`, `theme.GREEN`) placed like the badge (`relx=0.92, rely=0.5, anchor="e"`). It shows only while running.

### 2.2 Page wireframe (content area ~ 900×600 at min size 940×640)
```
┌──────────────────────────────────────────────────────────────────────────────┐
│ Farm                                              (● Idle)  [▶ Start  F6]    │  header row
│ Auto Switch Hit & Fishing for the focused Roblox client                      │
├──────────────────────────────────────────────────────────────────────────────┤
│ [  Switch Hit  |  Fishing  ]   (segmented button = active task)              │  task tabs
├──────────────────────────────────────────────────────────────────────────────┤
│ TARGET CARD                                                                  │
│ Target client: [ Focused Roblox window ▼ ]  Window: RobloxPlayerBeta 1280×720 │
│ [⟳ Detect]  [Focus window]   ☑ Only run when Roblox is focused               │
│ ⓘ Input goes to the focused window. Only one client can be farmed at a time. │
├───────────────────────────────────────────────┬──────────────────────────────┤
│ CONFIG (scrollable, weight 3)                 │ LIVE STATUS (fixed ~280px)   │
│  (content depends on the selected tab,        │  State:  HOLDING CAST (0.6s) │
│   see 2.3 / 2.4)                              │  Runtime: 00:12:41           │
│                                               │  ─────────────────────────── │
│                                               │  Switch Hit tab:             │
│                                               │   Active slot   [ 4 ]        │
│                                               │   Swings        1 284        │
│                                               │   Loops         142          │
│                                               │   Hits / sec    4.8          │
│                                               │   Move          Chasing (→)  │
│                                               │  Fishing tab:                │
│                                               │   Casts         37           │
│                                               │   Catches       29  (78%)    │
│                                               │  ─────────────────────────── │
│                                               │  [Reset stats]               │
│                                               │  Mini log (last 6 lines)     │
│                                               │  F6 Start/Stop · F8 E-Stop   │
└───────────────────────────────────────────────┴──────────────────────────────┘
```
- Header Start button: `theme.BLUE` "▶ Start" when idle; becomes `theme.RED` "■ Stop" when running.
- Status pill: Idle = `theme.CARD_2`/`TEXT_DIM`; Running = `theme.CHIP_RUN_BG`/`CHIP_RUN_FG`; Waiting for focus = warn style (amber, use existing warn token if there is one, else `TEXT_DIM`).
- While running: the task segmented button is **disabled** (cannot switch task mid-run). Config fields stay editable and are pushed live with `engine.update_config(...)` (the engine supports live updates).
- Below 1040 px width, the right panel may move under the config (optional; minimum is: no clipping at 940×640).

### 2.3 Switch Hit tab: config cards (top → bottom)
1. **Hotbar slots**: 10 toggle chips `1 2 3 4 5 6 7 8 9 0` (32×32, selected = `BLUE` fill + white text, unselected = `CARD_2`). Links: `Select all` · `Clear`. Under the chips: `SwitchHitConfig.loop_preview()` text (e.g. `Loop: 1 › 3 › 4 ... · Skip: 2`).
2. **Speed**: segmented `Fast | Normal | Slow | Custom` (from `SPEED_PRESETS_MS`). Two slider+value rows: `Switch delay (ms)` 15–1000, `Equip delay (ms)` 10–500. Moving a slider → segment shows `Custom` (use `speed_tier()` / exact preset match).
3. **Hit**: `Hit mode` dropdown (`HIT_MODE_LABELS`), `Clicks per slot` spinbox 1–10, `Click hold (ms)` 15–500, `Loop pause (ms)` 0–10000.
4. **Switch method**: segmented `Keyboard | Click hotbar` (`SWITCH_METHOD_LABELS`). When `Click hotbar`: show `☑ Auto-detect hotbar` + three number entries `Slot 1 X`, `Slot 0 X`, `Hotbar Y` (disabled while auto-detect is on).
5. **Auto move**: segmented `Off | Auto Monster | Random` (`MOVE_MODE_LABELS`) + one description line (`MOVE_MODE_DESCRIPTIONS`). When not Off, show: `Step (ms)` 120–2000, `Pause (ms)` 0–60000, `☑ Smart camera` (only Auto Monster), `Wall stuck timeout (s)` 1–30, `Wall escape hold (ms)` 600–5000.
6. **Safety** (collapsible, collapsed by default, shared with Fishing): `☑ Anti-AFK`, interval (s) ≥30, key (entry, default `space`), `☑ Auto focus Roblox on start`.

### 2.4 Fishing tab: config cards
1. **Preset**: segmented `Fast | Balanced | Safe | Custom` (`FISHING_PRESETS`, `FishingConfig.preset_name()`). Choosing a preset fills the fields below.
2. **Timing**: `Hold to cast (s)` 0.1–30 (step 0.1), `Wait for "Click Fast!" (s)` 1–120, `Cooldown (s)` 0–60.
3. **Reel burst**: `Clicks per burst` 1–100, `Click interval (ms)` 15–1000, `☑ Keep clicking while bar is visible` (max 4 bursts, as the engine does).
4. **Cast position** (relative to the Roblox client area): `X`, `Y` entries + buttons:
   - `Use window center`: sets X/Y to center of the detected client rect.
   - `Pick (3s)`: 3-second countdown toast, then reads the cursor position (`win32api.GetCursorPos`) and converts it to client-relative coordinates with the detected window rect.
5. **Test detection**: button `Test "Click Fast!" now` → one screenshot of the scan target, run `ClickFastDetector.detect`, toast `Detected ✓ (metrics)` or `Not detected`. Run it in a thread; send the result back with `post`.
6. **Safety** (same shared card as 2.3 #6).

### 2.5 Empty / error states
- `core` import failed → page shows one card: "Farm needs extra packages: mss, numpy, opencv-python, pynput. Run `pip install -r requirements.txt`." + the exception text (dim). Start is disabled.
- No Roblox window found → Target card shows `No Roblox window detected` (red dim text); Start still allowed (the engine waits for focus) but shows a warn toast.

---

## 3. Tasks

### T1: Dependencies & packaging
**Owner files:** `requirements.txt`, `RobloxMultiManager.spec`
**Depends on:** nothing
**Steps**
1. Add to `requirements.txt`: `mss>=9.0`, `numpy>=1.26`, `opencv-python>=4.9`, `pynput>=1.7`.
2. Install them into `.venv` (`.venv\Scripts\pip install -r requirements.txt`).
3. In the spec `hiddenimports` add: `'pynput.keyboard._win32'`, `'pynput.mouse._win32'`, `'cv2'`, `'mss.windows'`.
4. Check: `.venv\Scripts\python -c "import core.engine, core.hotkeys; print('ok')"` prints `ok`.
**Done when:** the import check passes and nothing else changed.

---

### T2: Sidebar entry + `nav_farm` icon
**Owner files:** `theme.py` (icon only), `ui.py` (sidebar section only, ~L819–863 and `_switch_nav`)
**Depends on:** nothing
**Steps**
1. `theme.py` → `_render_vector_icon`: add `elif name == "nav_farm":` that draws a sprout (stem line from (0.50,0.86) to (0.50,0.45) + two leaf arcs, left and right) with `sw = max(2, int(w * 0.90))`, same helpers (`poly`, `_arc_points`, `_draw_round_polyline`).
2. `ui.py` → `_nav_icon_names`: add `"farm": "nav_farm"`.
3. `ui.py` → `nav_items`: insert `("farm", "Farm", False)` **right after** `("accounts", ...)`.
4. Add a status dot: `self._nav_farm_dot = ctk.CTkLabel(self._nav_buttons["farm"], text="●", text_color=theme.GREEN, fg_color="transparent", font=(self.font, 12))`. Do not place it at start. Add method `set_farm_running(running: bool)` that places it at `relx=0.92, rely=0.5, anchor="e"` or calls `place_forget()`.
5. Temporary placeholder: until T4 is done, register an empty frame `self._views["farm"]` so `_switch_nav("farm")` works.
**Done when:** the app starts, "Farm" shows under "Accounts" with the new icon, the active/inactive colors work in both themes, and clicking it shows an empty page with no errors.

---

### T3b: Target a client by PID (core change)
**Owner files:** `core/window_manager.py`
**Depends on:** nothing
**Steps**
1. Add module state `_TARGET_PID: int | None = None` and functions `set_target_pid(pid: int | None) -> None` and `get_target_pid() -> int | None`.
2. In `find_roblox_window()`: if `_TARGET_PID` is set, keep only candidates whose `pid == _TARGET_PID`; if none match, return `None` (do **not** fall back to another client, that would send input to the wrong account).
3. Add `list_roblox_windows() -> list[WindowInfo]` (same filter, no ranking), and add `pid: int = 0` to the `WindowInfo` dataclass (set it in the callback).
4. Do not change the signatures of existing functions. `capture.py` / `engine.py` must keep working without edits.
**Done when:** with `set_target_pid(None)` the behavior is the same as before; with a PID, only that window is returned; `python -c "import core.engine"` still works.

---

### T3: `FarmController`, the adapter between UI and `core`
**Owner files:** new `farm_controller.py` (project root)
**Depends on:** T1, T3b
**Purpose:** keep all `core` logic out of the widgets. The page only calls this class.
**API to implement**
```python
class FarmController:
    def __init__(self, post: Callable[..., None]): ...
    # state
    available: bool            # False if core import failed
    import_error: str | None
    active_task: TaskMode
    switch_hit: SwitchHitConfig
    fishing: FishingConfig
    settings: AppSettings
    screen_rule: FarmRule      # from core.storage.create_default_screen_rule(), set enabled=False (no UI for it in v1)
    # actions
    def start(self) -> bool
    def stop(self, emergency: bool = False) -> None
    def toggle(self) -> None
    def is_running(self) -> bool
    def push_config(self) -> None          # engine.update_config(...) if running
    def reset_stats(self) -> None
    def set_target_pid(self, pid: int | None) -> None
    def detect_window(self) -> WindowInfo | None
    def list_windows(self) -> list[WindowInfo]
    def test_click_fast(self) -> None      # thread; result via post("farm_test", found, metrics_str)
    def load(self, profile: str = "farm_default") -> None
    def save(self) -> None
    def shutdown(self) -> None             # stop engine + stop hotkeys + save
```
**Rules**
1. Lazy import inside `__init__` with `try/except Exception` → set `available=False`, `import_error=str(e)`.
2. Engine callbacks: `on_log=lambda m: post("farm_log", m)`, `on_status=lambda st: post("farm_status", st)`.
3. **Throttle** `farm_status` to max ~8 per second (keep the latest; always send when `running` changes).
4. `start()` returns False and posts `("toast", msg, "warn")` if the engine refuses (for example no slots selected). It also stores `started_at = time.monotonic()` for the runtime timer.
5. Never call `enable_dpi_awareness()` / `set_windows_app_id()`.
**Done when:** a small script can create `FarmController(print)`, call `start()` / `stop()` and see status/log tuples printed, with no Tk at all.

---

### T4: Farm page shell + layout
**Owner files:** new `farm_view.py`; `ui.py` (only: create the controller, build the view, handle new messages)
**Depends on:** T2, T3
**Steps**
1. `farm_view.py`: `class FarmView(ctk.CTkFrame)` with `__init__(self, parent, app, controller)`. `app` gives `font`, `post`, `show_toast`, `pids`, `storage.accounts`, `status`.
2. Build per design 2.2: header (title, subtitle, status pill, Start/Stop button), task segmented button, Target card, 2-column body: `self.config_area` (CTkScrollableFrame, weight 3) and `self.status_panel` (CTkFrame width 280, `grid_propagate(False)`).
3. Two config containers inside `config_area`: `self.switch_hit_panel` and `self.fishing_panel` (empty frames for T5/T6). Switching the segment does `grid()` / `grid_forget()` and sets `controller.active_task`.
4. **Target card**: dropdown values = `"Focused Roblox window"` + one item per running account: `f"{acc.label} (pid {pid})"` from `app.pids` (read under `app._pids_lock`). Choosing an item → `controller.set_target_pid(pid or None)`. `⟳ Detect` → `controller.detect_window()` → show `process  W×H` or "No Roblox window detected". `Focus window` → `core.window_manager.focus_window(hwnd)`. Checkbox → `settings.only_when_roblox_focused`. Info line from 2.2.
5. Public methods for other tasks: `on_status(st: EngineStatus)`, `on_log(msg: str)`, `on_test_result(found, metrics)`, `refresh_targets()`, `set_running_ui(running: bool)`.
6. `ui.py`:
   - In `App.__init__` (before `_build`): `self.farm = FarmController(self.post)`.
   - In `_build()`: replace the T2 placeholder with `self._views["farm"] = FarmView(self.views_container, self, self.farm)`.
   - In `_handle_msg`: `farm_status` → `self._views["farm"].on_status(st)` + `self.set_farm_running(st.running)`; `farm_log` → `self._append_log(f"[Farm] {msg}")` + `view.on_log(msg)`; `farm_test` → `view.on_test_result(...)`.
   - In `_switch_nav`: when `key == "farm"` → `view.refresh_targets()`.
7. If `controller.available` is False → show the error card (2.5) only.
**Done when:** the page matches the wireframe layout at 940×640 and 1140×740 in both themes, tabs switch, the target dropdown lists running clients, and Start/Stop works with default configs.

---

### T5: Switch Hit config panel
**Owner files:** `farm_view.py`: only method `_build_switch_hit_panel()` and its helpers (prefix helpers with `_sh_`)
**Depends on:** T4
**Steps**
1. Build cards 1–5 from design 2.3 inside `self.switch_hit_panel`. Build the shared **Safety** card once (`_build_safety_card(parent)`) and coordinate with T6: T5 creates the helper, T6 calls it.
2. Every widget writes into `controller.switch_hit` (or `controller.settings`), then calls `self._on_config_changed()`, which does `controller.push_config()` + schedules a debounced save (T8 hook; until T8 exists, a no-op method).
3. Validation: clamp to the ranges in `SwitchHitConfig.from_dict`. Bad numbers in entries → revert to the last valid value on focus-out/Enter.
4. Live: update the loop preview label when chips change; show/hide the hotbar coordinate rows and the auto-move sub-options as described.
5. Block Start when no slot is selected: the header Start button is disabled and a dim hint shows "Select at least one hotbar slot".
**Done when:** all fields round-trip to `controller.switch_hit.to_dict()` correctly (check by printing), presets switch to `Custom` when sliders move, and edits during a run change engine behavior (e.g. switch delay).

---

### T6: Fishing config panel
**Owner files:** `farm_view.py`: only method `_build_fishing_panel()` and helpers (prefix `_fi_`)
**Depends on:** T4 (uses `_build_safety_card` from T5; if T5 is not merged yet, add a stub with the same name and tell the coordinator)
**Steps**
1. Build cards 1–5 from design 2.4 inside `self.fishing_panel`.
2. Preset segment ↔ fields two-way sync using `FISHING_PRESETS` and `FishingConfig.preset_name()`; any manual edit that does not match a preset → `Custom`.
3. `Use window center`: from `controller.detect_window().client_rect` → `cast_x = width//2`, `cast_y = height//2`. Toast if there is no window.
4. `Pick (3s)`: `root.after` countdown (toast "Move mouse to the cast spot… 3/2/1"), then `win32api.GetCursorPos()`, subtract `client_rect.x/y`, clamp to the rect, write X/Y.
5. `Test "Click Fast!" now` → `controller.test_click_fast()`; disable the button until `on_test_result` comes back.
6. Same change/validation flow as T5 (`_on_config_changed`).
**Done when:** presets fill fields correctly, X/Y pickers produce client-relative coordinates, and the test button returns a toast without freezing the UI.

---

### T7: Live status & stats panel
**Owner files:** `farm_view.py`: only `_build_status_panel()`, `on_status()`, `on_log()`, runtime timer
**Depends on:** T4
**Steps**
1. Build the right panel per 2.2: state label (wraps, bold), runtime `HH:MM:SS` (update every 1 s with `after` only while running), a divider, then **two stat groups**: Switch Hit (active slot chip, swings, loops, hits/sec, move status) and Fishing (casts = `fishing_loops`, catches = `fishing_catches`, success % = catches/casts). Show only the group for the current tab.
2. `[Reset stats]` → `controller.reset_stats()` and zero the labels.
3. Mini log: a read-only `tk.Text` (Consolas 9, height 6 lines), keep the last 60 lines, auto-scroll, colors from theme (`theme.resolve(...)` as in `_build_activity_view`).
4. Footer hint `F6 Start/Stop · F8 Emergency stop` (dim, 11px).
5. `on_status(st)`: update labels; `set_running_ui(st.running)` → header button color/text, status pill, disable the task segment while running, start/stop the runtime timer. Map state text that starts with "Waiting for Roblox focus" → warn pill.
6. Use the number format `f"{n:,}"`.
**Done when:** during a run the numbers update smoothly (no flicker, UI stays responsive) and after Stop the pill returns to Idle and the timer stops.

---

### T8: Persistence
**Owner files:** `farm_controller.py` (`load`/`save`), `farm_view.py` (`_on_config_changed` debounce + populate widgets from config)
**Depends on:** T5, T6, T7
**Steps**
1. Profile name `farm_default` via `core.storage.save_profile/load_profile` (file: `data/profiles/farm_default.json` next to the exe/app dir).
2. On `FarmController.__init__` → `load()`. `FarmView` fills all widgets from the loaded config (method `populate_from_config()`), including the selected task tab.
3. Debounced save: 600 ms after the last change (`after_cancel` + `after`). Also save on Stop and on `shutdown()`.
4. Wrap save/load in try/except; on error → `post("log", "[Farm] Could not save profile: ...")`, never crash.
5. Do **not** store farm data in `accounts.json` (`storage.py`).
**Done when:** change settings → restart the app → all values and the selected tab are restored.

---

### T9: Global hotkeys + app lifecycle
**Owner files:** `farm_controller.py`, `main.py` (`on_close` only)
**Depends on:** T8
**Steps**
1. In `FarmController`: when `available`, create `GlobalHotkeyManager(on_toggle_start=..., on_quick_snip=lambda: None, on_emergency_stop=...)` and `start()` it. The callbacks run in the pynput thread → **only** `post("farm_hotkey", "toggle" | "estop")`; `ui.py._handle_msg` calls `controller.toggle()` / `controller.stop(emergency=True)` on the Tk thread.
2. Toast on hotkey actions ("Farm started (F6)", "Emergency stop (F8)", kind `warn` for the stop).
3. `main.py` → `on_close()`: call `app.farm.shutdown()` (in try/except) **before** `mutex.release()`.
4. Engine must also stop when the user clicks "Close all clients" in Settings (`App.close_all`): call `self.farm.stop()` there.
5. If the targeted PID client closes (`"closing"` message in `_handle_msg` for that account's pid) → `farm.stop()` + warn toast "Target client closed. Farm stopped." + reset the target to "Focused Roblox window".
**Done when:** F6 toggles while Roblox has focus, F8 always stops and releases keys, closing the app never leaves keys/mouse held, and no thread errors on exit.

---

### T10: QA / manual test pass
**Owner:** QA subagent (read-only on code; report bugs back to the coordinator with file:line)
**Depends on:** T9
**Checklist**
- [ ] App starts with and without the new packages (uninstall `pynput` in a temp venv → error card, app still works).
- [ ] Sidebar: Farm is directly under Accounts; icon/colors right in Light and Dark; green dot only while running.
- [ ] 940×640 and 1140×740: nothing clipped; config area scrolls.
- [ ] Switch Hit: chips, presets, hit mode, click-hotbar coords, auto-move options all show/hide and save.
- [ ] Fishing: presets ↔ Custom, center/pick position, test detection returns without UI freeze.
- [ ] Start with no slots → blocked with a hint. Start with no Roblox window → warn toast, state "Waiting for Roblox focus".
- [ ] Target dropdown lists running clients; choosing a PID and focusing another client → engine waits (no input sent to the wrong client).
- [ ] Live edit during a run (switch delay, click count) takes effect.
- [ ] F6 / F8 hotkeys; close app during a run; "Close all clients" during a run.
- [ ] Restart restores config + selected tab.
- [ ] `pyinstaller RobloxMultiManager.spec` builds and the exe opens the Farm page.
- [ ] Activity log shows `[Farm] ...` lines; no `Internal error handling` lines.

---

## 4. Hand-off format (every subagent, at the end of a task)
Reply to the coordinator with:
1. Task ID + status (`done` / `blocked`).
2. Files changed (with line ranges).
3. How you verified it (command/manual steps + result).
4. Any interface change other tasks must know about (method names, message kinds).
5. Open questions / risks.

## 5. Message kinds added to `App._handle_msg` (contract)
| kind | args | sender |
|---|---|---|
| `farm_status` | `EngineStatus` | FarmController (throttled) |
| `farm_log` | `msg: str` | FarmController |
| `farm_test` | `found: bool, metrics: str` | FarmController.test_click_fast |
| `farm_hotkey` | `"toggle"` \| `"estop"` | GlobalHotkeyManager callbacks |
