"""A later maintenance crash cannot erase a confirmed action result."""
import threading

import pytest

from agent_rocko.browser_control import (
    BrowserBackendAvailability,
    BrowserControlNotFound,
    BrowserControlRuntime,
    BrowserNavigationPolicy,
    _PlaywrightSessionDriver,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_browser_idle_pump import _broker, _context


def test_completed_action_survives_maintenance_failure_and_closes_owned_session(tmp_path):
    calls, owners, events = [], [], []

    class Page:
        crashed = False

        def wait_for_timeout(self, _milliseconds):
            assert threading.get_ident() == owners[0]
            if self.crashed:
                raise RuntimeError("renderer crashed after confirmed action")

    class Driver(_PlaywrightSessionDriver):
        def __init__(self):
            self.backend_id = "playwright"
            self._page = Page()
            self._trace_started = None

        def navigate(self, url, **_kwargs):
            assert threading.get_ident() == owners[0]
            calls.append(url)
            self._page.crashed = True
            return {"url": url, "title": "Confirmed action", "action_completed": True}

        def close(self):
            assert threading.get_ident() == owners[0]
            return True

    class Factory:
        def availability(self):
            return (BrowserBackendAvailability("playwright", True, "test", True, "test"),)

        def open_session(self, **_kwargs):
            owners.append(threading.get_ident())
            return Driver()

    class Log(OperationDebugLog):
        def __init__(self):
            pass

        def emit(self, **record):
            events.append(record)

    origin = "http://127.0.0.1:12345"
    broker = _broker(tmp_path)
    runtime = BrowserControlRuntime(
        ProductArtifactStore(tmp_path / "artifacts"), driver_factory=Factory(),
        navigation_policy=BrowserNavigationPolicy((origin,), resolver=lambda *_: ("127.0.0.1",)),
        resource_broker=broker, owner_instance_id="idle-pump-test", operation_log=Log(),
    )
    ctx = _context()
    opened = runtime.open_session(ctx, viewport=(800, 600))
    worker = runtime._sessions[opened["session_id"]].thread
    try:
        result = runtime.navigate(ctx, session_id=opened["session_id"], url=origin + "/",
                                  policy="private_exact", confirm_private=True, timeout_seconds=5)
        assert result["action_completed"] is True
        assert calls == [origin + "/"]
        worker.join(timeout=2)
        assert not worker.is_alive()
        assert broker.lease_view(opened["resource_lease"]["lease_id"]).status == "released"
        assert broker.activity_bindings(active_only=True) == ()
        warning = next(row for row in events if row["event_type"] == "browser.session.maintenance_failed")
        assert warning["outcome"] == "degraded" and warning["level"] == "WARNING"
        assert warning["details"] == {"session_id": opened["session_id"], "clean": True}
        with pytest.raises(BrowserControlNotFound):
            runtime.snapshot(ctx, session_id=opened["session_id"], include_text=True,
                             max_nodes=20, max_text_bytes=1000, timeout_seconds=5)
    finally:
        assert runtime.stop_all()["clean"] is True
