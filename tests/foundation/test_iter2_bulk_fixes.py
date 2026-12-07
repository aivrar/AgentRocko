"""Focused regressions for Iteration 2 bulk self-diagnosis fixes."""

from __future__ import annotations

import pathlib
import socket
import threading

import pytest

from agent_rocko.browser_connection_proxy import BrowserConnectionProxy
from agent_rocko.production_self_build import ProductionSelfBuildAuthority
from agent_rocko.storage_application_services import size_words, valid_run_record


def test_storage_valid_run_record_rejects_boolean_schema_version():
    base = {
        "schema_version": 1,
        "state": "running",
        "requested_by": "page",
        "plan_id": None,
        "started_at_ms": 1,
        "categories": [],
    }
    assert valid_run_record(base) is True
    assert valid_run_record({**base, "schema_version": True}) is False
    assert valid_run_record({**base, "schema_version": False}) is False


def test_storage_size_words_rejects_booleans():
    assert size_words(True) == "unknown size"
    assert size_words(False) == "unknown size"
    assert size_words(0) == "0 bytes"
    assert size_words(1024) == "1.0 KB"


def test_production_self_build_read_journal_wraps_corrupt_json(tmp_path):
    rt = ProductionSelfBuildAuthority.__new__(ProductionSelfBuildAuthority)
    journal_path = tmp_path / "cand-corrupt.json"
    journal_path.write_bytes(b"{not-valid-json")
    rt._journal_path = lambda cid: journal_path
    with pytest.raises(ValueError, match="production self-build journal is corrupt"):
        rt._read_journal("cand-corrupt")


def test_browser_proxy_relay_flushes_reverse_direction_when_peer_shutdown_raises():
    c_app, c_proxy = socket.socketpair()
    u_proxy, u_srv = socket.socketpair()
    proxy = BrowserConnectionProxy.__new__(BrowserConnectionProxy)
    proxy._current = lambda generation: True

    class BrokenShutdownSocket:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def shutdown(self, how):
            raise OSError("already closed")

    received = bytearray()

    def client_reader():
        c_app.shutdown(socket.SHUT_WR)  # triggers upstream.shutdown(SHUT_WR) inside _relay
        while True:
            chunk = c_app.recv(4096)
            if not chunk:
                break
            received.extend(chunk)

    def server_writer():
        u_srv.sendall(b"full-response-payload")
        u_srv.shutdown(socket.SHUT_WR)

    t1 = threading.Thread(target=client_reader)
    t2 = threading.Thread(target=server_writer)
    t1.start()
    t2.start()
    try:
        proxy._relay(c_proxy, BrokenShutdownSocket(u_proxy), generation=1)
    finally:
        for s in (c_proxy, u_proxy, c_app, u_srv):
            try:
                s.close()
            except OSError:
                pass
        t1.join(timeout=2)
        t2.join(timeout=2)
    assert bytes(received) == b"full-response-payload"


def test_ui_app_css_animations_avoid_box_shadow_and_background_position_repaints():
    css = (pathlib.Path(__file__).resolve().parents[2] / "src/agent_rocko/ui/app.css").read_text(encoding="utf-8")
    assert "@keyframes activity-pulse { 0%, 100% { opacity: 1; transform: scale(1); }" in css
    assert "box-shadow: 0 0 0 4px" not in css
    assert "background-position: 200% 0" not in css
