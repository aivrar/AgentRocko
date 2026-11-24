"""Browser routing keeps progressing between calls and fails with clean release."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.browser_control import (
    BrowserBackendAvailability,
    BrowserControlRuntime,
    BrowserNavigationPolicy,
    DefaultBrowserDriverFactory,
    _PlaywrightSessionDriver,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


def _broker(tmp_path):
    total = ResourceVector(4000, 4 * 1024**3, 64, 256 * 1024**2,
                           256 * 1024**2, {}, 256 * 1024**2, 0, {})
    empty = ResourceVector(0, 0, 0, 0, 0, {}, 0, 0, {})
    return GlobalResourceBroker(tmp_path / "resources.sqlite3", ResourceBudget(total, empty, empty))


def _context():
    return ApplicationServiceContext("idle-pump-test", ApplicationPrincipal.internal(
        "idle-pump-test", ("browser:control",)))


def test_delayed_page_request_finishes_while_caller_only_waits(tmp_path):
    factory = DefaultBrowserDriverFactory("playwright")
    if not any(item.available for item in factory.availability()):
        pytest.skip("Requires already-installed qualified Playwright; never downloads")
    completed = threading.Event()
    html = (b"<!doctype html><title>Idle callbacks</title><script>"
            b"setTimeout(()=>fetch('/ping').then(r=>r.text()).then(()=>fetch('/complete')),350);"
            b"</script>")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/complete":
                completed.set()
            body = html if self.path == "/" else b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/html" if self.path == "/" else "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    broker = _broker(tmp_path)
    runtime = BrowserControlRuntime(ProductArtifactStore(tmp_path / "artifacts"),
        driver_factory=factory,
        navigation_policy=BrowserNavigationPolicy((origin,), resolver=lambda _host, _port: ("127.0.0.1",)),
        resource_broker=broker, owner_instance_id="idle-pump-test", session_ttl_seconds=30)
    ctx = _context()
    opened = None
    try:
        opened = runtime.open_session(ctx, viewport=(800, 600))
        runtime.navigate(ctx, session_id=opened["session_id"], url=origin + "/",
                         policy="private_exact", confirm_private=True, timeout_seconds=10)
        # No browser calls: both fetches require Playwright's route callbacks to
        # run while the caller waits, including the first fetch's response.
        assert completed.wait(timeout=4), "Delayed network callbacks stalled while browser was idle"
    finally:
        receipt = runtime.stop_all()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)
        assert receipt["clean"] is True
    assert opened is not None
    assert broker.lease_view(opened["resource_lease"]["lease_id"]).status == "released"
    assert broker.activity_bindings(active_only=True) == ()


def test_idle_callback_failure_closes_owner_thread_and_releases_lease(tmp_path):
    fail = threading.Event()
    closed = threading.Event()
    owners = []

    class Page:
        def wait_for_timeout(self, _milliseconds):
            assert threading.get_ident() == owners[0]
            if fail.is_set():
                raise RuntimeError("simulated Playwright callback failure")

    class Driver(_PlaywrightSessionDriver):
        def __init__(self):
            self.backend_id = "playwright"
            self._page = Page()
            self._trace_started = None

        def close(self):
            assert threading.get_ident() == owners[0]
            closed.set()
            return True

    class Factory:
        def availability(self):
            return (BrowserBackendAvailability("playwright", True, "test", True, "test"),)

        def open_session(self, **_kwargs):
            owners.append(threading.get_ident())
            return Driver()

    broker = _broker(tmp_path)
    runtime = BrowserControlRuntime(ProductArtifactStore(tmp_path / "artifacts"),
        driver_factory=Factory(), resource_broker=broker, owner_instance_id="idle-pump-test")
    opened = runtime.open_session(_context(), viewport=(800, 600))
    try:
        fail.set()
        assert closed.wait(timeout=2), "Failed callback pump did not close its browser"
    finally:
        assert runtime.stop_all()["clean"] is True
    assert owners[0] != threading.get_ident()
    assert broker.lease_view(opened["resource_lease"]["lease_id"]).status == "released"
    assert broker.activity_bindings(active_only=True) == ()
