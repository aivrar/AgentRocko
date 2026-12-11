"""Tests for Agent Rocko's interactive Windows Edge WebView2 Live Browser contract."""

from pathlib import Path

import pytest

from agent_rocko.windows_live_browser import (
    _default_profile_dir,
    _find_profile_python,
    _is_blocked_navigation_uri,
    validate_live_browser_url,
)


def test_validate_live_browser_url_accepts_normal_public_and_local_media_urls():
    assert validate_live_browser_url("https://en.wikipedia.org/wiki/Manta_ray") == "https://en.wikipedia.org/wiki/Manta_ray"
    assert validate_live_browser_url("  http://127.0.0.1:5000/api/v1/docs  ") == "http://127.0.0.1:5000/api/v1/docs"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "file:///C:/Windows/win.ini",
        "javascript:alert(1)",
        "https://user:pass@example.com/",
        "http://127.0.0.1:10190/#/chat/canvas",
        "http://localhost:10190/",
        "http://[::1]:10190/api/ui/session",
        "https://example.com/\nnewline",
        "https://example.com/" + "a" * 2100,
    ],
)
def test_validate_live_browser_url_rejects_unsafe_or_ar_control_origins(bad_url):
    with pytest.raises(ValueError):
        validate_live_browser_url(bad_url)


def test_navigation_uri_guard_blocks_control_origin_and_file_schemes():
    assert _is_blocked_navigation_uri("https://news.ycombinator.com/") is False
    assert _is_blocked_navigation_uri("about:blank") is False
    assert _is_blocked_navigation_uri("http://127.0.0.1:10190/") is True
    assert _is_blocked_navigation_uri("file:///etc/passwd") is True
    assert _is_blocked_navigation_uri("javascript:void(0)") is True


def _install(users_root: Path, user: str, version: str) -> Path:
    exe = users_root / user / "AppData/Local/Programs/Python" / version / "python.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    return exe


def test_profile_python_prefers_current_windows_user_and_tested_versions(tmp_path, monkeypatch):
    for shared in ("Public", "Default", "All Users"):
        _install(tmp_path, shared, "Python313")
    alice = _install(tmp_path, "alice", "Python313")
    _install(tmp_path, "bob", "Python39")
    _install(tmp_path, "bob", "Python311")
    bob = _install(tmp_path, "bob", "Python312")
    monkeypatch.delenv("USERNAME", raising=False)
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Bob")
    assert _find_profile_python(tmp_path) == str(bob)  # current user first; tested 3.12 before 3.11 / 3.9
    monkeypatch.delenv("USERPROFILE")
    assert _find_profile_python(tmp_path) == str(alice)


def test_profile_python_skips_shared_profiles_and_orders_other_versions_newest_first(tmp_path, monkeypatch):
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("USERNAME", raising=False)
    _install(tmp_path, "Public", "Python313")
    _install(tmp_path, "carol", "Python39")
    newest = _install(tmp_path, "carol", "Python311")
    assert _find_profile_python(tmp_path) == str(newest)
    assert _find_profile_python(tmp_path / "missing") is None


def _deny(monkeypatch, method, blocked):
    original = getattr(Path, method)

    def guarded(self):
        if self == blocked:
            raise PermissionError(13, "Access is denied", str(self))
        return original(self)

    monkeypatch.setattr(Path, method, guarded)


def test_profile_python_skips_unreadable_sibling_profile(tmp_path, monkeypatch):
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("USERNAME", raising=False)
    (tmp_path / "aaron").mkdir()
    valid = _install(tmp_path, "zoe", "Python312")
    _deny(monkeypatch, "is_dir", tmp_path / "aaron")
    assert _find_profile_python(tmp_path) == str(valid)


def test_profile_python_skips_unreadable_sibling_python_exe(tmp_path, monkeypatch):
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("USERNAME", raising=False)
    blocked = _install(tmp_path, "aaron", "Python312")
    valid = _install(tmp_path, "zoe", "Python312")
    _deny(monkeypatch, "is_file", blocked)
    assert _find_profile_python(tmp_path) == str(valid)


def test_default_profile_dir_derives_portable_root_without_hardcoded_drive(tmp_path, monkeypatch):
    import agent_rocko.windows_live_browser as mod

    monkeypatch.setattr(mod.os, "name", "posix", raising=False)
    monkeypatch.delenv("AR_LIVE_BROWSER_PROFILE_DIR", raising=False)
    monkeypatch.delenv("AR_PORTABLE_ROOT", raising=False)
    monkeypatch.delenv("AGENT_ROCKO_PORTABLE_ROOT", raising=False)
    monkeypatch.setenv("WSL_DISTRO_NAME", "linbox-Agent_Rocko")

    # Skips C:, discovers portable drive D:
    (tmp_path / "c" / "AgentRocko" / "storage").mkdir(parents=True)
    (tmp_path / "d" / "AgentRocko" / "storage").mkdir(parents=True)
    assert _default_profile_dir(mnt_root=tmp_path) == r"D:\AgentRocko\storage\live-browser-profile"

    # Explicit AR_PORTABLE_ROOT wins (both POSIX /mnt/<drive> and Windows form)
    monkeypatch.setenv("AR_PORTABLE_ROOT", "/mnt/f/CustomRocko")
    assert _default_profile_dir(mnt_root=tmp_path) == r"F:\CustomRocko\storage\live-browser-profile"

    # Explicit AR_LIVE_BROWSER_PROFILE_DIR wins over everything
    monkeypatch.setenv("AR_LIVE_BROWSER_PROFILE_DIR", r"G:\override-profile")
    assert _default_profile_dir(mnt_root=tmp_path) == r"G:\override-profile"

    # Fallback to WSL state path when no non-C portable mount exists
    monkeypatch.delenv("AR_LIVE_BROWSER_PROFILE_DIR")
    monkeypatch.delenv("AR_PORTABLE_ROOT")
    empty_mnt = tmp_path / "empty_mnt"
    empty_mnt.mkdir()
    assert _default_profile_dir(mnt_root=empty_mnt) == r"\\wsl.localhost\linbox-Agent_Rocko\var\lib\agent-rocko\live-browser-profile"
