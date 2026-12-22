# Feature: Christmas UI Theme ("Holiday" Skin)

> Status: **Implemented & verified**
> Created: 2026-12-22  ·  Completed: 2026-12-22  ·  Previous feature (Hybrid In-App Updater) archived in [`tasks_done_updater.md`](tasks_done_updater.md)
> Visual reference: [`design/christmas_reference.jpg`](design/christmas_reference.jpg)

![Christmas reference](design/christmas_reference.jpg)

---

## 1. Goal

Add a selectable **Christmas** theme that makes the whole app look like the reference screenshot: a deep evergreen dark UI with a pine garland and lights along the top, snow caps on cards and main buttons, holly sprigs, a candy-cane progress bar, Santa hats on avatars, and festive red / gold / green accents. **No layout or behavior changes.**

| Requirement | Approach |
|---|---|
| Looks like the screenshot | New evergreen color tokens + Pillow-drawn decorations (garland, snow caps, holly, Santa hat, candy-cane bar, sleigh, gift, snowflake) |
| Opt-in, easy to turn off | **Settings → Appearance** gets a third option: `Light` · `Dark` · `Christmas` |
| No new binary dependencies | All decorations drawn with **Pillow** at runtime (or small `.png` files in `assets/xmas/`) → ships as a **hot-patch** (no `.exe` rebuild) |
| Same layout & features | Only colors, images, and overlay decorations change; widget tree, grid, and callbacks stay the same |
| Good performance | Decorations rendered once, cached by `(name, size, scale)`, reused; no animations that redraw every frame (except optional light twinkle at ≤ 2 fps) |

---

## 2. Visual Spec (from the screenshot)

### 2.1 Color Tokens (Christmas mode, dark-based)

| Token | Current dark | Christmas value | Used for |
|---|---|---|---|
| `BG` | `#0F1115` | `#0E1A16` | Main content background (deep pine) |
| `SIDE` | `#14171C` | `#0C1613` | Sidebar background |
| `CARD` | `#1A1D23` | `#13241E` | Cards (command bar, table, sidebar cards) |
| `CARD_2` | `#22262E` | `#1A2E27` | Inputs, segmented bg, row action buttons |
| `HOVER` | `#262B35` | `#21392F` | Row / button hover |
| `BORDER` | `#2A2F38` | `#2B4A3E` | Card & input borders (frosty green) |
| `TEXT` | `#E8EAED` | `#F1F5F2` | Main text (snow white) |
| `TEXT_DIM` | `#9AA0A8` | `#9FB5AA` | Secondary text (sage) |
| `XMAS_RED` | — | `#C8312F` (hover `#A82725`) | Active nav item, **Hop selected**, **Add account** |
| `XMAS_GOLD` | — | `#F2B33D` (hover `#D99A22`) | Selected server-mode segment (`Lowest`), sparkles, lights |
| `XMAS_GREEN` | — | `#1F9D55` (hover `#178246`) | **Launch all**, Running chip, progress fill |
| `XMAS_ICE` | — | `#2C4A57` (hover `#355A69`) | **Rejoin** button, Idle chip bg |
| `XMAS_ICE_FG` | — | `#BFE3F2` | Idle chip text, snowflake icons |
| `SNOW` | — | `#F7FBFF` (shade `#D9E6EE`) | Snow caps, candy-cane white stripes |

Status chips (Christmas):

| Status | Background | Text | Border |
|---|---|---|---|
| `Running` | `#123A25` | `#4ADE80` | `#22C55E` (1 px, soft "glow" look) |
| `Idle` | `#1C3340` | `#BFE3F2` | `#3B6475` |
| `Launching` | `#3A2A10` | `#F2B33D` | `#F2B33D` |
| `Error` / `Cookie expired` | `#3A1515` | `#F87171` | `#C8312F` |

### 2.2 Decorations by Area

| # | Area | What to show (match screenshot) |
|---|---|---|
| D1 | **Top garland** | Pine garland with small round lights (warm white / gold / red / green) across the full top edge of the content area, just above the command bar. Hangs slightly over the card's top border. |
| D2 | **Sidebar brand** | `Multi Manager / Roblox` stays; the `v1.0.1` pill gets a **holly sprig** (2 leaves + 3 red berries) at its lower-right. |
| D3 | **Active nav item** | Red fill (`XMAS_RED`) with a **dashed white "candy-cane" border** (2 px, rounded 8). Count badge in white. Other nav items unchanged (sage text). |
| D4 | **Command bar card** | **Snow cap** on the top-right corner and a light frost on the bottom-left corner. Game icon, name (`Steal An Egg`), and meta line (`534k playing · 91% liked`) unchanged. |
| D5 | **Server mode segments** | `Auto` · `Random` · `Lowest` · `Same`; the selected one uses `XMAS_GOLD` with dark text and a small **red bow** sitting on top. |
| D6 | **Launch all button** | Green (`XMAS_GREEN`) split button with a **snow cap** on top, a **sleigh icon** on the left, and a gold **✨ sparkle** after the label. Chevron `▾` part keeps its snow cap too. |
| D7 | **Accounts toolbar** | Search box gets a frosty border and a **❄ snowflake** icon on the right. **Hop selected** = red, **Rejoin** = icy blue-slate, **Add account** = red with a **gift box/ribbon** on the left corner and a **snow cap** on the top-right. |
| D8 | **Accounts table card** | Frosted corners (light snow on top-left/top-right and bottom corners). Header row `Account · Server · Session · Status` in sage text. |
| D9 | **Avatars** | **Santa hat** overlay on the top-right of each round avatar. Optional variation: every 4th account gets a **holly wreath ring** instead (as in `Ryu`). Choose by hash of account id so it stays the same every launch. |
| D10 | **Status chips** | Per table in §2.1; Running chip has a green border "glow". |
| D11 | **Row action buttons** | Dark green squares (`CARD_2`) with colored icons: hop = purple, rejoin = cyan, close = red, launch ▶ = green, edit ✎ = gold, more `…` = white. |
| D12 | **Event timer card** (`All eggs reset`) | Snow cap on the top edge, **❄ snowflake** to the right of `in 3m 34s`, and a **candy-cane progress bar** (red/white diagonal stripes) instead of a solid blue bar. In the last 30 s keep the amber/gold urgency color for the text. |
| D13 | **Mutex card** | **Holly sprig** on the top-right corner, snow cap on the top edge. `Mutex held` green pill and green progress bar stay. |
| D14 | **Window title bar** | Keep the dark title bar; app icon gets a tiny Santa hat (optional, `icon_xmas.ico`). |

> [!NOTE]
> Farm, Join friends, Saved servers, Activity, and Settings views use the same tokens (cards, borders, buttons, chips) and get frosted card corners only, no extra decorations, so they stay clean and readable.

---

## 3. Technical Design

### 3.1 How Theme Switching Works Today
- `theme.py` defines module-level `(light, dark)` color tuples (`BG`, `CARD`, `BORDER`, …). CustomTkinter picks the right side from `ctk.set_appearance_mode()`.
- `ui.py › toggle_theme()` only switches Light ↔ Dark live. Widgets keep the tuple objects they were created with.
- `storage.theme` only accepts `"dark"` / `"light"` (`storage.py` L311-312).

### 3.2 Plan
1. **Skin layer on top of appearance mode.** Add `theme.CURRENT_SKIN: str = "default" | "christmas"`. Christmas uses `ctk` appearance mode `"dark"` and **overrides the dark side** of each token tuple before any widget is built:
   ```python
   # theme.py
   def apply_skin(skin: str) -> None:
       global CURRENT_SKIN, BG, SIDE, CARD, CARD_2, HOVER, BORDER, TEXT, TEXT_DIM, ...
       CURRENT_SKIN = "christmas" if skin == "christmas" else "default"
       if CURRENT_SKIN == "christmas":
           BG = (BG[0], "#0E1A16"); CARD = (CARD[0], "#13241E"); ...
   ```
   Must be called in `main.py` **before** `App(root, storage)` so every widget picks up the new tokens.
2. **Switching skin = restart.** Because tokens are bound at widget creation, choosing `Christmas` (or leaving it) saves the setting and shows a dialog: *"Restart to apply the Christmas theme?"* → **Restart now** reuses the clean-restart path already built for the updater (`farm.shutdown()` → `mutex.release()` → relaunch → `root.destroy()`). Light ↔ Dark keeps switching live as today.
3. **New module `theme_xmas.py`** (root level, hot-patchable) holds all Pillow decoration renderers and a small cache:
   - `make_garland(width, height=34) -> CTkImage`
   - `make_snow_cap(width, height=14, corner="tr"|"top"|"tl") -> CTkImage`
   - `make_holly(size=28) -> CTkImage`
   - `make_bow(size=16) -> CTkImage`
   - `make_gift(size=26) -> CTkImage`
   - `make_sleigh_icon(size=18, color) -> CTkImage`
   - `make_snowflake_icon(size=14, color) -> CTkImage`
   - `make_candy_cane_bar(width, height, fraction) -> CTkImage`
   - `decorate_avatar(img: PIL.Image, style="hat"|"wreath") -> PIL.Image` (applied inside `theme.make_avatar_image` when skin is Christmas)
   - `make_frost_corner(size=22, corner) -> CTkImage`
   - All renderers draw at 2× scale and downsample with LANCZOS (same approach as `make_avatar_image`), and cache by `(name, w, h, extra)`.
4. **Overlays without changing layout.** Decorations are `CTkLabel(image=..., fg_color="transparent")` placed with `.place(relx, rely, anchor, x, y)` on top of existing widgets, then `.lift()`. They must not catch clicks: bind `<Button-1>` on the overlay to forward to the widget underneath, or place them only on non-interactive edges.
5. **Candy-cane progress bar.** CTkProgressBar can't draw stripes, so in Christmas mode the event timer bar becomes a `CTkLabel` showing `make_candy_cane_bar(w, 6, fraction)`. Re-render only when the integer % changes (≤ 100 renders per cycle, cached by `(w, pct)`).
6. **Dashed active-nav border.** Draw a rounded dashed rectangle image (`make_dashed_pill(w, h)`) and place it behind/over the active nav button; move it in `_switch_nav()`. Redraw on resize via `<Configure>` with a debounce.
7. **Garland width.** Render to the content area width on `<Configure>` (debounced ~150 ms, rounded to 50 px steps to keep the cache small).
8. **Optional twinkle.** `after(600, ...)` swaps between 2 pre-rendered garland frames (lights on/off pattern). Off by default; setting `xmas_twinkle: bool = False`.
9. **Packaging.** Add `theme_xmas.py` to:
   - `scripts/build_patch.py › TOP_LEVEL_PY`
   - `RobloxMultiManager.spec › APP_TOP_FILES` and `APP_EXCLUDES`
   - `bootstrap.py › _clear_app_modules()` app roots
   If any `.png` assets are used, put them in `assets/xmas/` (already allowed: `.png`, `.ico`).

### 3.3 Settings UI Change

```
┌─ Appearance ─────────────────────────────────────────────────────────────┐
│ Switch between Light, Dark, and Christmas themes.   [ Light | Dark | 🎄 Christmas ] │
│ ☐ Twinkling lights (Christmas only)                                       │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## 4. Tasks

### Phase 1: Storage & Theme Tokens
- [x] **T1.** `storage.py`: add `skin: str = "default"` (`"default" | "christmas"`) and `xmas_twinkle: bool = False`; load/save in `accounts.json` with backward-compatible defaults (old files without `skin` load as `"default"`). Keep `theme` (`dark`/`light`) unchanged.
- [x] **T2.** `theme.py`: add `CURRENT_SKIN`, Christmas token values from §2.1 (`XMAS_RED`, `XMAS_GOLD`, `XMAS_GREEN`, `XMAS_ICE`, `XMAS_ICE_FG`, `SNOW`, plus Christmas chip tokens), and `apply_skin(skin)` which overrides the dark side of `BG`, `SIDE`, `CARD`, `CARD_2`, `HOVER`, `BORDER`, `TEXT`, `TEXT_DIM`, `TIME_TEXT`, `CHIP_*` tokens.
- [x] **T3.** `theme.py`: add helpers `is_xmas() -> bool` and `accent(role)` returning the right color for `"primary"`, `"danger"`, `"launch"`, `"rejoin"`, `"segment_selected"` so `ui.py` can ask for a role instead of hard-coding `theme.BLUE` / `theme.RED`.
- [x] **T4.** `main.py`: when `storage.skin == "christmas"`, call `theme.apply_skin("christmas")` and force appearance mode `"dark"` **before** creating `App(root, storage)`.

### Phase 2: Decoration Renderer (`theme_xmas.py`)
- [x] **T5.** Create `theme_xmas.py` with a shared cache and the renderers from §3.2 step 3 (garland with lights, snow caps for `top`/`tl`/`tr`, frost corners, holly, red bow, gift box, sleigh icon, snowflake icon, sparkle ✨, candy-cane bar, dashed pill border).
- [x] **T6.** Avatar decoration: `decorate_avatar(img, style)` draws a Santa hat (red cone + white fur band + pom-pom) on the top-right, tilted ~20°, slightly outside the circle (render the avatar on a 1.25× canvas so the hat isn't clipped), or a holly wreath ring. Hook into `theme.make_avatar_image()` when `is_xmas()`; pick style with deterministic MD5 hash (`digest[0] % 4 == 3 → wreath`).
- [x] **T7.** Add `make_icon` support for new icon names `sleigh`, `snowflake`, `gift`, `sparkle` (in `theme._render_vector_icon` or forwarded to `theme_xmas`).

### Phase 3: Apply to Main Window (`ui.py`)
- [x] **T8.** **Sidebar:** holly sprig on the version pill (D2); dashed candy-cane border + red fill on the active nav item, moved in `_switch_nav()` (D3).
- [x] **T9.** **Command bar:** garland across the top of the content area (D1), snow cap + frost corners on the command bar card (D4), gold selected segment with red bow following the current selection in `_on_server_mode_changed()` (D5), and the green **Launch all** split button with snow cap, sleigh icon, and ✨ (D6).
- [x] **T10.** **Accounts toolbar:** snowflake icon + frosty border on search (D7); recolor **Hop selected** (red), **Rejoin** (ice), **Add account** (red + gift + snow cap).
- [x] **T11.** **Accounts table & rows:** frosted card corners (D8); Christmas status chip colors + borders via `_status_chip_style()` (D10); row action button colors (D11).
- [x] **T12.** **Sidebar cards:** event timer card with snow cap, snowflake, and candy-cane progress label updated in `_tick_event_timer()` (D12); mutex card with holly + snow cap (D13).
- [x] **T13.** **Other views** (Farm, Join friends, Saved servers, Activity, Settings, dialogs, toasts, floating menus): make sure all of them use the theme tokens (no hard-coded `#0F1115`-style hex) so they turn evergreen automatically; add frosted corners to main cards only.

### Phase 4: Settings & Restart Flow
- [x] **T14.** Appearance card: change segmented control to `Light | Dark | Christmas` and add **Twinkling lights** checkbox (enabled only in Christmas).
- [x] **T15.** Selecting `Christmas` (or switching away from it) saves `storage.skin`, then asks *"Restart now to apply the theme?"* → reuse the updater's clean restart (`farm.shutdown()`, `mutex.release()`, relaunch, `root.destroy()`). `Later` keeps the current look until next launch. Light ↔ Dark inside the default skin keeps working live.
- [x] **T16.** Optional seasonal hint: between **Dec 1 – Jan 6**, if `skin == "default"`, show a one-time toast *"🎄 Christmas theme available in Settings → Appearance"* (remember with `xmas_hint_shown_year`).

### Phase 5: Packaging, Tests & Docs
- [x] **T17.** Add `theme_xmas.py` to `scripts/build_patch.py`, `RobloxMultiManager.spec` (`APP_TOP_FILES`, `APP_EXCLUDES`), and `bootstrap.py › _clear_app_modules()`. Confirm the patch zip stays small (note: includes existing `assets/logo.png` + `assets/icon.ico`; `theme_xmas.py` adds only ~5 KB compressed).
- [x] **T18.** Tests `tests/test_theme_xmas.py`:
  - `apply_skin("christmas")` changes the dark side of tokens; `apply_skin("default")` restores originals.
  - Every renderer returns an image of the requested size, works at sizes 12–1600 px, and returns the cached object on repeat calls.
  - `decorate_avatar` keeps a transparent background and does not crash on `None` / tiny images.
  - Candy-cane bar handles `fraction` 0.0, 0.5, 1.0 and out-of-range values.
  - Storage round-trip of `skin` / `xmas_twinkle` and loading an old `accounts.json` without them.
- [x] **T19.** Manual UI check against [`design/christmas_reference.jpg`](design/christmas_reference.jpg) with live screenshot verification across Accounts & Settings and all 6 navigation views; confirmed zero click-blocking overlays and verified default/Christmas switching.
- [x] **T20.** Update `README.md` (Features + Usage → Appearance) to mention the Christmas theme and how to turn it on/off.

---

## 5. Acceptance Criteria

- [x] With **Christmas** selected, the Accounts screen matches the reference screenshot: evergreen background, top garland with lights, red dashed active nav, gold `Lowest` segment with bow, green snow-capped **Launch all** with sleigh + sparkle, red **Hop selected** / **Add account** (gift + snow), ice **Rejoin**, Santa-hat avatars, green Running / ice Idle chips, candy-cane event timer bar, holly on the version pill and mutex card.
- [x] Every button, input, row, menu, and hotkey still works exactly as before.
- [x] Switching back to Light or Dark removes all decorations after restart.
- [x] No noticeable slowdown: startup time within +150 ms of the default skin; scrolling the account list stays smooth.
- [x] Ships as a hot-patch; no change to `requirements.txt` or `RUNTIME_VERSION`.

---

## 6. Risks & Notes

| Risk | Mitigation |
|---|---|
| Overlay labels block clicks | Put decorations only on card edges / corners; forward `<Button-1>` to the widget underneath; test every clickable area (T19). |
| Transparent PNG edges look jagged on dark green | Render at 2× and LANCZOS downscale; draw on a transparent canvas; use the `CARD` color for anti-alias edges when needed. |
| Garland redraw on resize is slow | Debounce `<Configure>` (150 ms), round width to 50 px steps, cache rendered frames. |
| Hard-coded colors left in `ui.py` / `farm_view.py` | Search for `#` hex strings and `theme.BLUE` / `theme.RED` usage on themed buttons; replace with `theme.accent(role)` (T3, T13). |
| DPI scaling makes decorations misaligned | Use `relx/rely` + small pixel offsets scaled by `ctk.ScalingTracker.get_widget_scaling()`; check 100/125/150 % (T19). |
