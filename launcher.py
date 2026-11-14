"""Builds roblox-player: launch URLs and manages RobloxPlayerBeta processes."""
import csv
import io
import os
import random
import subprocess
import time
import uuid
import winreg
from urllib.parse import quote

PLAYER_EXE = "RobloxPlayerBeta.exe"
PLACE_LAUNCHER = "https://www.roblox.com/Game/PlaceLauncher.ashx"
_NO_WINDOW = subprocess.CREATE_NO_WINDOW


class RobloxNotInstalledError(Exception):
    def __init__(self):
        super().__init__("Roblox is not installed (roblox-player: protocol not registered). Install Roblox and try again.")


def is_roblox_installed() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"roblox-player\shell\open\command"):
            return True
    except OSError:
        return False


def build_launch_url(ticket: str, place_id: str, locale: str = "en_us") -> str:
    tracker = str(random.randint(100_000_000_000, 999_999_999_999))
    launcher_url = (
        f"{PLACE_LAUNCHER}?request=RequestGame&browserTrackerId={tracker}"
        f"&placeId={place_id}&isPlayTogetherGame=false"
        f"&joinAttemptId={uuid.uuid4()}&joinAttemptOrigin=PlayButton"
    )
    # The URL is a '+'-separated list of key:value pairs; placelauncherurl must be fully encoded.
    parts = [
        "roblox-player:1",
        "launchmode:play",
        f"gameinfo:{ticket}",
        f"launchtime:{int(time.time() * 1000)}",
        f"placelauncherurl:{quote(launcher_url, safe='')}",
        f"browsertrackerid:{tracker}",
        f"robloxLocale:{locale}",
        f"gameLocale:{locale}",
        "channel:",
    ]
    return "+".join(parts)


def launch(ticket: str, place_id: str) -> None:
    if not is_roblox_installed():
        raise RobloxNotInstalledError()
    os.startfile(build_launch_url(ticket, place_id))


def get_player_pids() -> set[int]:
    out = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {PLAYER_EXE}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, creationflags=_NO_WINDOW,
    ).stdout
    pids = set()
    for row in csv.reader(io.StringIO(out)):
        # When nothing matches, tasklist prints an "INFO: ..." line instead of CSV rows.
        if len(row) >= 2 and row[0].lower() == PLAYER_EXE.lower():
            pids.add(int(row[1]))
    return pids


def wait_for_new_pid(before: set[int], timeout: float = 20.0) -> int | None:
    """Returns the PID of a client that appeared after `before` was captured."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        new = get_player_pids() - before
        if new:
            return max(new)
        time.sleep(0.5)
    return None


def close_all_clients() -> int:
    pids = get_player_pids()
    if pids:
        subprocess.run(["taskkill", "/IM", PLAYER_EXE, "/F"], capture_output=True, creationflags=_NO_WINDOW)
    return len(pids)
