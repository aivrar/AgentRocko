"""Exact browser cancellation remains available without ordinary request slots."""
import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_rocko.first_party_ui import FirstPartyUiError
from tests.foundation.test_first_party_ui import (
    _composition, _open_session, _request, _service_headers, EMPTY_SHA256,
)

PATH = "/api/ui/session/cancel"


def active(authority, issued, name):
    return authority.authorize(cookie_token=issued.cookie_token, csrf_token=issued.csrf_token,
        request_id=name, method="POST", path="/api/v1/echo", body_sha256=EMPTY_SHA256, request_bytes=0)


def test_full_session_exact_cancel_keeps_other_owners_replay_and_accounting():
    _, authority, _ = _composition()
    first, other = authority.issue_or_resume(None), authority.issue_or_resume(None)
    jobs = [active(authority, first, f"job-{i}") for i in range(8)]
    sibling = active(authority, other, "job-0")
    record = authority._sessions[hashlib.sha256(first.cookie_token.encode()).hexdigest()]
    replay = dict(record.replay)
    for _ in range(2):
        result = authority.cancel_request(cookie_token=first.cookie_token, csrf_token=first.csrf_token,
            request_id="job-0", control_request_id="control-0")
        assert result == {"state": "signalled", "request_id": "job-0"}
    assert jobs[0].cancel_event.is_set() and not sibling.cancel_event.is_set()
    assert not any(job.cancel_event.is_set() for job in jobs[1:])
    assert record.active_requests == 8 and dict(record.replay) == replay
    authority.release(jobs[0], outcome="rejected", status=409)
    assert record.active_requests == 7
    assert authority.cancel_request(cookie_token=first.cookie_token, csrf_token=first.csrf_token,
        request_id="job-0", control_request_id="control-after")["state"] == "not_active"
    assert not sibling.cancel_event.is_set()


@pytest.mark.parametrize("fault", ["csrf", "cookie", "expired", "target", "control"])
def test_rejected_control_has_no_effect(fault):
    _, authority, _ = _composition()
    issued = authority.issue_or_resume(None)
    job = active(authority, issued, "target")
    kwargs = dict(cookie_token=issued.cookie_token, csrf_token=issued.csrf_token,
        request_id="target", control_request_id="control")
    if fault == "csrf":
        kwargs["csrf_token"] = "wrong"
    if fault == "cookie":
        kwargs["cookie_token"] = "wrong"
    if fault == "target":
        kwargs["request_id"] = "../escape"
    if fault == "control":
        kwargs["control_request_id"] = ""
    if fault == "expired":
        # Expiry itself deliberately cancels owned work; no control admission occurs.
        kwargs["now_monotonic_ns"] = time.monotonic_ns() + authority.limits.max_lifetime_ns + 1
    with pytest.raises(FirstPartyUiError):
        authority.cancel_request(**kwargs)
    if fault != "expired":
        assert not job.cancel_event.is_set()


def test_controls_have_independent_bounded_rate_and_no_target_map_growth():
    _, authority, _ = _composition()
    issued = authority.issue_or_resume(None)
    now = time.monotonic_ns()
    kwargs = dict(cookie_token=issued.cookie_token, csrf_token=issued.csrf_token,
        request_id="missing", control_request_id="control", now_monotonic_ns=now)
    for _ in range(60):
        assert authority.cancel_request(**kwargs)["state"] == "not_active"
    with pytest.raises(FirstPartyUiError, match="control request limit"):
        authority.cancel_request(**kwargs)
    record = authority._sessions[hashlib.sha256(issued.cookie_token.encode()).hexdigest()]
    assert record.active_requests == 0 and not record.active_cancellations and not record.replay
    kwargs["now_monotonic_ns"] = now + 60_000_000_000
    assert authority.cancel_request(**kwargs)["state"] == "not_active"


@pytest.mark.parametrize("fault", [None, "origin", "peer", "marker", "csrf", "authorization", "query",
    "duplicate", "extra", "oversized", "content_type", "method"])
def test_adapter_uses_browser_boundary_and_exact_bounded_json(fault):
    adapter, authority, observed = _composition()
    _, payload, token = _open_session(adapter)
    # Resume supplies the same session token and CSRF; no unrelated session is used.
    issued = authority.issue_or_resume(token)
    target = "x" * 256
    job = active(authority, issued, target)
    headers = _service_headers(token, payload["csrf_token"], "cancel-transport", mutation=True)
    body = json.dumps({"request_id": target}).encode()
    peer, query, method = "127.0.0.1", "", "POST"
    if fault == "origin":
        headers["Origin"] = "http://evil.invalid"
    if fault == "peer":
        peer = "203.0.113.1"
    if fault == "marker":
        headers.pop("x-agent-rocko-ui-request")
    if fault == "csrf":
        headers.pop("x-agent-rocko-csrf")
    if fault == "authorization":
        headers["Authorization"] = "Bearer outside"
    if fault == "query":
        query = "x=1"
    if fault == "duplicate":
        body = b'{"request_id":"x","request_id":"y"}'
    if fault == "extra":
        body = b'{"request_id":"x","all":true}'
    if fault == "oversized":
        body = b" " * 513
    if fault == "content_type":
        headers["Content-Type"] = "text/plain"
    if fault == "method":
        method = "DELETE"
    response = adapter.cancel_request(_request(method, PATH, headers=headers, body=body, query=query, peer_host=peer))
    assert response.status == 200 if fault is None else response.status >= 400
    assert job.cancel_event.is_set() == (fault is None)
    assert not observed


def test_actual_http_control_reaches_waiting_work_when_ordinary_handlers_are_full(tmp_path):
    from agent_rocko.application_services import ApplicationServiceRegistry, ApplicationServiceDefinition, ApplicationServiceRoute
    from agent_rocko.served_ui import make_server
    from tests.foundation.test_first_party_ui import _status
    from tests.foundation.test_served_ui import RunningServer, _driver, _open_ui_session, _ui_headers
    started = threading.Event()
    release = threading.Event()
    registry = ApplicationServiceRegistry()
    def work(context, payload):
        started.set()
        try:
            deadline = time.monotonic() + 5
            while not context.cancelled() and not release.wait(.01):
                if time.monotonic() >= deadline:
                    raise TimeoutError("test control never arrived")
            return {"cancelled": context.cancelled()}
        finally:
            release.set()
    registry.register(ApplicationServiceDefinition("system.wait", "Wait", routes=(ApplicationServiceRoute("POST", "/api/v1/wait"),),
        required_scopes=("system:read",)), work, lambda: _status("system.wait"))
    server = make_server(_driver(tmp_path), port=0, application_services=registry)
    # Same declared reservation rule, three total handlers/one ordinary for a small fixture.
    server._handler_slots = threading.BoundedSemaphore(3)
    server._ordinary_slots = threading.BoundedSemaphore(1)
    with RunningServer(server) as running, ThreadPoolExecutor(max_workers=1) as pool:
        _, session, cookie, _ = _open_ui_session(running)
        headers = _ui_headers(running, "long-work", cookie=cookie, csrf=session["csrf_token"], mutation=True)
        future = pool.submit(running.request, "POST", "/api/ui/v1/wait", {}, headers)
        try:
            assert started.wait(1)
            status, _ = running.request("GET", "/")
            assert status == 503
            cancel_headers = _ui_headers(running, "stop-control", cookie=cookie, csrf=session["csrf_token"], mutation=True)
            for target in (PATH + "?", PATH + "?x=1", "http://127.0.0.1" + PATH):
                refused, _ = running.request("POST", target, {"request_id": "long-work"}, cancel_headers)
                assert refused == 400
            status, body = running.request("POST", PATH, {"request_id": "long-work"}, cancel_headers)
            assert status == 200 and json.loads(body)["result"]["state"] == "signalled"
            status, body = future.result(timeout=2)
            assert status == 200 and json.loads(body)["result"]["cancelled"] is True
            for target in (PATH + "?", PATH + "?x=1", "http://127.0.0.1" + PATH):
                refused, _ = running.request("POST", target, {"request_id": "long-work"}, cancel_headers)
                assert refused == 400
        finally:
            release.set()
