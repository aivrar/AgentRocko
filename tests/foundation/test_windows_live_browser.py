"""Tests for Agent Rocko's interactive Windows Edge WebView2 Live Browser contract."""

import pytest

from agent_rocko.windows_live_browser import (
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
