"""Tests for cold-boot background scanner post-serve/post-ready stagger holds."""

from __future__ import annotations

import threading
import time

from agent_rocko.log_index import LogIndex
from agent_rocko.native_cli_startup import PREWARM_AFTER_PAGE_SECONDS
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime


def test_log_index_post_ready_delay_holds_pass_until_elapsed_or_asked(tmp_path):
    idx = LogIndex(tmp_path)
    passes: list[float] = []
    ran = threading.Event()

    def fake_pass(*, force_retain: bool = False):
        passes.append(time.monotonic())
        ran.set()

    idx.run_pass = fake_pass  # type: ignore[method-assign]
    idx.hold(fallback_seconds=10.0, post_ready_delay=0.25)
    idx.start()
    try:
        t_ready = time.monotonic()
        idx.ready()
        assert not ran.wait(0.08), "log_index should hold during post_ready_delay"
        assert ran.wait(1.0), "log_index should run once post_ready_delay elapses"
        assert passes[0] - t_ready >= 0.2
    finally:
        idx.stop(timeout=2.0)


def test_workflow_runtime_hold_post_serve_delay_stops_cleanly():
    rt = BoundedWorkflowRuntime.__new__(BoundedWorkflowRuntime)
    rt._lock = threading.Lock()
    rt._stop = threading.Event()
    rt._wake = threading.Event()
    rt._serving = threading.Event()
    rt._held = False
    rt._fallback_seconds = 10.0
    rt._post_serve_delay = 0.0
    launched: list[int] = []
    rt._launch_pending = lambda **_kw: launched.append(1)
    rt._dispatch_delay = lambda s: s

    rt.hold(fallback_seconds=10.0, post_serve_delay=0.25)
    t0 = time.monotonic()
    rt.serving()
    rt._await_serving()
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.2
    assert len(launched) >= 1, "fresh submissions must still be checked during post_serve_delay"


def test_prewarm_after_page_gives_cold_boot_chat_room():
    assert PREWARM_AFTER_PAGE_SECONDS >= 30.0


def test_implementation_graph_ensure_open_honors_stopping_without_latching_error(tmp_path):
    from agent_rocko.implementation_graph import ImplementationGraphError, ImplementationGraphIndex

    ws = tmp_path / "ws"
    ws.mkdir()
    graph = ImplementationGraphIndex(ws, tmp_path / "impl.sqlite3", defer_open=True)
    stopping = threading.Event()
    stopping.set()
    try:
        graph.ensure_open(stopping=stopping)
        raise AssertionError("expected ImplementationGraphError when stopping is set")
    except ImplementationGraphError:
        pass
    assert graph.is_open is False
    assert graph.open_error is None
    # Subsequent normal open succeeds cleanly
    graph.ensure_open()
    assert graph.is_open is True
