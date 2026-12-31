"""Encrypted account storage using Windows DPAPI + Windows Credential Manager.

Non-sensitive metadata (labels, usernames, recent places, theme) is stored in
%LOCALAPPDATA%\\RobloxMultiManager\\accounts.json with zero cookie data.
Cookies are stored separately in an opaque binary DPAPI-encrypted vault file
(cookies.vault) protected by a per-user random 32-byte key held in Windows
Credential Manager (never hardcoded in source or saved on disk).
"""
import base64
import json
import os
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import pywintypes
import win32cred
import win32crypt
import win32timezone  # noqa: F401  # needed by CredRead (LastWritten) in PyInstaller builds

from rbx_manager.platform.hotkey_registry import HotkeyConfig
from rbx_manager.platform.notifications import NotificationConfig
from rbx_manager.storage.paths import get_app_dir
from rbx_manager.models import RespawnHotkeyConfig

# Legacy path (v1) next to the script/.exe, used only for one-time migration.
_APP_DIR = get_app_dir()
_LEGACY_DATA_FILE = _APP_DIR / "accounts.json"
_LEGACY_ENTROPY = b"MutiRoblox::v1::7f3c9a2e-entropy"

_LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
DATA_DIR = _LOCAL_APPDATA / "RobloxMultiManager"
DATA_FILE = DATA_DIR / "accounts.json"
MAX_RECENT_PLACES = 10

_CRED_TARGET = "RobloxMultiManager::VaultKey"


_ERROR_NOT_FOUND = 1168


def peek_saved_theme(path: Path = DATA_FILE) -> tuple[str, str]:
    """Fast, read-only peek of (theme, skin) from accounts.json without touching DPAPI/vault."""
    src = path
    if not src.exists() and path == DATA_FILE and _LEGACY_DATA_FILE.exists():
        src = _LEGACY_DATA_FILE
    if not src.exists():
        return ("light", "default")
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return ("light", "default")
        t = data.get("theme", "light")
        theme_val = t if t in ("dark", "light") else "light"
        raw_skin = str(data.get("skin", "default") or "default").strip().lower()
        return (theme_val, raw_skin or "default")
    except Exception:
        return ("light", "default")


def _load_vault_entropy() -> bytes:
    """Return a per-user random 32-byte key stored in Windows Credential Manager."""
    try:
        cred = win32cred.CredRead(_CRED_TARGET, win32cred.CRED_TYPE_GENERIC, 0)
        blob = cred["CredentialBlob"]
        raw = blob.decode("utf-16-le") if isinstance(blob, bytes) else blob
        key = base64.b64decode(raw)
        if len(key) >= 16:
            return b"MutiRoblox::v2::" + key
        raise ValueError("Stored vault key is shorter than 16 bytes.")
    except pywintypes.error as e:
        if e.winerror != _ERROR_NOT_FOUND:
            raise

    key = os.urandom(32)
    win32cred.CredWrite(
        {
            "Type": win32cred.CRED_TYPE_GENERIC,
            "TargetName": _CRED_TARGET,
            "UserName": "RobloxMultiManager",
            "CredentialBlob": base64.b64encode(key).decode("ascii"),
            "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
        },
        0,
    )
    return b"MutiRoblox::v2::" + key


_ENTROPY_CACHE: bytes | None = None


def _get_vault_entropy() -> bytes:
    """Read the vault key from Credential Manager once and cache it in memory."""
    global _ENTROPY_CACHE
    if _ENTROPY_CACHE is None:
        _ENTROPY_CACHE = _load_vault_entropy()
    return _ENTROPY_CACHE


def encrypt(plain: str) -> str:
    blob = win32crypt.CryptProtectData(plain.encode("utf-8"), "roblox-cookie", _get_vault_entropy(), None, None, 0)
    return base64.b64encode(blob).decode("ascii")


def decrypt(token: str) -> str:
    _desc, data = win32crypt.CryptUnprotectData(base64.b64decode(token), _get_vault_entropy(), None, None, 0)
    return data.decode("utf-8")


def _decrypt_legacy(token: str) -> str:
    _desc, data = win32crypt.CryptUnprotectData(base64.b64decode(token), _LEGACY_ENTROPY, None, None, 0)
    return data.decode("utf-8")


def mask(cookie: str) -> str:
    return "****" + cookie[-4:] if len(cookie) > 8 else "****"


@dataclass
class Account:
    label: str
    _enc_cookie: str = field(default="", repr=False)
    username: str = ""
    user_id: int | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    _masked: str = field(default="", repr=False, compare=False)

    @classmethod
    def create(cls, label: str, cookie: str) -> "Account":
        return cls(label=label, _enc_cookie=encrypt(cookie.strip()))

    @property
    def cookie(self) -> str:
        if not self._enc_cookie:
            raise ValueError("No cookie stored for this account.")
        return decrypt(self._enc_cookie)

    def set_cookie(self, cookie: str) -> None:
        self._enc_cookie = encrypt(cookie.strip())
        self._masked = ""

    @property
    def masked_cookie(self) -> str:
        if not self._masked:
            try:
                self._masked = mask(self.cookie)
            except Exception:
                self._masked = "<cannot decrypt>"
        return self._masked


@dataclass
class SavedServer:
    name: str
    place_id: str
    job_id: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def display_label(self) -> str:
        return f"{self.name}  (Place {self.place_id} · {self.job_id[:8]}…)"


@dataclass
class SavedGame:
    name: str
    place_id: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


class Storage:
    def __init__(self, path: Path = DATA_FILE):
        self.path = path
        self.vault_path = path.with_name("cookies.vault")
        self.accounts: list[Account] = []
        self.recent_places: list[str] = []
        self.saved_servers: list[SavedServer] = []
        self.saved_games: list[SavedGame] = []
        self.active_place_id: str = ""
        self.theme: str = "light"
        self.skin: str = "default"
        self.theme_options: dict[str, object] = {}
        self.auto_check_updates: bool = True
        self.hotkeys: HotkeyConfig = HotkeyConfig.defaults()
        self.notifications: NotificationConfig = NotificationConfig.defaults()
        # Event countdown timer (e.g. Steal An Egg 5-minute event cycle).
        self.event_anchor: float = 0.0  # epoch time at which a cycle ended
        self.event_period: int = 300  # seconds
        self.vault_error: str | None = None
        self._vault_locked: bool = False
        self.read_only: bool = False
        self.load_warnings: list[str] = []

    def get_theme_option(self, key: str, default: object = None) -> object:
        return self.theme_options.get(str(key), default)

    def set_theme_option(self, key: str, value: object) -> None:
        self.theme_options[str(key)] = value

    @property
    def respawn_hotkey(self) -> RespawnHotkeyConfig:
        return self.hotkeys.to_respawn_config()

    @respawn_hotkey.setter
    def respawn_hotkey(self, cfg: RespawnHotkeyConfig) -> None:
        self.hotkeys.apply_respawn_config(cfg)

    def _load_vault(self) -> dict[str, str]:
        if not self.vault_path.exists():
            return {}
        try:
            entropy = _get_vault_entropy()
        except Exception as e:
            # Credential Manager lookup failed; do not move/rename the vault file.
            self.vault_error = f"Credential Manager key unavailable: {e}"
            self._vault_locked = True
            return {}
        try:
            raw = self.vault_path.read_bytes()
        except OSError as e:
            self.vault_error = f"Could not read cookies.vault: {e}"
            self._vault_locked = True
            return {}
        try:
            _desc, plain = win32crypt.CryptUnprotectData(raw, entropy, None, None, 0)
            data = json.loads(plain.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as e:
            # Keep account metadata, recent places, and saved servers intact if DPAPI decryption fails.
            # Back up the unreadable vault so it is not silently overwritten on the next save.
            self.vault_error = str(e)
            try:
                backup = self.vault_path.with_name(f"cookies.vault.bad-{int(time.time())}")
                os.replace(self.vault_path, backup)
            except OSError:
                self._vault_locked = True
            return {}

    def _prepare_vault_tmp(self) -> Path:
        payload = {a.id: a._enc_cookie for a in self.accounts if a._enc_cookie}
        blob = win32crypt.CryptProtectData(
            json.dumps(payload).encode("utf-8"),
            "roblox-vault",
            _get_vault_entropy(),
            None,
            None,
            0,
        )
        tmp = self.vault_path.with_suffix(".tmp")
        tmp.write_bytes(blob)
        return tmp

    def load(self) -> None:
        self.vault_error = None
        self._vault_locked = False
        self.read_only = False
        self.load_warnings = []
        migrated = False
        src = self.path
        if not src.exists() and self.path == DATA_FILE and _LEGACY_DATA_FILE.exists():
            src = _LEGACY_DATA_FILE
            migrated = True

        if not src.exists():
            return

        data = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("accounts.json root must be a JSON object.")
        vault = self._load_vault()

        accounts: list[Account] = []
        load_warnings: list[str] = []
        for a in data.get("accounts", []):
            if not isinstance(a, dict):
                continue
            label = str(a.get("label") or "").strip() or "Unnamed"
            acc_id = a.get("id") or uuid.uuid4().hex
            enc_cookie = vault.get(acc_id, "")
            if not enc_cookie and a.get("enc_cookie"):
                # Migrate legacy DPAPI cookie from accounts.json into the new vault.
                try:
                    plain = _decrypt_legacy(a["enc_cookie"])
                    enc_cookie = encrypt(plain)
                    migrated = True
                except Exception as e:
                    load_warnings.append(f"Could not migrate cookie for '{label}': {e}")
                    enc_cookie = ""
            raw_uid = a.get("user_id")
            try:
                user_id = int(raw_uid) if raw_uid is not None else None
            except (TypeError, ValueError):
                user_id = None
            accounts.append(
                Account(
                    label=label,
                    _enc_cookie=enc_cookie,
                    username=str(a.get("username", "")),
                    user_id=user_id,
                    id=acc_id,
                )
            )

        raw_recent = data.get("recent_places", [])
        recent_places = [str(p) for p in raw_recent if p] if isinstance(raw_recent, list) else []

        raw_saved = data.get("saved_servers", [])
        saved_servers = [
            SavedServer(
                name=str(s["name"]),
                place_id=str(s["place_id"]),
                job_id=str(s["job_id"]),
                id=s.get("id") or uuid.uuid4().hex,
            )
            for s in (raw_saved if isinstance(raw_saved, list) else [])
            if isinstance(s, dict) and s.get("name") and s.get("place_id") and s.get("job_id")
        ]

        raw_games = data.get("saved_games", [])
        saved_games = [
            SavedGame(
                name=str(g["name"]),
                place_id=str(g["place_id"]),
                id=g.get("id") or uuid.uuid4().hex,
            )
            for g in (raw_games if isinstance(raw_games, list) else [])
            if isinstance(g, dict) and g.get("place_id")
        ]
        # Seed from recent_places if user has no saved_games yet
        if not saved_games and recent_places:
            saved_games = [SavedGame(name=f"Place {pid}", place_id=pid) for pid in recent_places[:5]]

        active_place_id = str(data.get("active_place_id") or "")
        if not active_place_id:
            if saved_games:
                active_place_id = saved_games[0].place_id
            elif recent_places:
                active_place_id = recent_places[0]

        t = data.get("theme", "light")
        theme_val = t if t in ("dark", "light") else "light"
        raw_skin = str(data.get("skin", "default") or "default").strip().lower()
        skin_val = raw_skin or "default"
        known_storage_keys = {
            "version",
            "accounts",
            "recent_places",
            "saved_servers",
            "saved_games",
            "active_place_id",
            "theme",
            "skin",
            "theme_options",
            "auto_check_updates",
            "hotkeys",
            "notifications",
            "respawn_hotkey",
            "event_anchor",
            "event_period",
        }
        theme_options: dict[str, object] = {}
        for k, v in data.items():
            if k not in known_storage_keys:
                theme_options[str(k)] = v
        raw_opts = data.get("theme_options")
        if isinstance(raw_opts, dict):
            for k, v in raw_opts.items():
                theme_options[str(k)] = v
        auto_check_updates = bool(data.get("auto_check_updates", True))
        hotkeys_cfg = HotkeyConfig.from_dict(
            data.get("hotkeys"),
            legacy_respawn=data.get("respawn_hotkey"),
        )
        notifications_cfg = NotificationConfig.from_dict(data.get("notifications"))

        try:
            event_anchor = float(data.get("event_anchor", 0.0) or 0.0)
        except (TypeError, ValueError):
            event_anchor = 0.0
        try:
            event_period = int(data.get("event_period", 300) or 300)
        except (TypeError, ValueError):
            event_period = 300
        if event_period < 10:
            event_period = 300

        # Assign atomically after all parsing succeeds.
        self.accounts = accounts
        self.recent_places = recent_places
        self.saved_servers = saved_servers
        self.saved_games = saved_games
        self.active_place_id = active_place_id
        self.theme = theme_val
        self.skin = skin_val
        self.theme_options = theme_options
        self.auto_check_updates = auto_check_updates
        self.hotkeys = hotkeys_cfg
        self.notifications = notifications_cfg
        self.event_anchor = event_anchor
        self.event_period = event_period
        self.load_warnings = load_warnings

        if migrated:
            self.save()
            if src == _LEGACY_DATA_FILE and not self.vault_error and not self._vault_locked:
                _LEGACY_DATA_FILE.unlink(missing_ok=True)

    def save(self) -> None:
        if self.read_only:
            raise PermissionError("Storage is read-only due to a previous accounts.json load error.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 2,
            "accounts": [
                {"id": a.id, "label": a.label, "username": a.username, "user_id": a.user_id}
                for a in self.accounts
            ],
            "recent_places": self.recent_places,
            "saved_servers": [
                {"id": s.id, "name": s.name, "place_id": s.place_id, "job_id": s.job_id}
                for s in self.saved_servers
            ],
            "saved_games": [
                {"id": g.id, "name": g.name, "place_id": g.place_id}
                for g in self.saved_games
            ],
            "active_place_id": self.active_place_id,
            "theme": self.theme,
            "skin": self.skin,
            "auto_check_updates": self.auto_check_updates,
            "hotkeys": self.hotkeys.to_dict(),
            "notifications": self.notifications.to_dict(),
            "event_anchor": self.event_anchor,
            "event_period": self.event_period,
        }
        for opt_k, opt_v in self.theme_options.items():
            if opt_k not in data:
                data[opt_k] = opt_v
        # Prepare vault temp file first so a vault encryption error never leaves accounts.json out of sync.
        vault_tmp: Path | None = None
        if not self._vault_locked:
            vault_tmp = self._prepare_vault_tmp()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)  # atomic, so a crash can't corrupt the file
        if vault_tmp is not None:
            os.replace(vault_tmp, self.vault_path)
            self.vault_error = None

    def add_recent_place(self, place_id: str) -> None:
        if place_id in self.recent_places:
            self.recent_places.remove(place_id)
        self.recent_places.insert(0, place_id)
        del self.recent_places[MAX_RECENT_PLACES:]
        self.save()
