"""Minimal Roblox web API calls: CSRF token, auth ticket, authenticated user, public servers."""
import random
import uuid
import requests

AUTH_TICKET_URL = "https://auth.roblox.com/v1/authentication-ticket"
USER_URL = "https://users.roblox.com/v1/users/authenticated"
SERVERS_URL = "https://games.roblox.com/v1/games/{place_id}/servers/Public"
JOIN_INSTANCE_URL = "https://gamejoin.roblox.com/v1/join-game-instance"
TIMEOUT = 15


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


def _session(cookie: str) -> requests.Session:
    s = requests.Session()
    s.cookies.set(".ROBLOSECURITY", cookie, domain=".roblox.com")
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) RobloxMultiManager/1.0",
        "Referer": "https://www.roblox.com/",
        "Origin": "https://www.roblox.com",
    })
    return s


def _check(resp: requests.Response) -> None:
    if resp.status_code == 401:
        raise InvalidCookieError()
    if resp.status_code == 429:
        raise RateLimitedError()


def _post(s: requests.Session, url: str, **kw) -> requests.Response:
    try:
        # Roblox rejects body-less POSTs with 415, so always send an empty JSON object.
        return s.post(url, json={}, timeout=TIMEOUT, **kw)
    except requests.RequestException as e:
        raise NetworkError(f"Network error: {e.__class__.__name__}") from None


def get_csrf_token(s: requests.Session) -> str:
    # This first request is expected to fail with 403; Roblox returns the CSRF token in a header.
    resp = _post(s, AUTH_TICKET_URL)
    _check(resp)
    token = resp.headers.get("x-csrf-token")
    if not token:
        raise RobloxApiError(f"No x-csrf-token in response (HTTP {resp.status_code}).")
    return token


def get_auth_ticket(cookie: str) -> str:
    s = _session(cookie)
    token = get_csrf_token(s)
    resp = _post(s, AUTH_TICKET_URL, headers={"X-CSRF-TOKEN": token})
    _check(resp)
    ticket = resp.headers.get("rbx-authentication-ticket")
    if not ticket:
        raise RobloxApiError(f"No rbx-authentication-ticket in response (HTTP {resp.status_code}).")
    return ticket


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


def get_public_servers(place_id: str, sort_order: str = "Desc", cookie: str | None = None) -> list[dict]:
    """Fetches available non-full public servers for a place."""
    s = _session(cookie) if cookie else requests.Session()
    url = SERVERS_URL.format(place_id=place_id)
    params = {"sortOrder": sort_order, "limit": 100, "excludeFullGames": "true"}
    try:
        resp = s.get(url, params=params, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise NetworkError(f"Network error fetching servers: {e.__class__.__name__}") from None
    if resp.status_code == 429:
        raise RateLimitedError()
    if resp.status_code != 200:
        raise RobloxApiError(f"Could not fetch servers for place {place_id} (HTTP {resp.status_code}).")
    raw = resp.json().get("data") or []
    return [
        srv for srv in raw
        if srv.get("id") and srv.get("playing", 0) < srv.get("maxPlayers", 1)
    ]


def is_server_joinable(place_id: str, job_id: str, cookie: str | None) -> bool:
    """Verifies via gamejoin API that the server instance is active (status 2) and has UDMUX endpoints
    (servers without UdmuxEndpoints fail with Error Code 279 on modern Roblox clients).
    """
    if not cookie:
        return True
    s = _session(cookie)
    s.headers["User-Agent"] = "Roblox/WinInet"
    try:
        resp = s.post(
            JOIN_INSTANCE_URL,
            json={"placeId": int(place_id), "gameId": job_id, "gameJoinAttemptId": str(uuid.uuid4())},
            timeout=TIMEOUT,
        )
        if resp.status_code != 200:
            return False
        data = resp.json()
        js = data.get("joinScript") or {}
        return data.get("status") == 2 and bool(js.get("UdmuxEndpoints"))
    except Exception:
        return False


def pick_server(
    place_id: str,
    mode: str = "Random Server",
    exclude_ids: set[str] | None = None,
    min_free_slots: int = 1,
    cookie: str | None = None,
    servers: list[dict] | None = None,
) -> dict | None:
    """Picks a healthy, reachable server dict {'id', 'playing', 'maxPlayers'} matching `mode`.

    If `servers` is passed, reuses that pre-fetched list instead of calling `get_public_servers` again.
    """
    exclude = exclude_ids if exclude_ids is not None else set()
    sort_order = "Asc" if mode == "Lowest Players" else "Desc"
    if servers is None:
        servers = get_public_servers(place_id, sort_order=sort_order, cookie=cookie)
    candidates = [
        s for s in servers
        if s["id"] not in exclude and (s.get("maxPlayers", 1) - s.get("playing", 0)) >= min_free_slots
    ]
    if not candidates and exclude:
        candidates = [
            s for s in servers
            if (s.get("maxPlayers", 1) - s.get("playing", 0)) >= min_free_slots
        ]
    if not candidates:
        return None

    # Prefer healthy servers (reasonable ping <= 350ms and fps >= 45) before high-latency ones
    healthy = [s for s in candidates if s.get("ping", 100) <= 350 and s.get("fps", 60) >= 45]
    pool = healthy if healthy else candidates

    if mode == "Lowest Players":
        pool.sort(key=lambda s: (s.get("playing", 0), s.get("ping", 999)))
    else:
        random.shuffle(pool)

    # Probe up to 8 candidates to guarantee the picked server has active UdmuxEndpoints (avoids Error 279)
    for srv in pool[:8]:
        if is_server_joinable(place_id, srv["id"], cookie):
            return srv
        exclude.add(srv["id"])
    return None
