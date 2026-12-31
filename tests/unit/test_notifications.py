"""Unit tests for Windows notifications config, routing, storage, and Win32 structs."""

from __future__ import annotations

import ctypes
import json
from pathlib import Path
from types import SimpleNamespace

from rbx_manager.platform.notifications import (
    NOTIFICATION_EVENTS,
    NotificationConfig,
    WindowsNotifier,
    _NOTIFYICONDATAW,
    _truncate_text,
)
from rbx_manager.storage.app_storage import Storage
from rbx_manager.ui.app_shell import App


def test_notification_config_defaults_and_roundtrip() -> None:
    cfg = NotificationConfig.defaults()
    assert cfg.enabled is True
    assert cfg.only_when_background is False
    assert cfg.sound is True
    assert cfg.is_event_enabled("farm_stopped") is True
    assert cfg.is_event_enabled("eggs_reset") is True
    assert cfg.is_event_enabled("eggs_reset_soon") is False
    assert cfg.is_event_enabled("client_exited") is False
    assert cfg.is_event_enabled("alerts_and_updates") is False

    cfg.only_when_background = True
    cfg.sound = False
    cfg.set_event_enabled("eggs_reset_soon", True)
    cfg.set_event_enabled("farm_stopped", False)

    restored = NotificationConfig.from_dict(cfg.to_dict())
    assert restored.enabled is True
    assert restored.only_when_background is True
    assert restored.sound is False
    assert restored.is_event_enabled("farm_stopped") is False
    assert restored.is_event_enabled("eggs_reset") is True
    assert restored.is_event_enabled("eggs_reset_soon") is True


def test_notification_config_handles_invalid_and_partial_data() -> None:
    assert NotificationConfig.from_dict(None).to_dict() == NotificationConfig.defaults().to_dict()
    assert NotificationConfig.from_dict("bad").to_dict() == NotificationConfig.defaults().to_dict()

    partial = NotificationConfig.from_dict(
        {"enabled": False, "events": {"client_exited": True, "unknown_key": True}}
    )
    assert partial.enabled is False
    assert partial.sound is True
    assert partial.is_event_enabled("client_exited") is False  # master disabled
    partial.enabled = True
    assert partial.is_event_enabled("client_exited") is True
    assert "unknown_key" not in (partial.events or {})
    assert set((partial.events or {}).keys()) == {ev.id for ev in NOTIFICATION_EVENTS}


def test_windows_notifier_gating_background_sound_and_shutdown() -> None:
    sent: list[tuple[str, str, str, bool]] = []

    def fake_backend(title: str, msg: str, kind: str, sound: bool) -> bool:
        sent.append((title, msg, kind, sound))
        return True

    is_fg = [True]
    cfg = NotificationConfig.defaults()
    notifier = WindowsNotifier(
        cfg,
        is_foreground_fn=lambda: is_fg[0],
        backend=fake_backend,
    )

    # Enabled event fires even in foreground when only_when_background is False
    assert notifier.notify("farm_stopped", "Auto Mine Stopped", "Stopped by user", kind="info") is True
    assert len(sent) == 1
    assert sent[-1] == ("Auto Mine Stopped", "Stopped by user", "info", True)

    # Disabled event is skipped
    assert notifier.notify("client_exited", "Client Closed", "Main exited", kind="warn") is False
    assert len(sent) == 1

    # only_when_background suppresses when foreground, allows when background
    cfg.only_when_background = True
    assert notifier.notify("eggs_reset", "All Eggs Reset!", "New cycle", kind="info") is False
    is_fg[0] = False
    cfg.sound = False
    assert notifier.notify("eggs_reset", "All Eggs Reset!", "New cycle", kind="info") is True
    assert sent[-1] == ("All Eggs Reset!", "New cycle", "info", False)

    # Master switch off suppresses normal events, but send_test bypasses filters
    cfg.enabled = False
    assert notifier.notify("eggs_reset", "All Eggs Reset!", "New cycle", kind="info") is False
    assert notifier.send_test() is True
    assert len(sent) == 3

    # After shutdown, nothing is sent
    notifier.shutdown()
    assert notifier.notify("farm_stopped", "X", "Y", force=True) is False
    assert len(sent) == 3


def test_truncate_text_limits() -> None:
    assert _truncate_text("  hello   world  ", 20) == "hello world"
    long_title = "A" * 80
    truncated = _truncate_text(long_title, 63)
    assert len(truncated) == 63
    assert truncated.endswith("…")


def test_storage_persists_notifications_without_leaking_theme_options(tmp_path: Path) -> None:
    data_file = tmp_path / "accounts.json"
    st = Storage(path=data_file)
    st._vault_locked = True  # skip DPAPI vault writes in isolated unit test
    st.notifications.enabled = True
    st.notifications.only_when_background = True
    st.notifications.sound = False
    st.notifications.set_event_enabled("eggs_reset_soon", True)
    st.notifications.set_event_enabled("alerts_and_updates", True)
    st.save()

    raw = json.loads(data_file.read_text(encoding="utf-8"))
    assert "notifications" in raw
    assert raw["notifications"]["only_when_background"] is True
    assert raw["notifications"]["sound"] is False

    st2 = Storage(path=data_file)
    st2.load()
    assert st2.notifications.only_when_background is True
    assert st2.notifications.sound is False
    assert st2.notifications.is_event_enabled("eggs_reset_soon") is True
    assert st2.notifications.is_event_enabled("alerts_and_updates") is True
    assert "notifications" not in st2.theme_options


def test_farm_status_notification_deduplication_and_reason() -> None:
    sent: list[tuple[str, str, str, str]] = []

    dummy = SimpleNamespace(
        _farm_was_running=False,
        _farm_stop_reason=None,
        _farm_stop_kind="info",
        _farm_last_task_mode="",
        farm=SimpleNamespace(get_task_label=lambda mode=None: "Auto Mine" if mode == "auto_mine" else "Farm"),
        notify_windows=lambda ev, title, msg, kind="info": sent.append((ev, title, msg, kind)) or True,
    )

    # Idle status while never running -> no notification
    App._handle_farm_status_notifications(dummy, SimpleNamespace(running=False, task_mode="auto_mine", state_label="Stopped"))
    assert sent == []

    # Start running -> records state, no stop notification
    App._handle_farm_status_notifications(dummy, SimpleNamespace(running=True, task_mode="auto_mine", state_label="Running"))
    assert dummy._farm_was_running is True
    assert sent == []

    # Stop with explicit reason -> emits exactly one notification
    App.set_farm_stop_reason(dummy, "Target Roblox client closed.", kind="warn")
    App._handle_farm_status_notifications(dummy, SimpleNamespace(running=False, task_mode="auto_mine", state_label="Stopped"))
    assert sent == [("farm_stopped", "Auto Mine Stopped", "Target Roblox client closed.", "warn")]

    # Repeated stopped status -> does not emit duplicate notification
    App._handle_farm_status_notifications(dummy, SimpleNamespace(running=False, task_mode="auto_mine", state_label="Stopped"))
    assert len(sent) == 1


def test_win32_notifyicondata_struct_size() -> None:
    expected = 976 if ctypes.sizeof(ctypes.c_void_p) == 8 else 956
    assert ctypes.sizeof(_NOTIFYICONDATAW) == expected
