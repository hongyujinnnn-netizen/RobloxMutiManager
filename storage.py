"""Encrypted account storage using Windows DPAPI.

Cookies are encrypted with CryptProtectData (tied to the current Windows user)
and stored base64-encoded in accounts.json. Plain-text cookies never touch disk.
"""
import base64
import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import win32crypt

# When packaged as a PyInstaller .exe, __file__ points inside a temporary _MEI folder,
# so store accounts.json next to the .exe instead.
_APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
DATA_FILE = _APP_DIR / "accounts.json"
MAX_RECENT_PLACES = 10

# Extra secret mixed into DPAPI so other programs running as this user can't
# decrypt the file with a plain CryptUnprotectData call. Not a strong secret
# (it's in source), just raises the bar.
_ENTROPY = b"MutiRoblox::v1::7f3c9a2e-entropy"


def encrypt(plain: str) -> str:
    blob = win32crypt.CryptProtectData(plain.encode("utf-8"), "roblox-cookie", _ENTROPY, None, None, 0)
    return base64.b64encode(blob).decode("ascii")


def decrypt(token: str) -> str:
    _desc, data = win32crypt.CryptUnprotectData(base64.b64decode(token), _ENTROPY, None, None, 0)
    return data.decode("utf-8")


def mask(cookie: str) -> str:
    return "****" + cookie[-4:] if len(cookie) > 8 else "****"


@dataclass
class Account:
    label: str
    enc_cookie: str
    username: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @classmethod
    def create(cls, label: str, cookie: str) -> "Account":
        return cls(label=label, enc_cookie=encrypt(cookie.strip()))

    @property
    def cookie(self) -> str:
        return decrypt(self.enc_cookie)

    def set_cookie(self, cookie: str) -> None:
        self.enc_cookie = encrypt(cookie.strip())

    @property
    def masked_cookie(self) -> str:
        try:
            return mask(self.cookie)
        except Exception:
            return "<cannot decrypt>"


class Storage:
    def __init__(self, path: Path = DATA_FILE):
        self.path = path
        self.accounts: list[Account] = []
        self.recent_places: list[str] = []

    def load(self) -> None:
        if not self.path.exists():
            return
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.accounts = [Account(**a) for a in data.get("accounts", [])]
        self.recent_places = data.get("recent_places", [])

    def save(self) -> None:
        data = {
            "accounts": [a.__dict__ for a in self.accounts],
            "recent_places": self.recent_places,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)  # atomic, so a crash can't corrupt the file

    def add_recent_place(self, place_id: str) -> None:
        if place_id in self.recent_places:
            self.recent_places.remove(place_id)
        self.recent_places.insert(0, place_id)
        del self.recent_places[MAX_RECENT_PLACES:]
