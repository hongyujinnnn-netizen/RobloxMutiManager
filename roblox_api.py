"""Minimal Roblox web API calls: CSRF token, auth ticket, authenticated user, public servers.

Includes thread-safe HTTP keep-alive connection pooling, per-account CSRF token caching,
parallel gamejoin probing, and an in-memory server pool cache with anti-bounce history.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import hashlib
import random
import threading
import time
import uuid
import requests
from requests.adapters import HTTPAdapter

AUTH_TICKET_URL = "https://auth.roblox.com/v1/authentication-ticket"
USER_URL = "https://users.roblox.com/v1/users/authenticated"
SERVERS_URL = "https://games.roblox.com/v1/games/{place_id}/servers/Public"
JOIN_INSTANCE_URL = "https://gamejoin.roblox.com/v1/join-game-instance"
UNIVERSE_URL = "https://apis.roblox.com/universes/v1/places/{place_id}/universe"
GAMES_INFO_URL = "https://games.roblox.com/v1/games"
GAME_VOTES_URL = "https://games.roblox.com/v1/games/votes"
GAME_ICON_URL = "https://thumbnails.roblox.com/v1/games/icons"
AVATAR_HEADSHOT_URL = "https://thumbnails.roblox.com/v1/users/avatar-headshot"
FRIENDS_URL = "https://friends.roblox.com/v1/users/{user_id}/friends"
PRESENCE_URL = "https://presence.roblox.com/v1/presence/users"
USERS_BATCH_URL = "https://users.roblox.com/v1/users"
TIMEOUT = 15
HOP_TIMEOUT = 6.0
MEDIA_TIMEOUT = 8
CSRF_TTL_SEC = 600.0
_MAX_POOLED_SESSIONS = 32


class RobloxApiError(Exception):
    pass


class InvalidCookieError(RobloxApiError):
    def __init__(self):
        super().__init__("Invalid or expired cookie (401). Re-add the account with a fresh .ROBLOSECURITY.")


class RateLimitedError(RobloxApiError):
    def __init__(self):
        super().__init__("Rate limited by Roblox (429). Wait a minute and try again.")


class NetworkError(RobloxApiError):
    pass


def _cookie_key(cookie: str) -> str:
    """Return a non-reversible SHA-256 cache key for a cookie string."""
    return hashlib.sha256(cookie.encode("utf-8")).hexdigest()


def _make_pooled_session(cookie: str | None = None) -> requests.Session:
    s = requests.Session()
    adapter = HTTPAdapter(pool_connections=8, pool_maxsize=16)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    if cookie:
        s.cookies.set(".ROBLOSECURITY", cookie, domain=".roblox.com")
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) RobloxMultiManager/1.0",
        "Referer": "https://www.roblox.com/",
        "Origin": "https://www.roblox.com",
    })
    return s


class _SessionPool:
    """Thread-safe persistent HTTP keep-alive session pool keyed by cookie digest."""

    def __init__(self, max_size: int = _MAX_POOLED_SESSIONS) -> None:
        self._lock = threading.Lock()
        self._max_size = max(4, int(max_size))
        self._sessions: dict[str, requests.Session] = {}
        self._anon: requests.Session | None = None

    def get(self, cookie: str | None = None) -> requests.Session:
        with self._lock:
            if not cookie:
                if self._anon is None:
                    self._anon = _make_pooled_session(None)
                return self._anon
            key = _cookie_key(cookie)
            sess = self._sessions.get(key)
            if sess is None:
                if len(self._sessions) >= self._max_size:
                    oldest_key = next(iter(self._sessions))
                    old_sess = self._sessions.pop(oldest_key, None)
                    if old_sess is not None:
                        try:
                            old_sess.close()
                        except Exception:
                            pass
                sess = _make_pooled_session(cookie)
                self._sessions[key] = sess
            return sess

    def clear(self) -> None:
        with self._lock:
            for s in self._sessions.values():
                try:
                    s.close()
                except Exception:
                    pass
            self._sessions.clear()
            if self._anon is not None:
                try:
                    self._anon.close()
                except Exception:
                    pass
                self._anon = None


_session_pool = _SessionPool()
_csrf_lock = threading.Lock()
_csrf_cache: dict[str, tuple[str, float]] = {}  # cookie_key -> (token, expires_at)


def _session(cookie: str | None = None) -> requests.Session:
    return _session_pool.get(cookie)


def _get_cached_csrf(cookie: str) -> str | None:
    key = _cookie_key(cookie)
    now = time.monotonic()
    with _csrf_lock:
        entry = _csrf_cache.get(key)
        if entry is not None and entry[1] > now:
            return entry[0]
        if entry is not None:
            _csrf_cache.pop(key, None)
    return None


def _set_cached_csrf(cookie: str, token: str, ttl: float = CSRF_TTL_SEC) -> None:
    key = _cookie_key(cookie)
    with _csrf_lock:
        _csrf_cache[key] = (token, time.monotonic() + ttl)


def _clear_cached_csrf(cookie: str | None = None) -> None:
    with _csrf_lock:
        if cookie is None:
            _csrf_cache.clear()
        else:
            _csrf_cache.pop(_cookie_key(cookie), None)


def _check(resp: requests.Response) -> None:
    if resp.status_code == 401:
        raise InvalidCookieError()
    if resp.status_code == 429:
        raise RateLimitedError()


def _post(s: requests.Session, url: str, *, timeout: float = TIMEOUT, **kw) -> requests.Response:
    try:
        # Roblox rejects body-less POSTs with 415, so always send an empty JSON object.
        return s.post(url, json={}, timeout=timeout, **kw)
    except requests.RequestException as e:
        raise NetworkError(f"Network error: {e.__class__.__name__}") from None


def get_csrf_token(s: requests.Session, *, timeout: float = TIMEOUT) -> str:
    # This first request is expected to fail with 403; Roblox returns the CSRF token in a header.
    resp = _post(s, AUTH_TICKET_URL, timeout=timeout)
    _check(resp)
    token = resp.headers.get("x-csrf-token")
    if not token:
        raise RobloxApiError(f"No x-csrf-token in response (HTTP {resp.status_code}).")
    return token


def get_auth_ticket(cookie: str, *, timeout: float = HOP_TIMEOUT) -> str:
    """Request a one-time rbx-authentication-ticket using cached CSRF when available (1 POST)."""
    s = _session(cookie)
    cached_token = _get_cached_csrf(cookie)

    if cached_token:
        resp = _post(s, AUTH_TICKET_URL, headers={"X-CSRF-TOKEN": cached_token}, timeout=timeout)
        if resp.status_code == 403:
            new_token = resp.headers.get("x-csrf-token")
            if new_token:
                _set_cached_csrf(cookie, new_token)
                resp = _post(s, AUTH_TICKET_URL, headers={"X-CSRF-TOKEN": new_token}, timeout=timeout)
            else:
                _clear_cached_csrf(cookie)
                new_token = get_csrf_token(s, timeout=timeout)
                _set_cached_csrf(cookie, new_token)
                resp = _post(s, AUTH_TICKET_URL, headers={"X-CSRF-TOKEN": new_token}, timeout=timeout)
    else:
        token = get_csrf_token(s, timeout=timeout)
        _set_cached_csrf(cookie, token)
        resp = _post(s, AUTH_TICKET_URL, headers={"X-CSRF-TOKEN": token}, timeout=timeout)

    _check(resp)
    # Refresh cached token if Roblox rotated it in the response headers
    rotated = resp.headers.get("x-csrf-token")
    if rotated:
        _set_cached_csrf(cookie, rotated)

    ticket = resp.headers.get("rbx-authentication-ticket")
    if not ticket:
        raise RobloxApiError(f"No rbx-authentication-ticket in response (HTTP {resp.status_code}).")
    return ticket


def warm_auth_session(cookie: str, *, timeout: float = HOP_TIMEOUT) -> bool:
    """Pre-warm TLS connection to auth.roblox.com and populate CSRF cache for 1-POST tickets."""
    if not cookie:
        return False
    if _get_cached_csrf(cookie) is not None:
        return True
    try:
        s = _session(cookie)
        token = get_csrf_token(s, timeout=timeout)
        _set_cached_csrf(cookie, token)
        return True
    except Exception:
        return False


def get_authenticated_user(cookie: str) -> dict:
    """Returns {'id': int, 'name': str, 'displayName': str} or raises."""
    s = _session(cookie)
    try:
        resp = s.get(USER_URL, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise NetworkError(f"Network error: {e.__class__.__name__}") from None
    _check(resp)
    if resp.status_code != 200:
        raise RobloxApiError(f"User check failed (HTTP {resp.status_code}).")
    return resp.json()


def get_public_servers_page(
    place_id: str,
    sort_order: str = "Desc",
    cursor: str | None = None,
    cookie: str | None = None,
    *,
    timeout: float = HOP_TIMEOUT,
) -> tuple[list[dict], str | None]:
    """Fetch one page (up to 100 open servers) of public servers with zero artificial sleep."""
    s = _session(cookie)
    url = SERVERS_URL.format(place_id=place_id)
    params: dict[str, object] = {"sortOrder": sort_order, "limit": 100, "excludeFullGames": "true"}
    if cursor:
        params["cursor"] = cursor
    try:
        resp = s.get(url, params=params, timeout=timeout)
    except requests.RequestException as e:
        raise NetworkError(f"Network error fetching servers: {e.__class__.__name__}") from None
    if resp.status_code == 429:
        raise RateLimitedError()
    if resp.status_code != 200:
        raise RobloxApiError(f"Could not fetch servers for place {place_id} (HTTP {resp.status_code}).")
    body = resp.json()
    raw = body.get("data") or []
    servers: list[dict] = []
    seen: set[str] = set()
    for srv in raw:
        sid = srv.get("id")
        if sid and sid not in seen and srv.get("playing", 0) < srv.get("maxPlayers", 1):
            seen.add(sid)
            servers.append(srv)
    next_cursor = body.get("nextPageCursor") or None
    return servers, next_cursor


def get_public_servers(
    place_id: str,
    sort_order: str = "Desc",
    cookie: str | None = None,
    max_pages: int = 3,
    *,
    timeout: float = TIMEOUT,
) -> list[dict]:
    """Fetches available non-full public servers for a place (up to `max_pages` pages)."""
    servers: list[dict] = []
    seen: set[str] = set()
    cursor: str | None = None

    for page in range(max(1, max_pages)):
        try:
            page_srvs, cursor = get_public_servers_page(
                place_id, sort_order=sort_order, cursor=cursor, cookie=cookie, timeout=timeout
            )
        except RobloxApiError:
            if page == 0:
                raise
            break
        for srv in page_srvs:
            sid = srv.get("id")
            if sid and sid not in seen:
                seen.add(sid)
                servers.append(srv)
        if not cursor:
            break
        if page + 1 < max_pages:
            time.sleep(0.05)
    return servers


def is_server_joinable(
    place_id: str,
    job_id: str,
    cookie: str | None,
    *,
    timeout: float = HOP_TIMEOUT,
) -> bool | None:
    """Verifies via gamejoin API that the server instance is active (status 2) and has UDMUX endpoints
    (servers without UdmuxEndpoints fail with Error Code 279 on modern Roblox clients).

    Returns:
      True  — verified joinable (or no cookie to check with)
      False — verified closed / unreachable / missing UdmuxEndpoints
      None  — indeterminate due to transient network/server error
    Raises RateLimitedError on HTTP 429 or InvalidCookieError on HTTP 401.
    """
    if not cookie:
        return True
    s = _session(cookie)
    try:
        resp = s.post(
            JOIN_INSTANCE_URL,
            json={"placeId": int(place_id), "gameId": job_id, "gameJoinAttemptId": str(uuid.uuid4())},
            headers={"User-Agent": "Roblox/WinInet"},
            timeout=timeout,
        )
        if resp.status_code == 429:
            raise RateLimitedError()
        if resp.status_code == 401:
            raise InvalidCookieError()
        if resp.status_code in (400, 404):
            return False
        if resp.status_code != 200:
            return None
        data = resp.json()
        js = data.get("joinScript") or {}
        return data.get("status") == 2 and bool(js.get("UdmuxEndpoints"))
    except RobloxApiError:
        raise
    except Exception:
        return None


def probe_servers_parallel(
    place_id: str,
    candidates: list[dict],
    cookie: str | None,
    *,
    mode: str = "Random Server",
    bad_ids: set[str] | None = None,
    max_workers: int = 3,
    max_candidates: int = 9,
    timeout: float = HOP_TIMEOUT,
) -> dict | None:
    """Probe candidate servers in parallel waves of `max_workers` for UDMUX joinability.

    - In 'Random Server' mode, returns the first server in the wave that verifies True.
    - In 'Lowest Players' mode, probes the top-N lowest-player servers in parallel and
      returns the lowest-player one among those that verify True.
    """
    if not candidates:
        return None
    if not cookie:
        return candidates[0]

    to_probe = candidates[: max(1, int(max_candidates))]
    wave_size = max(1, int(max_workers))
    preserve_order = mode == "Lowest Players"

    for start in range(0, len(to_probe), wave_size):
        wave = to_probe[start : start + wave_size]
        if len(wave) == 1:
            res = is_server_joinable(place_id, wave[0]["id"], cookie, timeout=timeout)
            if res is True:
                return wave[0]
            if res is False and bad_ids is not None:
                bad_ids.add(wave[0]["id"])
            continue

        pool_exec = ThreadPoolExecutor(max_workers=len(wave))
        fut_to_idx = {
            pool_exec.submit(is_server_joinable, place_id, srv["id"], cookie, timeout=timeout): idx
            for idx, srv in enumerate(wave)
        }
        try:
            if not preserve_order:
                first_err: RobloxApiError | None = None
                for fut in as_completed(fut_to_idx):
                    idx = fut_to_idx[fut]
                    srv = wave[idx]
                    try:
                        res = fut.result()
                    except RobloxApiError as exc:
                        if first_err is None:
                            first_err = exc
                        continue
                    if res is True:
                        pool_exec.shutdown(wait=False, cancel_futures=True)
                        return srv
                    if res is False and bad_ids is not None:
                        bad_ids.add(srv["id"])
                if first_err is not None:
                    raise first_err
            else:
                results: dict[int, bool | None] = {}
                first_err = None
                for fut in as_completed(fut_to_idx):
                    idx = fut_to_idx[fut]
                    try:
                        results[idx] = fut.result()
                    except RobloxApiError as exc:
                        if first_err is None:
                            first_err = exc
                        results[idx] = None
                for idx, srv in enumerate(wave):
                    res = results.get(idx)
                    if res is False and bad_ids is not None:
                        bad_ids.add(srv["id"])
                for idx, srv in enumerate(wave):
                    if results.get(idx) is True:
                        return srv
                if first_err is not None:
                    raise first_err
        finally:
            pool_exec.shutdown(wait=False, cancel_futures=True)
    return None


def _rank_candidates(candidates: list[dict], mode: str) -> list[dict]:
    healthy = [s for s in candidates if s.get("ping", 100) <= 350 and s.get("fps", 60) >= 45]
    pool = list(healthy if healthy else candidates)
    if mode == "Lowest Players":
        pool.sort(key=lambda s: (s.get("playing", 0), s.get("ping", 999)))
    else:
        random.shuffle(pool)
    return pool


def pick_server(
    place_id: str,
    mode: str = "Random Server",
    exclude_ids: set[str] | None = None,
    hard_exclude: set[str] | None = None,
    min_free_slots: int = 1,
    cookie: str | None = None,
    servers: list[dict] | None = None,
    bad_ids: set[str] | None = None,
) -> dict | None:
    """Picks a healthy, reachable server dict {'id', 'playing', 'maxPlayers'} matching `mode`.

    - `hard_exclude` is never relaxed (e.g., servers being hopped away from or confirmed-dead servers).
    - `exclude_ids` is a soft preference (e.g., servers already assigned to other accounts in this batch)
      and may be relaxed if no other candidate exists.
    - If `bad_ids` is passed, any server confirmed unjoinable (not transient errors) is added to it.
    - Caller's `exclude_ids` and `hard_exclude` sets are never mutated.
    """
    hard = set(hard_exclude) if hard_exclude else set()
    soft = set(exclude_ids) if exclude_ids else set()
    all_excluded = hard | soft

    sort_order = "Asc" if mode == "Lowest Players" else "Desc"
    if servers is None:
        servers, _ = get_public_servers_page(place_id, sort_order=sort_order, cookie=cookie)
    candidates = [
        s for s in servers
        if s["id"] not in all_excluded and (s.get("maxPlayers", 1) - s.get("playing", 0)) >= min_free_slots
    ]
    if not candidates and soft:
        candidates = [
            s for s in servers
            if s["id"] not in hard and (s.get("maxPlayers", 1) - s.get("playing", 0)) >= min_free_slots
        ]
    if not candidates:
        return None

    ranked = _rank_candidates(candidates, mode)
    return probe_servers_parallel(
        place_id,
        ranked,
        cookie,
        mode=mode,
        bad_ids=bad_ids,
        max_workers=3,
        max_candidates=9,
    )


@dataclass
class _PoolEntry:
    servers: list[dict]
    next_cursor: str | None
    fetched_at: float
    pages_fetched: int


@dataclass
class _StandbyEntry:
    server: dict
    verified_at: float


class ServerPoolCache:
    """In-memory fast server pool with TTL caching, anti-bounce history, and standby pre-verification."""

    POOL_TTL_SEC: float = 25.0
    STANDBY_TTL_SEC: float = 20.0
    BAD_ID_TTL_SEC: float = 120.0
    VISITED_TTL_SEC: float = 600.0
    VISITED_MAX: int = 20
    PREFETCH_COOLDOWN_SEC: float = 15.0
    RATE_LIMIT_BACKOFF_SEC: float = 60.0

    def __init__(self, monotonic_fn=time.monotonic) -> None:
        self._mono = monotonic_fn
        self._lock = threading.Lock()
        self._pools: dict[tuple[str, str], _PoolEntry] = {}
        self._bad_ids: dict[str, float] = {}
        self._visited: dict[str, list[tuple[str, float]]] = {}
        self._standby: dict[tuple[str, str], _StandbyEntry] = {}
        self._last_prefetch_at: dict[tuple[str, str], float] = {}
        self._rate_limited_until: float = 0.0

    def clear(self) -> None:
        with self._lock:
            self._pools.clear()
            self._bad_ids.clear()
            self._visited.clear()
            self._standby.clear()
            self._last_prefetch_at.clear()
            self._rate_limited_until = 0.0

    def mark_visited(self, place_id: str, job_id: str | None) -> None:
        if not place_id or not job_id:
            return
        now = self._mono()
        with self._lock:
            hist = [
                (jid, ts)
                for jid, ts in self._visited.get(place_id, [])
                if (now - ts) <= self.VISITED_TTL_SEC and jid != job_id
            ]
            hist.append((job_id, now))
            if len(hist) > self.VISITED_MAX:
                hist = hist[-self.VISITED_MAX :]
            self._visited[place_id] = hist
            # Drop any standby pointing to a server we just visited
            for k in list(self._standby.keys()):
                if k[0] == place_id and self._standby[k].server.get("id") == job_id:
                    self._standby.pop(k, None)

    def get_visited(self, place_id: str) -> list[str]:
        now = self._mono()
        with self._lock:
            hist = [
                (jid, ts)
                for jid, ts in self._visited.get(place_id, [])
                if (now - ts) <= self.VISITED_TTL_SEC
            ]
            self._visited[place_id] = hist
            return [jid for jid, _ in hist]

    def mark_bad(self, job_id: str | None) -> None:
        if not job_id:
            return
        now = self._mono()
        with self._lock:
            self._bad_ids[job_id] = now
            for k in list(self._standby.keys()):
                if self._standby[k].server.get("id") == job_id:
                    self._standby.pop(k, None)

    def get_bad_ids(self) -> set[str]:
        now = self._mono()
        with self._lock:
            expired = [jid for jid, ts in self._bad_ids.items() if (now - ts) > self.BAD_ID_TTL_SEC]
            for jid in expired:
                self._bad_ids.pop(jid, None)
            return set(self._bad_ids.keys())

    def consume_prefetched_server(
        self,
        place_id: str,
        mode: str,
        *,
        hard_exclude: set[str] | None = None,
        soft_exclude: set[str] | None = None,
        min_free_slots: int = 1,
    ) -> dict | None:
        """Consume a fresh pre-verified standby server (0 ms) if it satisfies all exclusions."""
        now = self._mono()
        hard = set(hard_exclude) if hard_exclude else set()
        soft = set(soft_exclude) if soft_exclude else set()
        visited = set(self.get_visited(place_id))
        bad = self.get_bad_ids()
        blocked = hard | soft | visited | bad

        with self._lock:
            key = (place_id, mode)
            entry = self._standby.get(key)
            if entry is None:
                return None
            if (now - entry.verified_at) > self.STANDBY_TTL_SEC:
                self._standby.pop(key, None)
                return None
            srv = entry.server
            sid = srv.get("id")
            free = srv.get("maxPlayers", 1) - srv.get("playing", 0)
            if not sid or sid in blocked or free < min_free_slots:
                self._standby.pop(key, None)
                return None
            self._standby.pop(key, None)
            return dict(srv)

    def _get_or_fetch_pool(
        self,
        place_id: str,
        sort_order: str,
        cookie: str | None,
        *,
        expand_next_page: bool = False,
    ) -> tuple[list[dict], bool]:
        """Return (servers_copy, has_more_pages). Fetches page 1 on cold/expired cache,
        or lazily expands to pages 2-3 only when requested."""
        now = self._mono()
        key = (place_id, sort_order)

        with self._lock:
            entry = self._pools.get(key)
            if entry is not None and (now - entry.fetched_at) <= self.POOL_TTL_SEC:
                if not expand_next_page:
                    return list(entry.servers), bool(entry.next_cursor and entry.pages_fetched < 3)
                if not entry.next_cursor or entry.pages_fetched >= 3:
                    return list(entry.servers), False
                cursor_to_fetch = entry.next_cursor
                base_servers = list(entry.servers)
                pages_so_far = entry.pages_fetched
            else:
                cursor_to_fetch = None
                base_servers = []
                pages_so_far = 0

        new_srvs, next_cursor = get_public_servers_page(
            place_id, sort_order=sort_order, cursor=cursor_to_fetch, cookie=cookie, timeout=HOP_TIMEOUT
        )
        merged = list(base_servers)
        seen = {s["id"] for s in merged if s.get("id")}
        for s in new_srvs:
            sid = s.get("id")
            if sid and sid not in seen:
                seen.add(sid)
                merged.append(s)

        new_entry = _PoolEntry(
            servers=merged,
            next_cursor=next_cursor,
            fetched_at=now if pages_so_far == 0 else self._mono(),
            pages_fetched=pages_so_far + 1,
        )
        with self._lock:
            self._pools[key] = new_entry
        return list(merged), bool(next_cursor and new_entry.pages_fetched < 3)

    def _select_candidates(
        self,
        servers: list[dict],
        *,
        hard: set[str],
        soft: set[str],
        visited_ordered: list[str],
        min_free_slots: int,
    ) -> list[dict]:
        """Filter servers with progressive relaxation: never relax `hard` (current + bad),
        relax `soft` first, then relax oldest visited entries only if a tiny game has none left."""
        eligible = [
            s for s in servers
            if s.get("id") not in hard and (s.get("maxPlayers", 1) - s.get("playing", 0)) >= min_free_slots
        ]
        if not eligible:
            return []

        visited_set = set(visited_ordered)
        strict = [s for s in eligible if s["id"] not in soft and s["id"] not in visited_set]
        if strict:
            return strict

        # Relax batch soft-exclusions before revisiting recently left servers
        no_visited = [s for s in eligible if s["id"] not in visited_set]
        if no_visited:
            return no_visited

        # Tiny game fallback: relax oldest visited servers one by one while avoiding most recent
        for drop_count in range(1, len(visited_ordered) + 1):
            keep_recent = set(visited_ordered[drop_count:])
            relaxed = [s for s in eligible if s["id"] not in keep_recent]
            if relaxed:
                return relaxed
        return eligible

    def pick_fast_server(
        self,
        place_id: str,
        mode: str = "Random Server",
        *,
        cookie: str | None = None,
        hard_exclude: set[str] | None = None,
        soft_exclude: set[str] | None = None,
        min_free_slots: int = 1,
        use_standby: bool = True,
        bad_ids: set[str] | None = None,
    ) -> dict | None:
        """Pick a verified joinable server using standby -> cached page 1 -> lazy page 2/3 -> parallel probes."""
        if use_standby and mode in ("Random Server", "Lowest Players"):
            standby = self.consume_prefetched_server(
                place_id,
                mode,
                hard_exclude=hard_exclude,
                soft_exclude=soft_exclude,
                min_free_slots=min_free_slots,
            )
            if standby is not None:
                return standby

        sort_order = "Asc" if mode == "Lowest Players" else "Desc"
        local_bad: set[str] = set()
        hard = (set(hard_exclude) if hard_exclude else set()) | self.get_bad_ids()
        if bad_ids:
            hard |= bad_ids
        soft = set(soft_exclude) if soft_exclude else set()
        visited_ordered = self.get_visited(place_id)

        try:
            servers, has_more = self._get_or_fetch_pool(place_id, sort_order, cookie, expand_next_page=False)
        except RateLimitedError:
            with self._lock:
                self._rate_limited_until = self._mono() + self.RATE_LIMIT_BACKOFF_SEC
            raise

        # Lazily fetch pages 2-3 only if page 1 yielded zero non-visited candidates
        strict_cands = [
            s for s in servers
            if s.get("id") not in (hard | soft | set(visited_ordered))
            and (s.get("maxPlayers", 1) - s.get("playing", 0)) >= min_free_slots
        ]
        while not strict_cands and has_more:
            try:
                servers, has_more = self._get_or_fetch_pool(
                    place_id, sort_order, cookie, expand_next_page=True
                )
            except RobloxApiError:
                break
            strict_cands = [
                s for s in servers
                if s.get("id") not in (hard | soft | set(visited_ordered))
                and (s.get("maxPlayers", 1) - s.get("playing", 0)) >= min_free_slots
            ]

        candidates = self._select_candidates(
            servers,
            hard=hard,
            soft=soft,
            visited_ordered=visited_ordered,
            min_free_slots=min_free_slots,
        )
        if not candidates:
            return None

        ranked = _rank_candidates(candidates, mode)
        try:
            picked = probe_servers_parallel(
                place_id,
                ranked,
                cookie,
                mode=mode,
                bad_ids=local_bad,
                max_workers=3,
                max_candidates=9,
            )
        except RateLimitedError:
            with self._lock:
                self._rate_limited_until = self._mono() + self.RATE_LIMIT_BACKOFF_SEC
            raise
        finally:
            for bid in local_bad:
                self.mark_bad(bid)
                if bad_ids is not None:
                    bad_ids.add(bid)
        return picked

    def prefetch_next_server(
        self,
        place_id: str,
        mode: str,
        cookie: str | None,
        *,
        hard_exclude: set[str] | None = None,
        force: bool = False,
    ) -> dict | None:
        """Background-verify 1 standby server so the next hop resolves in 0 ms."""
        if not place_id or mode not in ("Random Server", "Lowest Players"):
            return None
        now = self._mono()
        key = (place_id, mode)
        with self._lock:
            if not force and now < self._rate_limited_until:
                return None
            existing = self._standby.get(key)
            if not force and existing is not None and (now - existing.verified_at) <= (self.STANDBY_TTL_SEC * 0.6):
                return existing.server
            last_pf = self._last_prefetch_at.get(key, 0.0)
            if not force and (now - last_pf) < self.PREFETCH_COOLDOWN_SEC:
                return None
            self._last_prefetch_at[key] = now

        try:
            # Prefer >= 2 free slots so 1 player joining before the user hops doesn't fill the server
            srv = self.pick_fast_server(
                place_id,
                mode,
                cookie=cookie,
                hard_exclude=hard_exclude,
                min_free_slots=2,
                use_standby=False,
            )
            if srv is None:
                srv = self.pick_fast_server(
                    place_id,
                    mode,
                    cookie=cookie,
                    hard_exclude=hard_exclude,
                    min_free_slots=1,
                    use_standby=False,
                )
        except RateLimitedError:
            with self._lock:
                self._rate_limited_until = self._mono() + self.RATE_LIMIT_BACKOFF_SEC
            return None
        except Exception:
            return None

        if srv is not None:
            with self._lock:
                self._standby[key] = _StandbyEntry(server=dict(srv), verified_at=self._mono())
        return srv


server_pool = ServerPoolCache()


def clear_caches() -> None:
    """Clear pooled HTTP sessions, CSRF cache, and server pool cache."""
    _session_pool.clear()
    _clear_cached_csrf()
    server_pool.clear()


def download_image_bytes(url: str) -> bytes | None:
    """Downloads raw image bytes from a Roblox thumbnail CDN URL (returns None on failure)."""
    if not url:
        return None
    try:
        resp = requests.get(url, timeout=MEDIA_TIMEOUT)
        if resp.status_code == 200 and resp.content:
            return resp.content
    except requests.RequestException:
        pass
    return None


def get_game_info(place_id: str) -> dict | None:
    """Fetches public metadata + icon bytes for a Place ID.

    Returns {'place_id': str, 'universe_id': int, 'name': str, 'playing': int,
             'like_pct': int | None, 'icon_bytes': bytes | None} or None on failure.
    """
    try:
        s = requests.Session()
        s.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) RobloxMultiManager/1.0"

        u_resp = s.get(UNIVERSE_URL.format(place_id=place_id), timeout=MEDIA_TIMEOUT)
        if u_resp.status_code != 200:
            return None
        universe_id = u_resp.json().get("universeId")
        if not universe_id:
            return None

        g_resp = s.get(GAMES_INFO_URL, params={"universeIds": universe_id}, timeout=MEDIA_TIMEOUT)
        if g_resp.status_code != 200:
            return None
        g_list = g_resp.json().get("data") or []
        if not g_list:
            return None
        game = g_list[0]

        like_pct: int | None = None
        try:
            v_resp = s.get(GAME_VOTES_URL, params={"universeIds": universe_id}, timeout=MEDIA_TIMEOUT)
            if v_resp.status_code == 200:
                v_list = v_resp.json().get("data") or []
                if v_list:
                    up = int(v_list[0].get("upVotes", 0))
                    down = int(v_list[0].get("downVotes", 0))
                    total = up + down
                    if total > 0:
                        like_pct = round(up * 100 / total)
        except Exception:
            pass

        icon_bytes: bytes | None = None
        try:
            i_resp = s.get(
                GAME_ICON_URL,
                params={"universeIds": universe_id, "size": "150x150", "format": "Png", "isCircular": "false"},
                timeout=MEDIA_TIMEOUT,
            )
            if i_resp.status_code == 200:
                i_list = i_resp.json().get("data") or []
                if i_list and i_list[0].get("imageUrl"):
                    icon_bytes = download_image_bytes(i_list[0]["imageUrl"])
        except Exception:
            pass

        return {
            "place_id": str(place_id),
            "universe_id": int(universe_id),
            "name": str(game.get("name") or f"Place {place_id}"),
            "playing": int(game.get("playing") or 0),
            "like_pct": like_pct,
            "icon_bytes": icon_bytes,
        }
    except Exception:
        return None


def get_avatar_headshot(user_id: int) -> bytes | None:
    """Fetches circular avatar headshot PNG bytes for a Roblox user ID."""
    try:
        resp = requests.get(
            AVATAR_HEADSHOT_URL,
            params={"userIds": int(user_id), "size": "100x100", "format": "Png", "isCircular": "true"},
            timeout=MEDIA_TIMEOUT,
        )
        if resp.status_code != 200:
            return None
        data = resp.json().get("data") or []
        if data and data[0].get("imageUrl"):
            return download_image_bytes(data[0]["imageUrl"])
    except Exception:
        pass
    return None


def get_avatar_headshots_batch(user_ids: list[int]) -> dict[int, bytes]:
    """Fetches circular avatar headshot PNG bytes for multiple Roblox user IDs in batches."""
    result: dict[int, bytes] = {}
    unique_ids = list(dict.fromkeys(int(uid) for uid in user_ids if uid))
    if not unique_ids:
        return result
    s = requests.Session()
    for i in range(0, len(unique_ids), 50):
        chunk = unique_ids[i : i + 50]
        try:
            resp = s.get(
                AVATAR_HEADSHOT_URL,
                params={
                    "userIds": ",".join(str(uid) for uid in chunk),
                    "size": "100x100",
                    "format": "Png",
                    "isCircular": "true",
                },
                timeout=MEDIA_TIMEOUT,
            )
            if resp.status_code != 200:
                continue
            for entry in resp.json().get("data") or []:
                uid = entry.get("targetId")
                url = entry.get("imageUrl")
                if uid and url:
                    img = download_image_bytes(url)
                    if img:
                        result[int(uid)] = img
        except Exception:
            continue
    return result


def get_friends_with_presence(cookie: str, user_id: int | None = None) -> tuple[int, list[dict]]:
    """Fetches an account's friends list along with their current online/in-game presence.

    Returns (resolved_user_id, friends) where each friend dict contains:
      user_id, username, display_name, presence_type (0=Offline, 1=Online, 2=InGame, 3=Studio),
      last_location, place_id (str | None), game_id (str | None).
    """
    s = _session(cookie)
    if user_id is None:
        me = get_authenticated_user(cookie)
        user_id = int(me["id"])

    try:
        resp = s.get(FRIENDS_URL.format(user_id=int(user_id)), timeout=TIMEOUT)
    except requests.RequestException as e:
        raise NetworkError(f"Network error fetching friends: {e.__class__.__name__}") from None
    _check(resp)
    if resp.status_code != 200:
        raise RobloxApiError(f"Could not fetch friends list (HTTP {resp.status_code}).")

    raw_friends = resp.json().get("data") or []
    friends_by_id: dict[int, dict] = {}
    friend_ids: list[int] = []
    for f in raw_friends:
        fid = f.get("id")
        if not fid:
            continue
        fid = int(fid)
        friend_ids.append(fid)
        friends_by_id[fid] = {
            "user_id": fid,
            "username": str(f.get("name") or ""),
            "display_name": str(f.get("displayName") or f.get("name") or str(fid)),
            "presence_type": 0,
            "last_location": "Offline",
            "place_id": None,
            "game_id": None,
        }

    # Roblox's friends endpoint no longer includes name/displayName; hydrate via batch users API.
    missing_name_ids = [fid for fid, entry in friends_by_id.items() if not entry["username"]]
    for i in range(0, len(missing_name_ids), 100):
        chunk = missing_name_ids[i : i + 100]
        try:
            u_resp = s.post(
                USERS_BATCH_URL,
                json={"userIds": chunk, "excludeBannedUsers": False},
                timeout=TIMEOUT,
            )
            if u_resp.status_code == 200:
                for u in u_resp.json().get("data") or []:
                    uid = u.get("id")
                    if uid is None or int(uid) not in friends_by_id:
                        continue
                    entry = friends_by_id[int(uid)]
                    uname = str(u.get("name") or "")
                    dname = str(u.get("displayName") or uname or str(uid))
                    entry["username"] = uname
                    entry["display_name"] = dname
        except requests.RequestException:
            pass

    # Query presence in chunks of 50
    for i in range(0, len(friend_ids), 50):
        chunk = friend_ids[i : i + 50]
        try:
            p_resp = s.post(PRESENCE_URL, json={"userIds": chunk}, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise NetworkError(f"Network error fetching friend presence: {e.__class__.__name__}") from None
        _check(p_resp)
        if p_resp.status_code != 200:
            raise RobloxApiError(f"Could not fetch friend presence (HTTP {p_resp.status_code}).")
        for p in p_resp.json().get("userPresences") or []:
            uid = p.get("userId")
            if uid is None or int(uid) not in friends_by_id:
                continue
            entry = friends_by_id[int(uid)]
            ptype = int(p.get("userPresenceType") or 0)
            entry["presence_type"] = ptype
            loc = str(p.get("lastLocation") or "").strip()
            if not loc:
                loc = {0: "Offline", 1: "Online", 2: "In Game", 3: "In Studio"}.get(ptype, "Offline")
            entry["last_location"] = loc
            pid = p.get("placeId") or p.get("rootPlaceId")
            entry["place_id"] = str(pid) if pid else None
            gid = p.get("gameId")
            entry["game_id"] = str(gid) if gid else None

    # Sort: In-Game (with visible server first) -> Online -> Studio -> Offline, then by display name
    presence_rank = {2: 0, 1: 1, 3: 2, 0: 3}
    friends = list(friends_by_id.values())
    friends.sort(
        key=lambda f: (
            presence_rank.get(f["presence_type"], 4),
            0 if (f["presence_type"] == 2 and f["game_id"]) else 1,
            f["display_name"].lower(),
        )
    )
    return int(user_id), friends
