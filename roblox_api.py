"""Minimal Roblox web API calls: CSRF token, auth ticket, authenticated user, public servers."""
import random
import time
import uuid
import requests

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
MEDIA_TIMEOUT = 8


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


def get_public_servers(
    place_id: str,
    sort_order: str = "Desc",
    cookie: str | None = None,
    max_pages: int = 3,
) -> list[dict]:
    """Fetches available non-full public servers for a place (up to `max_pages` pages)."""
    s = _session(cookie) if cookie else requests.Session()
    url = SERVERS_URL.format(place_id=place_id)
    servers: list[dict] = []
    seen: set[str] = set()
    cursor: str | None = None

    for page in range(max(1, max_pages)):
        params: dict[str, object] = {"sortOrder": sort_order, "limit": 100, "excludeFullGames": "true"}
        if cursor:
            params["cursor"] = cursor
        try:
            resp = s.get(url, params=params, timeout=TIMEOUT)
        except requests.RequestException as e:
            if page == 0:
                raise NetworkError(f"Network error fetching servers: {e.__class__.__name__}") from None
            break
        if resp.status_code == 429:
            if page == 0:
                raise RateLimitedError()
            break
        if resp.status_code != 200:
            if page == 0:
                raise RobloxApiError(f"Could not fetch servers for place {place_id} (HTTP {resp.status_code}).")
            break
        body = resp.json()
        raw = body.get("data") or []
        for srv in raw:
            sid = srv.get("id")
            if sid and sid not in seen and srv.get("playing", 0) < srv.get("maxPlayers", 1):
                seen.add(sid)
                servers.append(srv)
        cursor = body.get("nextPageCursor")
        if not cursor:
            break
        time.sleep(0.2)
    return servers


def is_server_joinable(place_id: str, job_id: str, cookie: str | None) -> bool | None:
    """Verifies via gamejoin API that the server instance is active (status 2) and has UDMUX endpoints
    (servers without UdmuxEndpoints fail with Error Code 279 on modern Roblox clients).

    Returns:
      True  — verified joinable (or no cookie to check with)
      False — verified closed / unreachable / missing UdmuxEndpoints
      None  — indeterminate due to transient network/server error
    Raises RateLimitedError on HTTP 429.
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
        servers = get_public_servers(place_id, sort_order=sort_order, cookie=cookie)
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

    # Prefer healthy servers (reasonable ping <= 350ms and fps >= 45) before high-latency ones
    healthy = [s for s in candidates if s.get("ping", 100) <= 350 and s.get("fps", 60) >= 45]
    pool = healthy if healthy else candidates

    if mode == "Lowest Players":
        pool.sort(key=lambda s: (s.get("playing", 0), s.get("ping", 999)))
    else:
        random.shuffle(pool)

    # Probe up to 8 candidates to guarantee the picked server has active UdmuxEndpoints (avoids Error 279)
    for srv in pool[:8]:
        res = is_server_joinable(place_id, srv["id"], cookie)
        if res is True:
            return srv
        if res is False and bad_ids is not None:
            bad_ids.add(srv["id"])
    return None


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
