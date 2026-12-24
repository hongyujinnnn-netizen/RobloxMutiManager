"""Unit tests for version.py, core/updater.py, bootstrap.py rollback, and scripts/build_patch.py."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import patch
import zipfile

import pytest

from rbx_manager.app import bootstrap
from rbx_manager.updater import updater
from scripts.build_patch import build_patch_and_manifest
from rbx_manager.app.version import parse_version


def _make_patch_zip(zip_path: Path, files: dict[str, bytes]) -> str:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return hashlib.sha256(zip_path.read_bytes()).hexdigest()


def test_parse_version_and_ordering():
    assert parse_version("1.0.0") == (1, 0, 0)
    assert parse_version("v1.2.3") == (1, 2, 3)
    assert parse_version("V1.10.0") == (1, 10, 0)
    assert parse_version("1.10.0") > parse_version("1.2.0")
    assert parse_version("1.2") == (1, 2, 0)
    assert parse_version("") == (0, 0, 0)
    assert parse_version("not-a-version") == (0, 0, 0)


def test_evaluate_manifest_decision_matrix():
    sha = "a" * 64
    manifest = updater.UpdateManifest(
        app_version="1.2.0",
        min_runtime_version="1.0.0",
        patch_url="https://github.com/hongyujinnnn-netizen/RobloxMutiManager/releases/download/v1.2.0/app_patch_1.2.0.zip",
        patch_sha256=sha,
        patch_size=150_000,
    )

    # 1. Newer app + compatible runtime -> fast Python patch
    res_patch = updater.evaluate_manifest(manifest, "1.1.0", "1.0.0")
    assert res_patch.status == "patch_available"

    # 2. Already on same or newer version -> up to date
    assert updater.evaluate_manifest(manifest, "1.2.0", "1.0.0").status == "up_to_date"
    assert updater.evaluate_manifest(manifest, "1.3.0", "1.0.0").status == "up_to_date"

    # 3. Runtime too old -> exe_required
    manifest_rt = updater.UpdateManifest(
        app_version="2.0.0",
        min_runtime_version="2.0.0",
        patch_url=manifest.patch_url,
        patch_sha256=sha,
        exe_url="https://github.com/hongyujinnnn-netizen/RobloxMutiManager/releases/download/v2.0.0/RobloxMultiManager.exe",
        exe_sha256="b" * 64,
    )
    res_exe = updater.evaluate_manifest(manifest_rt, "1.2.0", "1.0.0")
    assert res_exe.status == "exe_required"


def test_security_url_sha256_zip_slip_and_extension_guards(tmp_path):
    # Non-HTTPS rejected
    with pytest.raises(updater.UpdateSecurityError):
        updater.validate_download_url("http://github.com/foo/bar.zip")

    # Untrusted host rejected
    with pytest.raises(updater.UpdateSecurityError):
        updater.validate_download_url("https://evil.example.com/patch.zip")

    # Trusted GitHub hosts allowed
    updater.validate_download_url("https://github.com/hongyujinnnn-netizen/RobloxMutiManager/releases/latest/download/update_manifest.json")
    updater.validate_download_url("https://objects.githubusercontent.com/github-production-release-asset/foo.zip")

    # SHA-256 mismatch fails & leaves no corrupt destination file
    payload = b"hello-update-bytes"

    class _FakeStreamResp:
        status_code = 200
        url = "https://objects.githubusercontent.com/asset.zip"
        headers = {"Content-Length": str(len(payload))}

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def iter_content(self, chunk_size=65536):
            yield payload

    dest = tmp_path / "dl.zip"
    with patch("rbx_manager.updater.updater.requests.get", return_value=_FakeStreamResp()):
        with pytest.raises(updater.UpdateSecurityError, match="SHA-256 mismatch"):
            updater.download_and_verify(
                "https://github.com/hongyujinnnn-netizen/RobloxMutiManager/releases/download/v1.1.0/app.zip",
                dest,
                "0" * 64,
            )
    assert not dest.exists()

    # Zip-Slip path traversal rejected
    bad_zip = tmp_path / "zipslip.zip"
    _make_patch_zip(bad_zip, {"../escaped.py": b"print('bad')"})
    with pytest.raises(updater.UpdateSecurityError, match="traversal"):
        updater.safe_extract_zip(bad_zip, tmp_path / "out1")

    # Disallowed executable extension inside Python patch zip rejected
    exe_zip = tmp_path / "evil_ext.zip"
    _make_patch_zip(exe_zip, {"main.py": b"x = 1", "dropper.exe": b"MZ..."})
    with pytest.raises(updater.UpdateSecurityError, match="disallowed file type"):
        updater.safe_extract_zip(exe_zip, tmp_path / "out2")


def test_apply_patch_boot_health_and_automatic_rollback(tmp_path):
    udir = tmp_path / "updates"

    # Install v1.1.0 and mark healthy
    z1 = tmp_path / "p1.zip"
    _make_patch_zip(z1, {"main.py": b"VER = '1.1.0'\n", "version.py": b"APP_VERSION = '1.1.0'\n"})
    dir1 = updater.apply_python_patch(z1, "1.1.0", updates_dir=udir)
    assert (dir1 / "main.py").is_file()

    boot_dir, boot_ver = updater.prepare_boot_dir(udir)
    assert boot_dir == dir1 and boot_ver == "1.1.0"
    updater.mark_boot_healthy(udir)
    state = updater.read_active_state(udir)
    assert state["pending_verify"] is False and state["boot_attempts"] == 0

    # Install v1.2.0 (pending verification)
    z2 = tmp_path / "p2.zip"
    _make_patch_zip(z2, {"main.py": b"raise RuntimeError('broken')\n"})
    dir2 = updater.apply_python_patch(z2, "1.2.0", updates_dir=udir)
    assert (dir2 / "main.py").is_file()

    # Attempt 1 & 2 without mark_boot_healthy -> 3rd boot auto-rolls back to v1.1.0!
    b1, _ = updater.prepare_boot_dir(udir)
    assert b1 == dir2
    b2, _ = updater.prepare_boot_dir(udir)
    assert b2 == dir2
    b3, v3 = updater.prepare_boot_dir(udir)
    assert b3 == dir1 and v3 == "1.1.0"

    notice = updater.pop_last_rollback_notice(udir)
    assert "1.2.0" in notice and "1.1.0" in notice
    # Popped once -> cleared
    assert updater.pop_last_rollback_notice(udir) == ""

    # Verify bootstrap._select_app_dir also mirrors rollback behavior cleanly
    z3 = tmp_path / "p3.zip"
    _make_patch_zip(z3, {"main.py": b"x = 1\n"})
    dir3 = updater.apply_python_patch(z3, "1.3.0", updates_dir=udir)
    st3 = updater.read_active_state(udir)
    st3["boot_attempts"] = bootstrap.MAX_BOOT_ATTEMPTS
    updater.write_active_state(st3, udir)
    selected, is_patched = bootstrap._select_app_dir(udir)
    assert selected == dir1 and is_patched is True


def test_stage_exe_update_verifies_sha256_and_writes_swapper(tmp_path):
    new_exe = tmp_path / "new.exe"
    target_exe = tmp_path / "RobloxMultiManager.exe"
    new_exe.write_bytes(b"FAKE_NEW_EXE_PAYLOAD")
    target_exe.write_bytes(b"OLD_EXE")
    sha = hashlib.sha256(new_exe.read_bytes()).hexdigest()

    script = updater.stage_exe_update(new_exe, target_exe, sha, current_pid=99999, updates_dir=tmp_path / "updates")
    assert script.is_file()
    txt = script.read_text(encoding="utf-8")
    assert "99999" in txt and str(target_exe) in txt

    with pytest.raises(updater.UpdateSecurityError):
        updater.stage_exe_update(new_exe, target_exe, "f" * 64, updates_dir=tmp_path / "updates")


def test_build_patch_script_roundtrip_and_safe_extraction(tmp_path):
    out = tmp_path / "dist"
    zip_path, manifest_path, manifest = build_patch_and_manifest(
        out,
        app_version="1.2.3",
        min_runtime_version="1.0.0",
        changelog="Test changelog",
    )
    assert zip_path.is_file() and manifest_path.is_file()
    loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert loaded["app_version"] == "1.2.3"
    assert loaded["patch_sha256"] == updater.compute_sha256(zip_path)
    assert loaded["patch_size"] == zip_path.stat().st_size
    assert loaded["patch_size"] < 2_000_000  # lightweight patch (< 2 MB vs 81 MB .exe)

    # Must pass safe_extract_zip and exclude tests / secrets / exe
    extract_dir = tmp_path / "extracted"
    extracted = updater.safe_extract_zip(zip_path, extract_dir)
    rel_names = {p.relative_to(extract_dir).as_posix() for p in extracted}
    assert "main.py" in rel_names
    assert "rbx_manager/ui/app_shell.py" in rel_names
    assert "rbx_manager/app/version.py" in rel_names
    assert "rbx_manager/updater/updater.py" in rel_names
    assert not any(n.startswith("tests/") for n in rel_names)
    assert not any(n.endswith(".exe") or n.endswith(".vault") for n in rel_names)


def test_check_for_updates_avoids_github_api_rate_limit():
    class _Resp:
        def __init__(self, status_code, headers=None, url="", body=None):
            self.status_code = status_code
            self.headers = headers or {}
            self.url = url
            self._body = body or {}

        def json(self):
            return self._body

    # Case 1: No published releases yet (/releases/latest -> 302 /releases) -> clean up_to_date, no 403!
    def _fake_get_no_releases(url, **_kw):
        if url.endswith("update_manifest.json"):
            return _Resp(404)
        if url.endswith("/releases/latest"):
            return _Resp(302, headers={"Location": "https://github.com/hongyujinnnn-netizen/RobloxMutiManager/releases"})
        raise AssertionError(f"Should not hit api.github.com: {url}")

    with patch("rbx_manager.updater.updater.requests.get", side_effect=_fake_get_no_releases):
        res = updater.check_for_updates("1.0.0", "1.0.0")
    assert res.status == "up_to_date"
    assert "No releases published" in res.message

    # Case 2: Release v1.1.0 exists without manifest -> resolves tag cleanly via 302 redirect
    def _fake_get_tag_only(url, **_kw):
        if url.endswith("update_manifest.json"):
            return _Resp(404)
        if url.endswith("/releases/latest"):
            return _Resp(
                302,
                headers={"Location": "https://github.com/hongyujinnnn-netizen/RobloxMutiManager/releases/tag/v1.1.0"},
            )
        raise AssertionError(f"Unexpected URL: {url}")

    with patch("rbx_manager.updater.updater.requests.get", side_effect=_fake_get_tag_only):
        res2 = updater.check_for_updates("1.0.0", "1.0.0")
    assert res2.status == "exe_required"
    assert res2.manifest is not None and res2.manifest.app_version == "1.1.0"


def test_clean_relaunch_env_and_frozen_relaunch_helper(tmp_path, monkeypatch):
    mei_dir = str(tmp_path / "_MEI0000547c2")
    monkeypatch.setattr(updater.sys, "_MEIPASS", mei_dir, raising=False)
    dirty_env = {
        "PATH": f"{mei_dir};{mei_dir}\\sub;C:\\Windows\\System32",
        "_PYI_APPLICATION_HOME_DIR": mei_dir,
        "_PYI_PARENT_PROCESS_LEVEL": "1",
        "_PYI_ARCHIVE_FILE": "C:\\app\\RobloxMultiManager.exe",
        "_MEIPASS2": mei_dir,
        "TCL_LIBRARY": f"{mei_dir}\\tcl",
        "TK_LIBRARY": f"{mei_dir}\\tk",
        "PYTHONHOME": mei_dir,
        "PYTHONPATH": mei_dir,
        "RMM_ACTIVE_APP_DIR": str(tmp_path / "updates" / "v1.1.0"),
        "USERPROFILE": "C:\\Users\\test",
    }
    cleaned = updater.clean_relaunch_env(dirty_env)
    assert "USERPROFILE" in cleaned
    for forbidden in (
        "_PYI_APPLICATION_HOME_DIR",
        "_PYI_PARENT_PROCESS_LEVEL",
        "_PYI_ARCHIVE_FILE",
        "_MEIPASS2",
        "TCL_LIBRARY",
        "TK_LIBRARY",
        "PYTHONHOME",
        "PYTHONPATH",
        "RMM_ACTIVE_APP_DIR",
    ):
        assert forbidden not in cleaned
    assert mei_dir.lower() not in cleaned["PATH"].lower()
    assert "C:\\Windows\\System32" in cleaned["PATH"]

    fake_exe = tmp_path / "RobloxMultiManager.exe"
    fake_exe.write_bytes(b"MZ")
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.sys, "executable", str(fake_exe))

    popen_calls = []
    with patch("rbx_manager.updater.updater.subprocess.Popen", side_effect=lambda *a, **kw: popen_calls.append((a, kw))):
        updater.relaunch_current_app(current_pid=98765, updates_dir=tmp_path / "updates")

    assert len(popen_calls) == 1
    cmd_arg = popen_calls[0][0][0]
    kwargs = popen_calls[0][1]
    assert cmd_arg[0].lower() == "cmd.exe"
    script_path = Path(cmd_arg[2])
    assert script_path.is_file()
    body = script_path.read_text(encoding="utf-8")
    assert "PID=98765" in body
    assert str(fake_exe) in body
    assert "_PYI_PARENT_PROCESS_LEVEL" not in kwargs["env"]
