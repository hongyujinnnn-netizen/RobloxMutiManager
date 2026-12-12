# TASK: Auto Monster — "Approach → Engage → Kill → Next" smart hunting

> Owner: subagent. Read this whole file before writing code.
> Scope: `core/navigation.py`, `core/engine.py`, `core/models.py`, `farm_view.py`, `tests/`.
> Do NOT break the no-go landmark system (previous task, see `agent/tasks_done_nogo_landmarks.md`) —
> every movement must still go through `FarmEngine._safe_move` / `_rotate_cam`.
> Do NOT touch fishing, launcher, roblox_api.

---

## 0. What the user wants

> "Move **near** the monster, **hit it until it is dead**, only **then** move to the next monster.
> Be smart about getting close."

### Reference material (already copied into the repo)

| File | What it shows |
|---|---|
| `tests/fixtures/monster/manual_kill_reference.mp4` | 13 s, 1906×984, 30 fps. **Human playing correctly** — this is the target behaviour. 3 kills. |
| `tests/fixtures/monster/static_monsters_4_marked.jpg` | 1024×529. 4 monsters circled in red, standing still on snow. Centers ≈ (527,82), (662,150), (755,110), (185,205). Player at ≈ (512,260). |
| `tests/fixtures/monster/frames/*.jpg` | Key frames from the video at full res (names = timestamp + state) |

### What the video shows (timeline — use for the replay test, Step 9)

| t (s) | Event | Visual cues |
|---|---|---|
| 0.0 | Player standing next to a monster (approached) | small icy golem ~1 body-width up-left of the player |
| 0.5 | **Kill** | big white radial flash centred on the monster, purple orb appears |
| 1.0–1.5 | Post-kill | purple orb + cyan snowflake particles; **snowflake counter pops in bottom-left (`651`)** |
| 2.0–2.5 | Search / walk to next | camera turns, next golem visible ahead; counter `653` |
| 3.0–5.5 | **Engaged**: player stands adjacent (monster ≈ 0.10 × frame-height above/left of player), does NOT walk away, hits continuously | monster has a **thin HP bar above its head** |
| 6.0 | **Kill** | white flash → purple orb at 6.5 |
| 7.0–8.0 | Walk to next (counter `655`) | red damage tint at 8.5 s (player is being hit — ignore) |
| 9.5 | **Kill** | white flash → purple orb at 10.0, counter `656`→`657` |
| 11–12 | Idle, no monster in reach | |
| 12.5 | New monster appears far bottom-right | |

**Key facts derived from the reference:**
1. **Monsters mostly stand still.** They are pale icy-rock golems: white/light-blue with darker blue
   shading (sampled RGB: min ≈ (30–57, 68–85, 104–141), mean ≈ (120–196, 150–217, 187–237)), on snow
   ≈ (220, 234, 247). They have a small dark HP bar (with blue fill) floating above them.
2. Engage distance in the video ≈ **0.08–0.12 × frame height** from the player's feet
   (≈ 50 px on a 529-px-tall window). The player stops there and does not move until the kill.
3. Kill takes ~2–5 s of continuous hitting.
4. A kill is very visible: **white flash → purple orb → snowflake counter appears/changes**.

### Why the current code fails (verified by reading `core/engine.py` `_run_movement_loop` and `MonsterDetector.scan_frame`)

1. **Detection is motion-only.** `scan_frame` diffs two frames 250 ms apart. Standing monsters
   produce no diff → not detected → bot roams/sweeps the camera instead of walking to them.
   When they *are* detected it's because of hit VFX, which is noisy and jumps around.
2. **It actively runs away from the monster it should be killing.** The `same_zone_chases >= 3`
   branch (~engine.py:1043, log `"Skipping stationary target — backing away"`) fires exactly when the
   player is next to a monster that isn't moving → bot walks away mid-fight.
3. **Open-loop chase, no stop condition.** Each chase step holds keys for `dist * base_step * 2.6` ms
   then rescans; there is no "close enough → stop and fight" state, so it overshoots, walks through
   the monster, or oscillates.
4. **No kill confirmation / no target persistence.** Every loop picks "the nearest moving blob"
   from scratch; nothing remembers *which* monster we're fighting or waits for it to die.
5. **Hit-cursor not aimed.** Switch Hit uses `HitMode.CLICK_AT_CURSOR`; the cursor is wherever the
   user left it, not on the monster.

---

## 1. Target design

A **hunt state machine** inside the Auto Monster branch of `_run_movement_loop`, backed by an
appearance-based detector and a single-target tracker.

```mermaid
stateDiagram-v2
    [*] --> SEARCH
    SEARCH --> APPROACH: target acquired (tracker locked)
    SEARCH --> SEARCH: none visible → camera sweep / roam (existing logic, safe_move)
    APPROACH --> ENGAGE: dist <= ENGAGE_RADIUS
    APPROACH --> SEARCH: target lost > LOST_GRACE or path blocked by no-go
    ENGAGE --> CONFIRM_KILL: kill cue seen OR target vanished in place
    ENGAGE --> APPROACH: target drifted > ENGAGE_RADIUS * 1.6
    ENGAGE --> SEARCH: ENGAGE_MAX_SEC timeout → blacklist target
    CONFIRM_KILL --> LOOT_PAUSE: confirmed
    CONFIRM_KILL --> ENGAGE: false alarm (target still there)
    LOOT_PAUSE --> SEARCH: after LOOT_PAUSE_MS, pick next nearest from current frame
```

New pieces (all pure / unit-testable except the engine glue):
- `MonsterAppearanceDetector` (navigation.py) — finds **standing** monsters by colour + texture + HP bar.
- `TargetTracker` (navigation.py) — locks one target, associates detections frame-to-frame, holds a blacklist.
- `KillConfirmer` (navigation.py) — decides "dead" from flash / orb / counter / disappearance.
- `HuntStateMachine` (new file `core/hunt.py`) — pure decision logic: given `(frame, detections, omap, now)` returns an **action** (`Move(keys, ms)`, `Hold`, `Rotate(dir, ms)`, `Aim(x, y)`). The engine executes actions. This makes it replayable on the video offline.

---

## 2. Step-by-step implementation flow

### Step 1 — Fixtures, labels, and test skeleton FIRST

1. Create `tests/fixtures/monster/labels.json`:
   - `static_monsters_4_marked.jpg`: the 4 monster centers above (pixel coords) + player `(512,260)`.
   - For each `frames/*.jpg`: label `state` (from filename), and for `engaged_*` / `approach` frames the
     monster center in pixels (open the image with `read_file` and measure; approximate is fine).
   - Video kill timestamps: `[0.5, 6.0, 9.5]` (tolerance ±0.8 s).
2. Create `tests/test_hunt.py` with (initially failing) tests:
   - `test_detect_static_monsters` → detector finds ≥ 3 of 4 labelled monsters (center within
     0.04 × frame-width) in `static_monsters_4_marked.jpg`, and **0 detections** on the player, the HUD,
     the ice floor polygons, the slate paths, the wooden fence, and the red circles themselves
     (treat pure red `r>200,g<80,b<80` as ignore — it's annotation).
   - `test_detect_engaged_monster` → on `frames/t03.0_engaged_adjacent.jpg` detects the monster near
     the player and reports `dist_norm <= ENGAGE_RADIUS`.
   - `test_resolution_independent` → same results when the image is resized to 1280×720 and 1906×984.
   - `test_kill_confirm_on_video` → replay (Step 9) yields kill events at 0.5/6.0/9.5 s ±0.8 s and
     **no more than 1 false kill**.
   - `test_no_backaway_while_engaged` → replay never emits a `Move` action during t ∈ [3.0, 5.6] s
     except micro-adjust moves ≤ `MICRO_STEP_MS`.
   - `test_existing_nogo_tests_still_pass` → just run `tests/test_nogo_landmarks.py` (all 34 must stay green).
3. `.\.venv\Scripts\python -m pytest tests -q` after every step.

### Step 2 — `MonsterAppearanceDetector` (standing monsters)

File: `core/navigation.py`. Pure function of one image. Work on a **320×180** numpy array
(160×90 is too coarse: a far monster is ~15 px on a 1024-wide window → only 2 cells at 160).

1. **HUD + annotation mask**: reuse `HUD_MASK_RECTS` (scale ×2 for 320×180) and also mask the
   snowflake counter / money area (bottom-left `x<0.14w, y>0.76h`) and the hotbar.
2. **Player mask**: ellipse around the player's feet, center `(0.50w, 0.49h)`, radii `(0.035w, 0.07h)`;
   also mask red-cape pixels (`r>150, g<90, b<90`) and their 4-px dilation.
3. **Candidate "icy golem" pixels** (start values — tune on fixtures):
   - blue-shaded: `b >= 100 and (b - r) >= 40 and (g - r) >= 15 and r <= 175 and (r+g+b) <= 600`
   - must NOT be flat ice floor: compute local std of luminance in a 5×5 window (`cv2.blur` of
     `L` and `L²`) → keep only `std >= 12` (golems are rocky/textured; ice floor & slate are flat).
   - must NOT be bright cyan crystal: reject `b >= 235 and g >= 215 and (b - r) >= 60` blobs larger
     than `0.004 × area` (crystals are big neon shapes).
4. Morph close (3×3) → `cv2.connectedComponentsWithStats`. Keep blobs with
   area between `MIN_AREA = 6e-5 × (W×H)` and `MAX_AREA = 0.012 × (W×H)` (scale-free), aspect
   `0.4 <= w/h <= 2.5`, fill ≥ 0.25.
5. **Context check**: in a ring 1.5× the bbox, ≥ 45 % of pixels must be snow/ice-floor
   (`r>=170, g>=190, b>=210`) — golems stand on open floor; this rejects blue shading on rocks,
   walls, trees and the fence.
6. **HP-bar boost** (optional but very useful): look in a strip `[y1 - 0.6h_box, y1]` above the blob
   for a thin horizontal run (height ≤ 3 px at 320×180, width 0.5–1.6 × blob width) of dark pixels
   (`r+g+b <= 200`) possibly containing blue/green fill. Found → `confidence += 0.3`, store
   `hp_fill_ratio` (filled length / bar length) for Step 4.
7. Also merge in motion blobs from the existing `scan_frame` (moving monsters) as secondary
   candidates (`confidence 0.4`), deduplicated by distance.
8. Return `list[MonsterCandidate(cx, cy, bbox, area, dist_norm, dx_norm, dy_norm, confidence, hp_fill)]`
   in **normalised coordinates** (`dx_norm = (cx - player_x)/H`, same convention as current code so
   `vector_to_wasd` keeps working).
9. Filter through the obstacle map exactly like today: skip candidates with
   `omap.is_near_portal(...)`, `omap.has_closer_landmark_on_vector(...)` and `omap.is_path_blocked(...)`.
10. Performance budget: **≤ 15 ms** per frame on 1906×984 (numpy/cv2 only, no python per-pixel loops).

### Step 3 — `TargetTracker` (stick to ONE monster)

1. State: `locked: MonsterCandidate | None`, `track_id`, `first_seen`, `last_seen`, `lost_frames`,
   `hp_history: deque[(t, hp_fill)]`, `blacklist: list[(screen_bearing, dist, until_t)]`.
2. `select(candidates, now)`:
   - If locked: associate the candidate nearest to the predicted position within
     `ASSOC_RADIUS = max(0.06, 0.5 × locked.dist_norm)`; keep lock (**stickiness**) unless a new
     candidate is ≥ 40 % closer AND we are not in ENGAGE.
   - If not locked: pick by cost
     `cost = dist_norm × (1.25 if dy_norm < 0 else 1.0)` (walking "up-screen" is farther in world
     space with this camera) `+ 0.15 × (1 - confidence)` `+ 0.4 if path cost via omap sector score > BLOCK_THRESHOLD`
     and skip blacklisted bearings. Prefer the **closest reachable** one.
3. `on_camera_rotate(dir, ms)` / `on_move(ux, uy, ms)`: shift the predicted position (reuse the
   `YAW_DEG_PER_MS` / `CELLS_PER_MS` constants from `NoGoMemory`) so the lock survives camera turns.
4. `lost_frames += 1` when no association; `LOST_GRACE = 3` scans before unlocking.
5. Blacklist entries expire after `BLACKLIST_SEC = 20`.

### Step 4 — `KillConfirmer`

Inputs: previous + current frame, locked target bbox, current tracker state. Emit `KillEvent` when
**any strong cue** OR **two weak cues** occur within a 1.2 s window:

| Cue | Type | How to detect (resolution-independent) |
|---|---|---|
| **Snowflake counter changed/appeared** | strong | ROI bottom-left `x∈[0, 0.13w], y∈[0.78h, 0.86h]` (above the `127.6T` speed line). Detect the cyan snowflake icon (`b>=200, g>=170, r<=140`, ≥ 25 px at native res) → counter visible. Diff the digit area to the right of the icon vs. the last value (binary threshold of white-with-dark-outline text, XOR ratio ≥ 0.12) → changed. **Appearance after absence also counts.** No OCR needed. Must stay correct when the leaderboard / other HUD changes. |
| White radial flash at target | weak | in a box 3× target bbox: fraction of near-white pixels (`min(r,g,b) >= 240`) jumps by ≥ 0.25 vs. previous frame |
| Purple orb at target | strong-ish (counts as strong if within 1.5 s after a flash) | ≥ 20 px (native) of `r∈[90,190], b>=170, g<=110, (b-g)>=80` within 2× target bbox |
| Target vanished in place | weak | tracker lost the target for ≥ 2 consecutive scans **while the camera did not move** (use existing `cam_moved` flag) and player didn't move |
| HP bar reached ~0 / disappeared | weak | `hp_fill <= 0.08` or HP bar no longer found where the target was |

After a kill: reset the tracker lock, record `kills += 1`, `last_kill_t`, time-to-kill.
Cooldown 0.8 s before another kill can be emitted (avoid double counting the same flash + orb + counter).

### Step 5 — `HuntStateMachine` (`core/hunt.py`, pure logic)

```python
@dataclass
class Action: kind: Literal["move","hold","rotate","aim","none"]; keys=(); ms=0; dir=""; x=0; y=0; reason=""

class HuntStateMachine:
    def step(self, frame, prev_frame, candidates, omap, cam_moved, now) -> list[Action]
```

Per state:
- **SEARCH**
  - If tracker selects a target → `APPROACH`.
  - Else delegate to the *existing* miss-scan behaviour (smart-cam sweep at `miss_scans` 1/2, roam at
    3), emitted as actions. Do not duplicate that logic — move it into a helper the machine calls.
- **APPROACH** (closed loop, short pulses)
  - `keys, ux, uy = vector_to_wasd(dx, dy)`.
  - Pulse length: `ms = clamp(dist_norm × APPROACH_MS_PER_UNIT, 120, base_step)` with
    `APPROACH_MS_PER_UNIT ≈ 2200` (tune), and **shorten to 60 %** when
    `dist_norm < 2 × ENGAGE_RADIUS` (decelerate, avoid overshoot). Re-detect after every pulse
    (one capture + detect, not the 250 ms two-frame motion pair — appearance needs only one frame).
  - **Smart camera (if enabled)**: if the target is in the outer 30 % of the width, emit
    `Rotate(toward target, 180–300 ms)` *before* moving so W is roughly toward the target; do not
    rotate while `dist_norm < 2 × ENGAGE_RADIUS`.
  - If the direct direction is no-go (guard redirects) twice in a row → try a 2-step detour
    (±45° for one pulse, then re-aim); after 3 failed detours blacklist target → `SEARCH`.
  - Progress check: if `dist_norm` didn't shrink by ≥ 10 % over 4 pulses → treat as blocked: call the
    existing wall-stuck helper; blacklist target if still no progress.
  - `dist_norm <= ENGAGE_RADIUS` → `ENGAGE` (emit `Hold`).
- **ENGAGE** (the core user request)
  - Emit `Hold` (release WASD). **No back-away, no roaming, no camera sweep.**
  - If `aim_cursor_at_target` and hit mode is `click_at_cursor`: emit `Aim(target screen x,y)` once
    on entry and whenever the target moves > 3 % of width (cursor move only; Switch Hit keeps clicking).
  - Micro-adjust: if `ENGAGE_RADIUS < dist_norm <= 1.6 × ENGAGE_RADIUS` → one `Move` of
    `MICRO_STEP_MS = 120` toward it, max once per 0.8 s. If `> 1.6×` → back to `APPROACH`.
  - Track HP: if `hp_fill` hasn't decreased in `NO_DAMAGE_SEC = 4` (and HP bar is visible) → try one
    micro step toward + re-aim; if still no damage after another 2 s → blacklist → `SEARCH`.
  - Hard timeout `ENGAGE_MAX_SEC` (default 10) → blacklist → `SEARCH`.
  - Kill cue (Step 4) → `CONFIRM_KILL`.
  - If the player is taking damage (red screen tint: mean `r - b >= 25` over the frame border) — do
    nothing special, keep fighting (the video shows this is normal).
- **CONFIRM_KILL**: wait up to 0.5 s for a second cue or for the target to stay gone; if the target is
  clearly still there (same position, HP bar present) → back to `ENGAGE`; else emit kill → `LOOT_PAUSE`.
- **LOOT_PAUSE**: `Hold` for `LOOT_PAUSE_MS` (default 350) so the orb/drop is collected, then
  immediately run detection on the latest frame and select the next nearest target (**no camera
  sweep if one is already visible**) → `APPROACH` or `SEARCH`.

### Step 6 — Engine integration (`core/engine.py`)

1. In `_run_movement_loop`'s Auto Monster branch, replace the chase / same-zone / back-away block
   (currently ~lines 1030–1110) with:
   `actions = self._hunt.step(...)` → execute each action:
   - `move` → `self._safe_move(keys, ux, uy, ms, omap, tag="hunt")` (keep the no-go guard!),
   - `hold` → `self.controller.release_movement_keys()`,
   - `rotate` → `self._rotate_cam(dir, ms)` and notify tracker + NoGoMemory,
   - `aim` → new `self.controller.move_cursor(x, y)` in `core/input_controller.py` (screen coords =
     scan rect origin + frame coords). Only when Roblox is focused; never click from here.
2. **Delete** the `same_zone_chases` back-away logic entirely (root cause #2).
3. Keep, in this priority order, the existing safety branches *before* the hunt step:
   wall-stuck escape → proactive no-go retreat (`omap.too_close`) → hunt step. But: while in
   `ENGAGE`, proactive retreat should only fire for `portal_too_close` / `landmark_too_close`
   (real no-go), **not** for generic obstacle scores (the monster's own blue pixels can raise sector scores).
4. During `ENGAGE` the loop cadence should be fast: capture every ~150 ms, no 250 ms motion pair.
   In other states keep the motion pair only if needed for the secondary motion candidates.
5. Status text (`self._move_status`): `Searching`, `Approach (0.21)`, `Engage #12 (2.3s)`,
   `Kill ✓ (3.1s)`, `Loot`. Log kills: `[AUTO MONSTER] Kill #12 in 3.1s (counter+orb)`; log
   blacklist reasons. Rate-limit approach logs to 1 per 2 s.
6. Expose `kills`, `avg_ttk` in `EngineStatus` and show them in the UI stats line if one exists.

### Step 7 — Config + UI

`core/models.py` `SwitchHitConfig` (pattern: `smart_camera`, `avoid_landmarks`; defaults so old profiles load):
- `engage_radius: float = 0.11` (clamp 0.05–0.25, normalised by frame height)
- `engage_max_sec: float = 10.0` (clamp 3–30)
- `loot_pause_ms: int = 350` (clamp 0–2000)
- `aim_cursor_at_target: bool = True`
- `hunt_mode: str = "engage"` (`"engage"` = new state machine, `"legacy"` = old chase loop kept as fallback)

`farm_view.py` (Auto Monster section, next to Smart camera / Avoid landmarks): entries
**"Engage distance"**, **"Max fight time (s)"**, **"Loot pause (ms)"**, checkbox **"Aim cursor at
monster"**, and a combo **"Hunt mode: Engage / Legacy"**. Add the keys to
`data/profiles/farm_default.json`.

### Step 8 — Debug tooling

1. `HuntStateMachine.render_debug(frame)`: draw candidates (yellow), locked target (green box + id),
   engage radius circle around the player, current state + timer, HP fill, kill cues fired.
2. `RMM_HUNT_DEBUG=1` → save an overlay every state change to `data/debug/hunt_<t>_<state>.png`
   (max 2/s, keep last 100).
3. `tests/replay_video.py <mp4> [--out tests/out/hunt]` → runs detector + tracker + kill confirmer +
   state machine on every 3rd frame with a **fake controller** that just records actions, prints a
   timeline (`t, state, target, action, kill`) and writes overlays. The fake controller must update
   nothing in the video (the video is pre-recorded), so the replay checks **perception + decisions**,
   not movement physics.

### Step 9 — Replay validation on the reference video

Run `tests/replay_video.py tests/fixtures/monster/manual_kill_reference.mp4` and check:
- Kills detected at ≈ 0.5, 6.0, 9.5 s (±0.8 s), ≤ 1 false kill.
- During 3.0–5.6 s state is `ENGAGE` and no back-away / roam action is emitted.
- At 2.0–2.5 s and 7.0–8.0 s the state is `APPROACH`/`SEARCH` toward the next golem.
- 11–12 s: `SEARCH` (no phantom target on the ice floor).
Paste the printed timeline (shortened) into "## Result".

### Step 10 — Verification checklist (all required)

- [x] `.\.venv\Scripts\python -m pytest tests -q` all green (new hunt tests + the 34 no-go tests).
- [x] `py_compile` for `core/*.py`, `farm_view.py`, `main.py`.
- [x] Detector ≤ 15 ms/frame at 1906×984; full hunt step ≤ 30 ms.
- [x] Overlays for `static_monsters_4_marked.jpg` and all `frames/*.jpg` written to `tests/out/hunt/`
      and **visually inspected** (open them with `read_file`): boxes on the golems, none on
      player/HUD/ice floor/fence/crystals.
- [x] Old profile JSON without new keys loads with defaults; `hunt_mode="legacy"` reproduces old behaviour.
- [x] No direct `controller.hold_movement_keys` calls added outside `_safe_move`.
- [x] Fill in "## Result": what was built, final thresholds, replay timeline, known limitations, and
      what needs live tuning (`ENGAGE_RADIUS`, `APPROACH_MS_PER_UNIT`, counter ROI on other window sizes).

---

## 3. Constants (top of `core/hunt.py`, overridable from config)

| Name | Start | Meaning |
|---|---|---|
| `ENGAGE_RADIUS` | 0.11 | stop-and-fight distance (× frame height) |
| `APPROACH_MS_PER_UNIT` | 2200 | key-hold ms per 1.0 normalised distance |
| `MICRO_STEP_MS` | 120 | re-centre step while engaged |
| `ENGAGE_MAX_SEC` | 10.0 | give up on a target |
| `NO_DAMAGE_SEC` | 4.0 | HP not dropping → reposition, then give up |
| `LOOT_PAUSE_MS` | 350 | wait after kill |
| `LOST_GRACE` | 3 | scans before dropping lock |
| `BLACKLIST_SEC` | 20 | ignore a failed target this long |
| `KILL_COOLDOWN_SEC` | 0.8 | min time between kill events |

## 4. Rules for the subagent

- Pure perception/decision code must not touch the window/controller (so the replay + tests run offline).
- Keep the no-go landmark guarantees: never bypass `_safe_move`; never chase a monster through a
  landmark/portal.
- Don't overfit to exact pixels of these fixtures; prefer ratios/normalised thresholds. If a cue
  can't be made reliable, disable it by default and document why.
- If more reference data is needed (e.g. other maps/monster types), stop and say exactly which
  screenshots/videos to record.

## Result

### What was built
1. **Appearance & multi-cue perception (`core/navigation.py`)**:
   - `MonsterCandidate` dataclass in normalized screen coordinates (`cx`, `cy`, `bbox`, `area`, `dist_norm`, `dx_norm`, `dy_norm`, `confidence`, `hp_fill`, `source`).
   - `MonsterAppearanceDetector`: single-frame 320×180 numpy/OpenCV detector for standing icy-rock golems (pale stone-blue shading band + 5×5 local luminance std + 3×3 neighbor filter to prevent bridging onto 1-px ice-polygon borders + walkable snow/ice ring context check + wooden-fence/cyan-crystal/HUD/player/red-annotation masking + native-resolution HP-bar crop boost), optional vectorized secondary motion-blob merge (`confidence=0.4`), and `ObstacleMap` portal/landmark/path filtering.
   - `TargetTracker`: single-target lock with stickiness (switches only when not engaged and another candidate is ≥ 40% closer), `on_camera_rotate` / `on_move` dead-reckoning using `YAW_DEG_PER_MS` / `CELLS_PER_MS`, `freeze_loss` during brief red damage screen tints, `LOST_GRACE = 3`, corpse-spot post-kill suppression (`1.5 s`), and expiring `blacklist` (`BLACKLIST_SEC = 20 s`).
   - `KillConfirmer`: multi-cue kill confirmation emitting `KillEvent` on any strong cue or ≥ 2 distinct weak cues within `1.2 s` (`KILL_COOLDOWN_SEC = 0.8 s`): bottom-left snowflake counter appear/change (outlined white-on-black digit diff without OCR, auto-hide shrink/fade rejection, and red damage tint freeze), white radial flash (`+0.25` jump in `min(r,g,b) >= 240`), purple orb (promoted to strong within `1.5 s` after flash; player feet masked), stationary vanish (`lost_frames >= 3`), and HP bar empty/gone.
   - `border_red_tint_score` / `is_red_damage_tint` helpers.
2. **Pure Hunt State Machine (`core/hunt.py`)**:
   - `Action`, top-level tunable constants, shared `plan_search_miss_actions` sweep/roam helper, and `HuntStateMachine` (`SEARCH`, `APPROACH`, `ENGAGE`, `CONFIRM_KILL`, `LOOT_PAUSE`) with closed-loop approach pulses (decelerating within `2 × ENGAGE_RADIUS`), smart-camera centering, 2-step no-go detouring + blacklisting, 4-pulse stall detection, stationary `ENGAGE` (no back-away/roam/sweep, optional cursor aim, `120 ms` micro-adjust, no-damage nudge/blacklist, `ENGAGE_MAX_SEC` timeout), `CONFIRM_KILL` verification, `LOOT_PAUSE` followed by immediate next-target pick, and `render_debug(frame)`.
3. **Engine, Input Controller, Config & UI (`core/input_controller.py`, `core/models.py`, `core/engine.py`, `farm_view.py`, `data/profiles/farm_default.json`)**:
   - Added `RobloxInputController.move_cursor(x, y)` (cursor positioning without clicking).
   - Added `engage_radius`, `engage_max_sec`, `loot_pause_ms`, `aim_cursor_at_target`, and `hunt_mode` (`"engage"` / `"legacy"`) to `SwitchHitConfig` with backwards-compatible defaults and clamping, plus `data/profiles/farm_default.json` and `farm_view.py` Auto Monster controls.
   - Integrated `HuntStateMachine` into `FarmEngine._run_movement_loop`, deleted `same_zone_chases` back-away logic, preserved `hunt_mode="legacy"` fallback, routed all movement through `_safe_move` and camera rotation through `_rotate_cam` (notifying both `NoGoMemory` and `HuntStateMachine`), scoped `ENGAGE` proactive retreats to real no-go (`portal_too_close` / `landmark_too_close`) only, paused wall-stuck checks during stationary `ENGAGE`, sped up combat cadence to ~150 ms single-frame polling, exposed `kills` and `avg_ttk` in `EngineStatus` and Live Status UI, and added `RMM_HUNT_DEBUG=1` overlay dumps to `data/debug/hunt_*.png`.
4. **Fixtures, Tests & Replay (`tests/fixtures/monster/labels.json`, `tests/test_hunt.py`, `tests/replay_video.py`)**:
   - Added 15 new offline tests covering static detection (4/4 hit, 0 forbidden detections), engaged distance, resolution independence (`1280×720` & `1906×984`), tracker stickiness/blacklist, kill confirmer rules/cooldown, state-machine transitions, video kill accuracy & no-backaway & idle search, perf budgets, profile backwards compatibility, `RMM_HUNT_DEBUG`, and AST check that no direct `hold_movement_keys` calls exist outside `_safe_move`.

### Final tuned thresholds
- **Detector (320×180 `NEAREST`)**: icy-golem shading `120 <= b <= 235`, `38 <= b-r <= 86`, `21 <= g-r <= 48`, `b-g >= 18`, `(g-r)/(b-r) >= 0.36`, `r <= 178`, `r+g+b <= 605`, 5×5 local std `>= 12.0`, 3×3 neighbor count `>= 3`; blob area `[6e-5, 0.012] × (W×H)` (min 6 px), aspect `[0.40, 2.60]`, fill `>= 0.28`, `mean_lum >= 132`, `min_lum <= 160`, `p10_lum <= 175`, `24 <= mean(g-r) <= 45`, `mean(b-r) <= 82`; 1.5× context ring walkable snow/ice `>= 0.45` (`>= 0.22` with HP bar) and wooden fence `< 0.05`. Player mask ellipse `(0.50w, 0.49h)` radii `(0.027w, 0.060h)` + red cape/annotation 7×7 dilation.
- **Hunt constants**: `ENGAGE_RADIUS=0.11`, `APPROACH_MS_PER_UNIT=2200`, `MICRO_STEP_MS=120`, `ENGAGE_MAX_SEC=10.0`, `NO_DAMAGE_SEC=4.0`, `LOOT_PAUSE_MS=350`, `LOST_GRACE=3`, `BLACKLIST_SEC=20.0`, `KILL_COOLDOWN_SEC=0.8`, `CONFIRM_KILL_MAX_SEC=0.65`.
- **KillConfirmer**: snowflake ROI `x∈[0, 0.13w], y∈[0.775h, 0.855h]` (icon `x < 0.044w`, `>= max(20, 0.00010·W·H)` cyan px; outlined white-on-black digits XOR `>= 0.18` confirmed over 2 non-shrinking frames); white flash jump `>= 0.25` in `3×` bbox (min half-size `0.13h`); purple orb `>= max(12, 20·(W·H)/(1906·984))` px in `2×` bbox (min half-size `0.135h`, player center masked); red tint freeze when border `mean(R-B) >= 15.0` (+ `0.75 s` settle).

### Video replay timeline (`manual_kill_reference.mp4`, stride=3)
```text
t= 0.00s | APPROACH     | #1(771,468) d=0.19          | Move(A,245ms,approach)
t= 0.20s | CONFIRM_KILL | #1(771,468) d=0.19          | Hold(confirm_kill)
t= 0.50s | LOOT_PAUSE   | -                           | Hold(kill_confirmed)               | KILL#1(flash+orb, ttk=0.4s)
t= 0.90s | APPROACH     | #2(1232,362) d=0.31         | Move(W+D,350ms,approach)
t= 1.60s | APPROACH     | #3(917,314) d=0.17          | Move(W,230ms,approach)
t= 2.00s | APPROACH     | #3(886,324) d=0.17          | Move(W+A,230ms,approach)
t= 2.40s | APPROACH     | #3(890,374) d=0.13 hp=0.70  | Move(W+A,168ms,approach)
t= 2.90s | ENGAGE       | #3(901,387) d=0.11 hp=0.98  | Hold(enter_engage) + Aim(901,387)
t= 3.00s..4.30s | ENGAGE| #3(901..905) d=0.09..0.11   | Hold(engage)
t= 4.40s | ENGAGE       | #3(903,381) d=0.11 hp=0.27  | Move(W+A,120ms,micro_adjust)
t= 4.50s..5.90s | ENGAGE| #3(902..911) d=0.08..0.10   | Hold(engage)
t= 6.00s | LOOT_PAUSE   | -                           | Hold(kill_confirmed)               | KILL#2(flash+vanished, ttk=4.4s)
t= 6.80s..7.20s | APPROACH | #5(991..974) d=0.22..0.25| Move(W,350ms,approach)
t= 7.30s..8.30s | ENGAGE| #6(1002..972) d=0.08..0.12  | Hold(engage) / 1x micro_adjust
t= 8.40s..8.70s | ENGAGE| #6(972..964) d=0.07..0.09   | Hold(engage_red_tint)
t= 8.80s..9.40s | ENGAGE| #6(964..966) d=0.07         | Hold(engage)
t= 9.50s..9.70s | CONFIRM_KILL | #6(966,412) d=0.07   | Hold(confirm_kill)
t= 9.80s | LOOT_PAUSE   | -                           | Hold(kill_confirmed)               | KILL#3(flash+orb, ttk=2.5s)
t=11.10s..12.10s | SEARCH | -                         | Rotate/Zoom/Roam (no ice phantoms)
t=12.20s | APPROACH     | #8(1493,971) d=0.74         | Rotate(right,180ms,center_target)
t=12.50s | APPROACH     | #9(1293,279) d=0.40 hp=0.85 | Move(W+D,350ms,approach)
```
- **Kills**: `0.50 s`, `6.00 s`, `9.80 s` vs expected `0.5 / 6.0 / 9.5 s` (±0.8 s), **0 false kills**.

### Verification & performance
- `.\.venv\Scripts\python -m pytest tests -q`: **49 passed** (15 hunt tests + 34 no-go tests) in 12.1 s.
- `py_compile` for `core/*.py`, `farm_view.py`, `main.py`: passed.
- Performance at `1906×984` (20-frame benchmark):
  - `MonsterAppearanceDetector.detect`: **avg 10.35 ms** (min 7.60 ms, max 14.97 ms) — within ≤ 15 ms budget.
  - `Detector + HuntStateMachine.step`: **avg 13.88 ms** (max 19.99 ms); full `ObstacleMap.build + Detector + HuntStep`: **avg 22.34 ms** (max 29.57 ms) — within ≤ 30 ms budget.
- Visually inspected debug overlays in `tests/out/hunt/` for `static_monsters_4_marked.jpg` (4/4 golems boxed, 0 false positives) and all 13 `frames/*.jpg` (boxes cleanly on golems; none on player, HUD, ice floor, fence, or crystals).

### Known limitations & live tuning notes
- **Biome palette**: `MonsterAppearanceDetector` is tuned for pale icy-rock golems in the snow/ice biome; other biomes with different monster palettes (e.g. lava/forest/desert) will rely on secondary motion candidates unless additional reference screenshots are captured to add biome color profiles.
- **Live tuning parameters**:
  - `ENGAGE_RADIUS` (`0.11` default, UI "Engage distance"): increase slightly (`0.13–0.15`) for long-reach weapons or decrease (`0.08–0.09`) for short melee weapons / zoomed-in cameras.
  - `APPROACH_MS_PER_UNIT` (`2200` in `core/hunt.py`): depends on player walk-speed stat; adjust if approach pulses consistently overshoot or undershoot.
  - **Snowflake counter ROI** (`x∈[0, 0.13w], y∈[0.775h, 0.855h]`): verified on ~16:9 / 1.94:1 desktop windows; ultra-wide or tall/narrow Roblox windows may shift Roblox's UI scaling slightly—if counter cues miss on unusual aspect ratios, check with `RMM_HUNT_DEBUG=1` (flash + orb + vanish cues still confirm kills independently).
  - **ObstacleMap on elevated slate paths**: in `static_monsters_4_marked.jpg`, monsters standing behind slate islands or directly next to glowing cyan crystals are filtered when `omap` path-blocking is enabled (by design to avoid obstacles/crystals), while monsters on open snow/ice are prioritized.
