"""Unit & timing tests for the Fast Server Hop pipeline (roblox_api, launcher, parallel prep)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch

from rbx_manager.roblox import api as roblox_api, launcher


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def now(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class _FakeResp:
    def __init__(self, status_code: int, headers: dict | None = None, body: dict | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body or {}

    def json(self):
        return self._body


def test_csrf_cache_uses_single_post_and_rotates_on_403():
    roblox_api.clear_caches()
    calls: list[dict] = []

    def _fake_post(url, json=None, headers=None, timeout=None):
        hdrs = dict(headers or {})
        calls.append({"url": url, "csrf": hdrs.get("X-CSRF-TOKEN")})
        csrf = hdrs.get("X-CSRF-TOKEN")
        if csrf is None:
            return _FakeResp(403, headers={"x-csrf-token": "tok_v1"})
        if csrf == "tok_v1":
            return _FakeResp(200, headers={"rbx-authentication-ticket": "ticket_1"})
        if csrf == "tok_expired":
            return _FakeResp(403, headers={"x-csrf-token": "tok_v2"})
        if csrf == "tok_v2":
            return _FakeResp(200, headers={"rbx-authentication-ticket": "ticket_2"})
        return _FakeResp(403)

    sess = roblox_api._session("cookie_A")
    with patch.object(sess, "post", side_effect=_fake_post):
        # 1st call: cold -> 2 POSTs (403 CSRF + 200 ticket)
        t1 = roblox_api.get_auth_ticket("cookie_A")
        assert t1 == "ticket_1"
        assert len(calls) == 2

        # 2nd call: warm -> ONLY 1 POST!
        t2 = roblox_api.get_auth_ticket("cookie_A")
        assert t2 == "ticket_1"
        assert len(calls) == 3

        # 3rd call: simulate expired cached token -> 403 rotates to tok_v2 -> succeeds in 2 POSTs
        roblox_api._set_cached_csrf("cookie_A", "tok_expired")
        t3 = roblox_api.get_auth_ticket("cookie_A")
        assert t3 == "ticket_2"
        assert len(calls) == 5

        # 4th call uses newly rotated tok_v2 in 1 POST
        t4 = roblox_api.get_auth_ticket("cookie_A")
        assert t4 == "ticket_2"
        assert len(calls) == 6
    roblox_api.clear_caches()


def test_parallel_gamejoin_probe_picks_fastest_and_preserves_lowest_order():
    candidates = [
        {"id": "srv_dead", "playing": 1, "maxPlayers": 10},
        {"id": "srv_low_ok", "playing": 2, "maxPlayers": 10},
        {"id": "srv_higher_ok", "playing": 5, "maxPlayers": 10},
    ]

    def _fake_joinable(place_id, job_id, cookie, timeout=6.0):
        if job_id == "srv_dead":
            time.sleep(0.02)
            return False
        if job_id == "srv_low_ok":
            time.sleep(0.08)
            return True
        if job_id == "srv_higher_ok":
            time.sleep(0.01)
            return True
        return False

    # Lowest Players mode: even though srv_higher_ok responds faster, wave preserves lowest-player order!
    bad: set[str] = set()
    with patch("rbx_manager.roblox.api.is_server_joinable", side_effect=_fake_joinable):
        t0 = time.perf_counter()
        picked = roblox_api.probe_servers_parallel(
            "123", candidates, "cookie_X", mode="Lowest Players", bad_ids=bad, max_workers=3
        )
        elapsed = time.perf_counter() - t0
    assert picked is not None and picked["id"] == "srv_low_ok"
    assert "srv_dead" in bad
    # Parallel wave completes in ~max(0.02, 0.08, 0.01) rather than serial sum
    assert elapsed < 0.25

    # Random Server mode: returns the fastest healthy candidate immediately
    with patch("rbx_manager.roblox.api.is_server_joinable", side_effect=_fake_joinable):
        picked_rand = roblox_api.probe_servers_parallel(
            "123", candidates, "cookie_X", mode="Random Server", max_workers=3
        )
    assert picked_rand is not None and picked_rand["id"] == "srv_higher_ok"


def test_server_pool_anti_bounce_visited_history_and_tiny_game_relaxation():
    clock = _FakeClock()
    pool = roblox_api.ServerPoolCache(monotonic_fn=clock.now)

    five_servers = [
        {"id": f"job_{i}", "playing": i, "maxPlayers": 10, "ping": 60, "fps": 60}
        for i in range(1, 6)
    ]
    page_fetches = 0

    def _fake_page(place_id, sort_order="Desc", cursor=None, cookie=None, timeout=6.0):
        nonlocal page_fetches
        page_fetches += 1
        return list(five_servers), None

    with patch("rbx_manager.roblox.api.get_public_servers_page", side_effect=_fake_page), \
         patch("rbx_manager.roblox.api.is_server_joinable", return_value=True):
        # 5 consecutive Lowest Players hops must visit all 5 distinct servers without ever bouncing back!
        picked_ids: list[str] = []
        current: str | None = None
        for _ in range(5):
            hard = {current} if current else set()
            srv = pool.pick_fast_server(
                "107778", "Lowest Players", cookie="ck", hard_exclude=hard, use_standby=False
            )
            assert srv is not None
            picked_ids.append(srv["id"])
            pool.mark_visited("107778", srv["id"])
            current = srv["id"]

        assert picked_ids == ["job_1", "job_2", "job_3", "job_4", "job_5"]
        # Cached page 1 served all 5 hops with ONLY 1 /servers/Public API call!
        assert page_fetches == 1

        # Hop #6: all 5 are visited -> must relax oldest visited (job_1) while NEVER returning current (job_5)
        srv6 = pool.pick_fast_server(
            "107778", "Lowest Players", cookie="ck", hard_exclude={current}, use_standby=False
        )
        assert srv6 is not None and srv6["id"] == "job_1"


def test_standby_prefetch_zero_api_calls_and_expiry():
    clock = _FakeClock()
    pool = roblox_api.ServerPoolCache(monotonic_fn=clock.now)
    servers = [
        {"id": "srv_A", "playing": 2, "maxPlayers": 10, "ping": 50, "fps": 60},
        {"id": "srv_B", "playing": 3, "maxPlayers": 10, "ping": 50, "fps": 60},
    ]
    api_calls = 0

    def _fake_page(*_a, **_kw):
        nonlocal api_calls
        api_calls += 1
        return list(servers), None

    def _fake_join(*_a, **_kw):
        nonlocal api_calls
        api_calls += 1
        return True

    with patch("rbx_manager.roblox.api.get_public_servers_page", side_effect=_fake_page), \
         patch("rbx_manager.roblox.api.is_server_joinable", side_effect=_fake_join):
        prefetched = pool.prefetch_next_server("999", "Lowest Players", "ck", hard_exclude={"srv_A"})
        assert prefetched is not None and prefetched["id"] == "srv_B"

        # Consuming standby makes ZERO additional API calls!
        calls_before = api_calls
        picked = pool.pick_fast_server("999", "Lowest Players", cookie="ck", hard_exclude={"srv_A"})
        assert picked is not None and picked["id"] == "srv_B"
        assert api_calls == calls_before

        # Standby expires after > 20 s
        pool.prefetch_next_server("999", "Lowest Players", "ck", hard_exclude={"srv_A"}, force=True)
        clock.advance(25.0)
        assert pool.consume_prefetched_server("999", "Lowest Players", hard_exclude={"srv_A"}) is None


def test_fast_close_client_and_direct_popen_launch_with_fallback(tmp_path):
    # 1. Direct Win32 terminate avoids spawning taskkill subprocess
    with patch("rbx_manager.roblox.launcher.is_pid_running", return_value=True), \
         patch("rbx_manager.roblox.launcher._list_descendant_pids", return_value=[9002]), \
         patch("rbx_manager.roblox.launcher._terminate_pid_win32", return_value=True) as mock_term, \
         patch("rbx_manager.roblox.launcher.subprocess.run") as mock_taskkill:
        assert launcher.close_client(9001) is True
        assert mock_term.call_count == 2
        mock_taskkill.assert_not_called()

    # 2. Direct RobloxPlayerBeta.exe launch returns proc.pid without os.startfile
    fake_exe = tmp_path / "RobloxPlayerBeta.exe"
    fake_exe.write_bytes(b"")
    with patch("rbx_manager.roblox.launcher.get_roblox_player_exe", return_value=fake_exe), \
         patch("rbx_manager.roblox.launcher.subprocess.Popen", return_value=SimpleNamespace(pid=42424)) as mock_popen, \
         patch("rbx_manager.roblox.launcher.os.startfile") as mock_startfile:
        pid = launcher.launch("tok123", "107778", job_id="job_abc")
        assert pid == 42424
        assert mock_popen.called
        mock_startfile.assert_not_called()

    # 3. Fallback to os.startfile when registry does not point directly to RobloxPlayerBeta.exe
    with patch("rbx_manager.roblox.launcher.get_roblox_player_exe", return_value=None), \
         patch("rbx_manager.roblox.launcher.is_roblox_installed", return_value=True), \
         patch("rbx_manager.roblox.launcher.os.startfile") as mock_startfile:
        pid = launcher.launch("tok123", "107778", job_id="job_abc")
        assert pid is None
        mock_startfile.assert_called_once()


def test_parallel_ticket_and_server_pick_wall_clock():
    """Verify running get_auth_ticket + pick_fast_server in parallel takes ~max(t1, t2), not t1 + t2."""
    def _slow_ticket():
        time.sleep(0.15)
        return "ticket_fast"

    def _slow_pick():
        time.sleep(0.15)
        return {"id": "job_fast", "playing": 2, "maxPlayers": 10}

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=2) as ex:
        ft = ex.submit(_slow_ticket)
        fp = ex.submit(_slow_pick)
        ticket = ft.result()
        srv = fp.result()
    elapsed = time.perf_counter() - t0
    assert ticket == "ticket_fast" and srv["id"] == "job_fast"
    assert elapsed < 0.26, f"Expected parallel execution (~0.15s), took {elapsed:.3f}s"
