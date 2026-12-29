"""Regression tests ensuring socket I/O wait avoids select() FD_SETSIZE (1024) limits on POSIX."""
from __future__ import annotations

import types

import pytest

from agent_rocko import job_tool_server, model_http_control


def test_wait_socket_io_uses_poll_when_available_without_calling_select(monkeypatch):
    events_seen = []

    class _FakePoller:
        def register(self, fd, mask):
            events_seen.append(("register", fd, mask))

        def poll(self, timeout_ms):
            events_seen.append(("poll", timeout_ms))
            return [(2048, 1)]

    fake_select = types.SimpleNamespace(
        poll=lambda: _FakePoller(),
        POLLIN=1,
        POLLOUT=4,
        POLLERR=8,
        POLLHUP=16,
        select=lambda *a, **k: pytest.fail("select.select must not be called when select.poll exists"),
    )
    monkeypatch.setattr(model_http_control, "select", fake_select)

    assert model_http_control._wait_socket_io(2048, reading=True, timeout=0.02) is True
    assert events_seen[0] == ("register", 2048, 1)
    assert events_seen[1] == ("poll", 20)

    events_seen.clear()
    assert model_http_control._wait_socket_io(2048, reading=False, timeout=0.0004) is True
    assert events_seen[0] == ("register", 2048, 4 | 8 | 16)
    assert events_seen[1] == ("poll", 1)


def test_job_tool_server_read_uses_poll_when_available(monkeypatch):
    called = []

    class _FakePoller:
        def register(self, sock, mask):
            called.append(("register", mask))

        def poll(self, timeout_ms):
            called.append(("poll", timeout_ms))
            return [(sock, 1)]

    class _FakeSocket:
        def fileno(self):
            return 2048

        def recv(self, n):
            return b'{"ok":true}\n'

    sock = _FakeSocket()
    fake_select = types.SimpleNamespace(
        poll=lambda: _FakePoller(),
        POLLIN=1,
        select=lambda *a, **k: pytest.fail("select.select must not be called when select.poll exists"),
    )
    monkeypatch.setattr(job_tool_server, "select", fake_select)
    reader = job_tool_server._Connection(sock)
    line = reader.next_line(0.05)
    assert line == b'{"ok":true}'
    assert called == [("register", 1), ("poll", 50)]
