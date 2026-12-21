# Feature: Fast Server Hop Pipeline (Turbo Hop)

> Status: **Implemented & verified**
> Created: 2026-12-21  ·  Completed: 2026-12-21  ·  Previous feature (Hotkey Config) archived in [`tasks_done_hotkey_config.md`](tasks_done_hotkey_config.md)

---

## 1. Goal

Make **Server Hop** (via `F5` hotkey, per-row `⇄` button, and toolbar **Hop selected**) **5× to 15× faster** and stop wasting hops by bouncing back into servers you just left.

Today, pressing Hop takes **~3.5 s to 7.0 s** *before* the new `RobloxPlayerBeta.exe` process even begins launching, because every network call, TLS handshake, server probe, auth ticket request, and `taskkill.exe` process wait runs in one strict serial chain.

### Before vs. After Latency Budget (Single-Account Hop)

| Stage | Current Flow (Serial) | Fast Hop — Cold (1st Hop) | Fast Hop — Warm (2nd+ Hop) |
|---|---|---|---|
| **HTTP / TLS connections** | New `requests.Session` per call (4–8 fresh TLS handshakes: `~800–1500 ms` overhead) | Persistent keep-alive session pool per account/host | **`0 ms`** (warm TLS sockets reused) |
| **Public server list (`games.roblox.com`)** | Always fetches **3 pages serially** + `2 × 200 ms` sleeps (**`1500–2300 ms`**) | **Page 1 first** (`limit=100`, `0 ms` sleep: **`~350–500 ms`**); pages 2–3 lazy-fetched only if page 1 has no match | **`0 ms`** (25 s TTL server pool cache + background refill) |
| **Joinability probe (`gamejoin.roblox.com`)** | Up to 8 **serial** POSTs (**`500–2500 ms`**) | **Parallel wave of 3 probes** (runs *concurrently* with auth ticket!) | **`0 ms`** (pre-verified standby candidate ready) or **`~250 ms`** parallel wave |
| **Auth ticket (`auth.roblox.com`)** | Starts *after* server pick; always **2 serial POSTs** (403 CSRF + ticket: **`700–1100 ms`**) | Starts **immediately in parallel** with server pick; **cached `x-csrf-token` → 1 POST** (**`~200–300 ms`**) | **`~180–280 ms`** (1 POST on warm keep-alive socket) |
| **Close old `RobloxPlayerBeta.exe`** | Spawns `taskkill.exe` + `200 ms` poll + **`500 ms` hardcoded sleep** (**`750–1000 ms`**) | Direct Win32 `TerminateProcess` + `WaitForSingleObject`, **no `500 ms` sleep** (**`~15–40 ms`**) | **`~15–40 ms`** |
| **Spawn new `RobloxPlayerBeta.exe`** | `os.startfile()` shell dispatch + `250 ms` PID polling | Direct `RobloxPlayerBeta.exe <url>` spawn (`Popen`, instant PID; fallback to `os.startfile`) + `50 ms` window poll | **`~5 ms`** to spawn |
| **Total pre-launch delay** *(press Hop → new client starts)* | **`~3.5 s – 7.0 s`** | **`~0.45 s – 0.80 s`** *(~5–8× faster)* | **`~0.20 s – 0.35 s`** *(~10–15× faster)* |

---

## 2. Bottlenecks Found in Current Code

1. **No HTTP keep-alive or connection pooling (`roblox_api.py › _session`):**
   `_session(cookie)` builds a brand-new `requests.Session()` on every call (`get_public_servers`, every single `is_server_joinable` loop iteration, and `get_auth_ticket`), paying fresh DNS + TCP + TLS 1.3 handshakes 4–11 times per hop.
2. **Eager 3-page pagination + hardcoded sleeps (`roblox_api.py › get_public_servers`):**
   Always downloads 3 full pages (`300` servers) upfront with `time.sleep(0.2)` between pages before testing even a single server—even though Page 1 (`100` open servers) satisfies >98% of hops.
3. **Serial `gamejoin` probing (`roblox_api.py › pick_server`):**
   Loops `for srv in pool[:8]: is_server_joinable(...)` one at a time. If the first 2–3 servers lack `UdmuxEndpoints` or just filled up, 1.5–2.5 s is lost sequentially.
4. **Auth ticket waits for server lookup + always makes 2 POSTs (`ui.py › _launch_one`, `roblox_api.py › get_auth_ticket`):**
   `rbx-authentication-ticket` does **not** depend on `jobId`, yet `_launch_one` waits until `get_public_servers` and `pick_server` finish before requesting it. Inside `get_auth_ticket`, it always makes a dummy 403 POST to fetch `x-csrf-token` instead of caching the token per account.
5. **No server pool cache or background pre-verification:**
   Every hop starts completely cold and hits `games.roblox.com` again (increasing `429 Rate Limited` risk during rapid hopping).
6. **Bouncing back into recently left servers (`ui.py › _start_launch`):**
   `hard_exclude` only excludes `set(self.job_ids.values())` (the *current* server). On Hop #2 (especially in `Lowest Players` mode), the previous server from 10 seconds ago is no longer in `self.job_ids`, so the app frequently hops right back into the server you just left—wasting an entire hop.
7. **Slow `taskkill.exe` + `0.5 s` post-kill sleep + `os.startfile` (`launcher.py › close_client`, `launch`, `ui.py › _launch_one`):**
   Spawning `taskkill.exe /PID ... /T /F` costs ~150–250 ms, polls every `200 ms`, and then `_launch_one` sleeps an extra `500 ms` (`self._cancel.wait(0.5)`). Finally, `os.startfile` goes through Windows URL protocol dispatch and forces `wait_for_new_pid` to poll every `250 ms` to rediscover the child PID.

---

## 3. Detailed Fast Hop Flow

### 3.1 Current Serial Flow vs. New Parallel Fast Hop Flow

```mermaid
sequenceDiagram
    autonumber
    actor User as Player (in Roblox)
    participant UI as App / FastHopCoordinator
    participant Cache as ServerPoolCache (RAM)
    participant API as Roblox APIs (Keep-Alive Pool)
    participant Win32 as Win32 Process Launcher

    User->>UI: Press F5 (or click ⇄ Hop)
    UI->>UI: Show in-game HUD "⇄ Hopping Tongfu…" (0 ms)

    par Branch A: Auth Ticket (1 POST with cached CSRF)
        UI->>API: POST auth.roblox.com/v1/authentication-ticket
        Note right of API: On 403, refresh x-csrf-token & retry once
        API-->>UI: rbx-authentication-ticket (~180-280 ms)
    and Branch B: Target Server Selection
        UI->>Cache: Request next server (exclude visited_job_ids)
        alt Pre-verified standby server ready in Cache
            Cache-->>UI: Return pre-verified jobId immediately (0 ms!)
        else Cache hit (unverified list) or Cold fetch
            opt Cache miss / expired (>25 s)
                Cache->>API: GET /servers/Public?limit=100 (Page 1 only, 0 sleep)
                API-->>Cache: 100 candidate servers (~350 ms)
            end
            Cache->>API: Parallel probe top 3 candidates (POST gamejoin)
            API-->>Cache: First verified Udmux server (~250 ms)
            Cache-->>UI: Return verified jobId + player count
        end
    end

    UI->>Win32: Win32 TerminateProcess(old_pid) + WaitForSingleObject (no 0.5s sleep)
    Win32-->>UI: Old client sockets & process closed (~15-35 ms)

    UI->>Win32: Direct Popen([RobloxPlayerBeta.exe, launch_url]) (fallback: os.startfile)
    Win32-->>UI: Exact new PID immediately (~5 ms)

    par Post-Launch Background Tasks
        UI->>Cache: Record old & new jobId in visited_job_ids + pre-verify next standby server
    and Window Ready Tracker
        Win32->>UI: Poll 50 ms until new window visible -> update status & Farm target PID
    end
```

### 3.2 Visited-Server Anti-Bounce Ring Buffer Flow

```mermaid
flowchart LR
    A["Current Server (Job A)"] -- "Hop #1" --> H["Visited History (per Place ID, TTL 10 min, max 20): {Job A}"]
    H -- "Hard-excludes {Job A}" --> B["Joins Job B"]
    B -- "Hop #2" --> H2["Visited History: {Job A, Job B}"]
    H2 -- "Hard-excludes {Job A, Job B}" --> C["Joins Job C (never bounces back to Job A!)"]
    C -. "If small game has 0 unvisited servers left" .-> R["Fallback: keep current server excluded, relax oldest visited entries"]
```

### 3.3 Multi-Account Hop Improvements

1. **Elapsed-aware launch spacing:**
   Today, `i > 0` waits a full `LAUNCH_DELAY` (10 s) *after* `wait_for_new_pid` already spent 3–6 s waiting for account `i-1`'s window. Instead, measure `elapsed = now - last_launch_started_at` and only wait `max(1.5, LAUNCH_DELAY - elapsed)`, cutting multi-account hop queue times nearly in half without overlapping client startups.
2. **Parallel ticket prefetch for account `i+1`:**
   While waiting for spacing before account `i+1`, pre-pick its server and pre-fetch its auth ticket so it launches on the exact tick the spacing timer finishes.
3. **Preserve Farm target across hops:**
   If `FarmController` had `target_pid == old_pid` for the hopped account, automatically update `farm.set_target_pid(new_pid)` once the new client starts so pressing `F6` targets the new window right away.

---

## 4. Architecture & Module Changes

### 4.1 `roblox_api.py` — Connection Pool, CSRF Cache, Lazy Pagination & Parallel Probing
- **Session & CSRF manager (`_SessionPool`):**
  - Thread-safe per-cookie-hash `requests.Session` cache (plus a shared anonymous session) configured with `HTTPAdapter(pool_connections=8, pool_maxsize=16)` so TLS connections to `auth.roblox.com`, `games.roblox.com`, and `gamejoin.roblox.com` stay warm across hops.
  - Per-cookie-hash `_csrf_cache: dict[str, tuple[str, float]]` (TTL 10 min). `get_auth_ticket(cookie)`:
    - If a cached CSRF token exists, sends the ticket POST **directly in 1 round-trip**!
    - If Roblox responds `403` with a new `x-csrf-token` header, updates the cache and retries immediately (2 round-trips only on cold start or token rotation).
  - Dedicated fast timeouts for interactive hopping (`HOP_TIMEOUT = 6.0` s connect/read) so one stalled socket never hangs a hop for 15 s.
- **Lazy single-page-first server fetch (`get_public_servers_page` & `ServerPoolCache`):**
  - Add `get_public_servers_page(place_id, sort_order, cursor=None, cookie=None)` fetching 1 page (`limit=100`) with zero artificial sleep.
  - Keep `get_public_servers(..., max_pages=3)` backward-compatible (remove or reduce the 0.2 s sleep to 0.05 s only between pages when multiple pages are actually needed).
- **Parallel candidate joinability race (`probe_servers_parallel` & fast `pick_server`):**
  - Given candidate servers, probe **waves of 3** concurrently via `ThreadPoolExecutor(max_workers=3)`:
    - For `Random Server`: cancel/ignore remaining futures in the wave as soon as the **first** healthy server returns `True` (or collect wave results in ~250 ms).
    - For `Lowest Players`: evaluate the top-3 lowest-player servers in parallel and pick the lowest-player one among those returning `True` (preserving true lowest-player ordering while still running 3× faster!).
- **`ServerPoolCache` (in-memory per `(place_id, sort_order)`):**
  - Caches candidate server lists for `25 s` TTL + tracks `bad_ids` (confirmed dead/non-UDMUX servers, TTL `120 s`) + `visited_ids` (per-place ordered history of up to `20` servers visited in the last `10 min`).
  - **Standby pre-verifier (`prefetch_next_server`):**
    - After a hop (or client launch) completes, a lightweight daemon task pre-verifies **1 standby `jobId`** (valid for `20 s`) for the active `(place_id, mode)` and warms the account's TLS session + CSRF token.
    - When the user presses `F5` within the next 20 s, Branch B resolves in **0 ms** (or falls back to parallel wave probing if expired).

### 4.2 `launcher.py` — Fast Win32 Process Kill & Direct Executable Spawn
- **Fast Win32 `close_client(pid)`:**
  - Open `pid` with `PROCESS_TERMINATE | SYNCHRONIZE` (`0x0001 | 0x00100000`), terminate any child processes found via `_list_child_pids(pid)` from `CreateToolhelp32Snapshot` (zero `taskkill.exe` spawn!), call `TerminateProcess(hProc, 0)`, and wait on the kernel handle via `WaitForSingleObject(hProc, 2000)` (returns the instant Windows finishes tearing down the process and its sockets—typically `5–25 ms`).
  - Keep `taskkill` only as a rare fallback if `OpenProcess` fails with `ERROR_ACCESS_DENIED`.
- **Direct executable `launch(...) -> int | None`:**
  - Add `get_roblox_player_exe() -> Path | None` reading `HKEY_CLASSES_ROOT\roblox-player\shell\open\command` (cached with existence check; re-queried if Roblox updates its version folder).
  - If the registry command points directly to an existing `RobloxPlayerBeta.exe` (standard on Windows Roblox installations), spawn via `subprocess.Popen([str(exe_path), url], close_fds=True)` and return `proc.pid` immediately!
  - If the registry points to a non-`RobloxPlayerBeta.exe` bootstrapper or `Popen` fails, fall back seamlessly to `os.startfile(url)` returning `None`.
- **Fast `wait_for_new_pid(before, hinted_pid=None)`:**
  - Poll at `0.05 s` (50 ms) intervals during the first 3 seconds (instead of `250 ms`).
  - When `hinted_pid` is provided and alive (from direct `Popen`), return `hinted_pid` as soon as it owns a visible window *or* after `0.6 s` of confirmed survival (and keep updating if a bootstrapper swaps PIDs later).

### 4.3 `ui.py` & `core/hotkey_registry.py` — Parallel `_launch_one`, Anti-Bounce History & Snappy UX
- **Parallelize `get_auth_ticket` + `pick_server` for single/first account hop:**
  - In `_launch_worker` / `_launch_one`, submit `get_auth_ticket(acc.cookie)` on a worker future **at the exact same time** `pick_server(...)` runs, instead of waiting for `pick_server` to finish first.
- **Remove the artificial `0.5 s` post-close delay (`self._cancel.wait(0.5)`):**
  - Once `launcher.close_client(old_pid)` confirms kernel termination (`WaitForSingleObject`), spawn the new client immediately.
- **Integrate `visited_job_ids` history:**
  - Record every `job_id` an account launches into or hops out of in `ServerPoolCache.mark_visited(place_id, job_id)`.
  - Pass `visited_ids` into `pick_server` (hard-exclude current `self.job_ids.values()`, and exclude `visited_ids` with automatic oldest-first relaxation if a tiny game only has 1–2 active servers total).
- **Lower default Hop/Rejoin hotkey cooldown (`10 s` → `4 s`, min clamp `2 s`):**
  - Players often recognize a bad server within 2–3 seconds of loading in; a `4 s` default cooldown (clamped `2.0–60.0 s`) prevents accidental double-fires while allowing rapid server hunting.
- **Background prefetch trigger:**
  - Trigger `prefetch_next_server(place_id, mode, cookie)` 2 seconds after a client reaches `RUNNING` (and when switching Server Mode on the top bar while clients are running) so the next hop is already warm.
- **In-game HUD timing & target PID handoff:**
  - Update the in-game HUD and Activity log with hop prep timing (e.g. `Picked server 3571b931 & auth ticket in 290 ms`) so speedups are transparent and verifiable.
  - Preserve `farm.get_target_pid()`: if Farm targeted `old_pid`, update it to `new_pid` when `"started"` arrives.

---

## 5. Tasks

### Phase 1: HTTP Keep-Alive Pool & 1-Round-Trip Auth Tickets (`roblox_api.py`)
- [x] **T1.** Implement thread-safe `_SessionPool` (`requests.Session` with `HTTPAdapter(pool_connections=8, pool_maxsize=16)`) keyed by cookie SHA-256 digest (never storing raw cookies as dict keys) plus a shared anonymous session.
- [x] **T2.** Implement per-cookie `_csrf_cache` (10-minute TTL) in `get_auth_ticket(cookie)`: try cached `X-CSRF-TOKEN` in **1 POST** first; on HTTP `403` with a new `x-csrf-token` header, update cache and retry once; add `warm_auth_session(cookie)` helper to pre-warm TLS + CSRF in the background.
- [x] **T3.** Add `get_public_servers_page(place_id, sort_order, cursor=None, cookie=None)` (single page `limit=100`, zero sleep, `HOP_TIMEOUT = 6.0 s`) and update `get_public_servers` to use `_SessionPool`.

### Phase 2: Parallel `gamejoin` Probing, Server Pool Cache & Anti-Bounce History (`roblox_api.py`)
- [x] **T4.** Implement `probe_servers_parallel(place_id, candidates, cookie, *, mode, max_workers=3)` probing up to 3 candidates concurrently per wave:
  - `Random Server`: return the first verified `UdmuxEndpoints` candidate immediately.
  - `Lowest Players`: probe top-3 lowest-player candidates in parallel and return the lowest-player verified one (falling back to wave 2 only if all 3 fail).
- [x] **T5.** Implement `ServerPoolCache` with:
  - `25 s` TTL server list cache per `(place_id, sort_order)` + lazy page-2/3 expansion only when page 1 has 0 non-excluded candidates.
  - `bad_ids` cache (`120 s` TTL) so dead/non-UDMUX servers are never re-probed across consecutive hops.
  - `visited_ids` per-place ring buffer (max `20` servers, `10 min` TTL) so consecutive hops never bounce back into servers you just left (relaxing oldest visited entries only if no unvisited server exists; never relaxing currently occupied `hard_exclude` servers).
- [x] **T6.** Add `prefetch_next_server(place_id, mode, cookie, hard_exclude)` and `consume_prefetched_server(...)` (`20 s` standby TTL) for near-zero-latency warm hops.

### Phase 3: Fast Win32 Process Kill & Direct Client Spawn (`launcher.py`)
- [x] **T7.** Replace `taskkill.exe` on the hot path in `close_client(pid)`: enumerate child PIDs via existing Toolhelp32 snapshot (`th32ParentProcessID`), terminate via Win32 `OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE)` + `TerminateProcess` + `WaitForSingleObject(..., 2000)` (`~15 ms`, zero `200 ms` polling sleep), keeping `taskkill` only as an access-denied fallback.
- [x] **T8.** Add `get_roblox_player_exe() -> Path | None` (resolving `HKEY_CLASSES_ROOT\roblox-player\shell\open\command`) and update `launch(...) -> int | None` to spawn `RobloxPlayerBeta.exe <url>` directly via `subprocess.Popen` (returning exact `pid` immediately, with automatic fallback to `os.startfile` if registry points to a different launcher).
- [x] **T9.** Speed up `wait_for_new_pid(before, hinted_pid=None)` with `50 ms` fast polling and early return when `hinted_pid` is alive and owns a visible window (or survives `0.6 s`).

### Phase 4: Parallel Hop Coordinator & Multi-Account Spacing (`ui.py`, `core/hotkey_registry.py`)
- [x] **T10.** Refactor `_launch_worker` & `_launch_one` so **auth ticket fetch** and **server pick** run **concurrently** (`ThreadPoolExecutor`) instead of back-to-back, and remove the artificial `self._cancel.wait(0.5)` post-close delay.
- [x] **T11.** Wire `ServerPoolCache` visited-server tracking into `"started"` / `_start_launch` / `_hotkey_hop`, and trigger background `prefetch_next_server` + `warm_auth_session` after client startup and when changing Server Mode while clients are running.
- [x] **T12.** Improve multi-account launch/hop queue spacing to subtract time already elapsed during `wait_for_new_pid` (`max(1.5, LAUNCH_DELAY - elapsed)`) and prefetch account `i+1`'s ticket + server during the wait window.
- [x] **T13.** Lower default `hop_server` / `rejoin` hotkey cooldown from `10.0 s` to `4.0 s` (clamped `2.0–60.0 s` in `core/hotkey_registry.py`), preserve `farm.set_target_pid(new_pid)` across hops, and log hop preparation latency (`ms`) in Activity.

### Phase 5: Tests, Benchmarks & Documentation
- [x] **T14.** Add `tests/test_fast_hop.py`:
  - CSRF cache: 1st `get_auth_ticket` uses 2 POSTs, 2nd uses **1 POST**, expired/403 token rotates and succeeds in 2 POSTs.
  - Parallel `gamejoin` probe: picks healthy `UdmuxEndpoints` server in 1 parallel wave even if candidate #1 is dead; preserves lowest-player order in `Lowest Players` mode; records `bad_ids`.
  - `ServerPoolCache` + `visited_ids` anti-bounce: 5 consecutive hops never repeat a visited server; tiny 2-server pool relaxes oldest visited entry while still excluding current server.
  - Standby prefetch: `consume_prefetched_server` returns pre-verified server in 0 API calls when fresh and ignores it if expired or in `hard_exclude`.
  - Fast `close_client` & direct `launch` fallback behavior (mocked Win32 / `Popen` / `os.startfile`).
  - Parallel ticket + server pick wall-clock test verifying total time ≈ `max(t_ticket, t_pick)` instead of `t_ticket + t_pick`.
- [x] **T15.** Run full `pytest -q` suite + UI smoke test verifying single-account hop, multi-account hop, hotkey cooldown clamping, and Farm target PID preservation.
- [x] **T16.** Update `README.md` documenting the Fast Server Hop architecture (connection pooling, parallel probing, anti-bounce visited history, and background prefetch).

---

## 6. Safety & Edge Cases

| Risk / Edge Case | How Fast Hop Handles It |
|---|---|
| **Error 264 ("Same account launched from different device")** | `launch()` still runs strictly **after** `TerminateProcess` + `WaitForSingleObject` confirms the old process has exited and the OS kernel has closed its game sockets—we only remove the redundant `500 ms` extra sleep and `taskkill.exe` overhead. |
| **Error 279 (dead / non-UDMUX server)** | Every hopped server is still verified via `gamejoin` (`status == 2` + `UdmuxEndpoints`)—just probed 3-wide in parallel or pre-verified in the background within the last 20 s. |
| **Roblox HTTP 429 Rate Limit** | Caching Page 1 for 25 s + lazy pagination cuts `/servers/Public` calls by **3×–10×**; background prefetch is throttled (at most 1 prefetch per 20 s, skipped on 429). |
| **Standby server fills up before user hops** | Standby TTL is kept short (`20 s`) and requires `free_slots >= 2` when available so 1 player joining in the meantime does not fill the server. |
| **Roblox updates client folder while app is open** | `get_roblox_player_exe()` checks `exe_path.exists()` before every `Popen`; if missing (Roblox updated to a new `version-xxxx` folder), it re-reads the Registry and falls back to `os.startfile` cleanly. |
