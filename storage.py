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

# Legacy path (v1) next to the script/.exe, used only for one-time migration.
_APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
_LEGACY_DATA_FILE = _APP_DIR / "accounts.json"
_LEGACY_ENTROPY = b"MutiRoblox::v1::7f3c9a2e-entropy"

_LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
DATA_DIR = _LOCAL_APPDATA / "RobloxMultiManager"
DATA_FILE = DATA_DIR / "accounts.json"
MAX_RECENT_PLACES = 10

_CRED_TARGET = "RobloxMultiManager::VaultKey"


_ERROR_NOT_FOUND = 1168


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
                return "<cannot decrypt>"
        return self._masked


@dataclass
class SavedServer:
    name: str
    place_id: str
    job_id: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def display_label(self) -> str:
        return f"{self.name}  (Place {self.place_id} · {self.job_id[:8]}…)"


class Storage:
    def __init__(self, path: Path = DATA_FILE):
        self.path = path
        self.vault_path = path.with_name("cookies.vault")
        self.accounts: list[Account] = []
        self.recent_places: list[str] = []
        self.saved_servers: list[SavedServer] = []
        self.theme: str = "light"
        self.vault_error: str | None = None

    def _load_vault(self) -> dict[str, str]:
        if not self.vault_path.exists():
            return {}
        try:
            raw = self.vault_path.read_bytes()
            _desc, plain = win32crypt.CryptUnprotectData(raw, _get_vault_entropy(), None, None, 0)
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
                pass
            return {}

    def _save_vault(self) -> None:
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
        os.replace(tmp, self.vault_path)
        self.vault_error = None

    def load(self) -> None:
        self.vault_error = None
        migrated = False
        src = self.path
        if not src.exists() and self.path == DATA_FILE and _LEGACY_DATA_FILE.exists():
            src = _LEGACY_DATA_FILE
            migrated = True

        if not src.exists():
            return

        data = json.loads(src.read_text(encoding="utf-8"))
        vault = self._load_vault()

        self.accounts = []
        for a in data.get("accounts", []):
            acc_id = a.get("id") or uuid.uuid4().hex
            enc_cookie = vault.get(acc_id, "")
            if not enc_cookie and a.get("enc_cookie"):
                # Migrate legacy DPAPI cookie from accounts.json into the new vault.
                plain = _decrypt_legacy(a["enc_cookie"])
                enc_cookie = encrypt(plain)
                migrated = True
            self.accounts.append(
                Account(
                    label=a["label"],
                    _enc_cookie=enc_cookie,
                    username=a.get("username", ""),
                    id=acc_id,
                )
            )

        self.recent_places = data.get("recent_places", [])
        self.saved_servers = [
            SavedServer(
                name=s["name"],
                place_id=str(s["place_id"]),
                job_id=s["job_id"],
                id=s.get("id") or uuid.uuid4().hex,
            )
            for s in data.get("saved_servers", [])
            if s.get("name") and s.get("place_id") and s.get("job_id")
        ]
        t = data.get("theme", "light")
        self.theme = t if t in ("dark", "light") else "light"

        if migrated:
            self.save()
            if src == _LEGACY_DATA_FILE:
                _LEGACY_DATA_FILE.unlink(missing_ok=True)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 2,
            "accounts": [
                {"id": a.id, "label": a.label, "username": a.username}
                for a in self.accounts
            ],
            "recent_places": self.recent_places,
            "saved_servers": [
                {"id": s.id, "name": s.name, "place_id": s.place_id, "job_id": s.job_id}
                for s in self.saved_servers
            ],
            "theme": self.theme,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)  # atomic, so a crash can't corrupt the file
        self._save_vault()

    def add_recent_place(self, place_id: str) -> None:
        if place_id in self.recent_places:
            self.recent_places.remove(place_id)
        self.recent_places.insert(0, place_id)
        del self.recent_places[MAX_RECENT_PLACES:]
        self.save()
