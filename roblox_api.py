"""Minimal Roblox web API calls: CSRF token, auth ticket, authenticated user."""
import requests

AUTH_TICKET_URL = "https://auth.roblox.com/v1/authentication-ticket"
USER_URL = "https://users.roblox.com/v1/users/authenticated"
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
