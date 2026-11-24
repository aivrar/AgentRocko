"""Navigation quotas must not consume the authenticated shutdown allowance."""

import hashlib
import json
import time

import pytest

from agent_rocko.application_services import (
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
    ApplicationServiceRoute,
)
from agent_rocko.first_party_ui import (
    FirstPartyUiHttpAdapter,
    FirstPartyUiLimits,
    FirstPartyUiSessionAuthority,
)
from tests.foundation.test_first_party_ui import (
    ORIGIN, _error_code, _open_session, _request, _service_headers, _status,
)


def composition(*, scopes=("system:read", "system:shutdown")):
    observed = []
    registry = ApplicationServiceRegistry()
    for name, scope in (("echo", "read"), ("shutdown", "shutdown")):
        capability = "system." + name
        registry.register(
            ApplicationServiceDefinition(
                capability, name,
                routes=(ApplicationServiceRoute("POST", "/api/v1/system/" + name),),
                required_scopes=("system:" + scope,),
            ),
            lambda context, payload, name=name: observed.append(name) or {"accepted": True},
            lambda capability=capability: _status(capability),
        )
    registry.freeze()
    authority = FirstPartyUiSessionAuthority(
        scopes, limits=FirstPartyUiLimits(max_requests_per_window=1, max_request_bytes_per_window=2),
    )
    adapter = FirstPartyUiHttpAdapter(registry, authority, ORIGIN)
    _, session, token = _open_session(adapter)
    return adapter, authority, session, token, observed


def invoke(adapter, session, token, request_id, *, path="shutdown", body=None, headers=None):
    return adapter.handle(_request(
        "POST", "/api/ui/v1/system/" + path,
        headers=headers if headers is not None else _service_headers(
            token, session["csrf_token"], request_id, mutation=True,
        ),
        body=json.dumps({"confirmation": "shutdown-agent-rocko"} if body is None else body).encode(),
    ))


def exhaust_navigation(adapter, session, token):
    assert invoke(adapter, session, token, "navigation", path="echo", body={}).status == 200
    blocked = invoke(adapter, session, token, "navigation-again", path="echo", body={})
    assert blocked.status == 429 and _error_code(blocked) == "ui.rate_limit"


def test_shutdown_survives_exhausted_navigation_count_and_bytes_without_resetting_them():
    adapter, _, session, token, observed = composition()
    exhaust_navigation(adapter, session, token)
    assert invoke(adapter, session, token, "stop").status == 200
    replay = invoke(adapter, session, token, "stop")
    assert replay.status == 409 and _error_code(replay) == "ui.replay"
    assert invoke(adapter, session, token, "still-limited", path="echo", body={}).status == 429
    assert observed == ["echo", "shutdown"]


@pytest.mark.parametrize("fault", ["csrf", "origin", "cookie", "scope", "body"])
def test_reserved_shutdown_keeps_browser_security_permissions_and_body_bound(fault):
    adapter, _, session, token, observed = composition(
        scopes=("system:read",) if fault == "scope" else ("system:read", "system:shutdown"),
    )
    exhaust_navigation(adapter, session, token)
    headers = _service_headers(token, session["csrf_token"], "stop", mutation=True)
    if fault == "csrf":
        headers["x-agent-rocko-csrf"] = "wrong"
    elif fault == "origin":
        headers["Origin"] = "https://invalid.example"
    elif fault == "cookie":
        headers["Cookie"] = "agent_rocko_ui_session=wrong"
    response = invoke(adapter, session, token, "stop", headers=headers,
                      body={"padding": "x" * 513} if fault == "body" else None)
    assert response.status == {"csrf": 403, "origin": 403, "cookie": 401, "scope": 403, "body": 413}[fault]
    assert observed == ["echo"]


def test_shutdown_shares_the_bounded_control_allowance_and_its_window_resets():
    adapter, authority, session, token, observed = composition()
    exhaust_navigation(adapter, session, token)
    now = time.monotonic_ns()
    for index in range(60):
        authority.cancel_request(cookie_token=token, csrf_token=session["csrf_token"],
            request_id="absent", control_request_id=f"control-{index}", now_monotonic_ns=now)
    blocked = invoke(adapter, session, token, "stop")
    assert blocked.status == 429 and _error_code(blocked) == "ui.control_rate_limit"
    body = b'{"confirmation":"shutdown-agent-rocko"}'
    later = now + 60_000_000_000
    admission = authority.authorize(cookie_token=token, csrf_token=session["csrf_token"],
        request_id="stop-next-window", method="POST", path="/api/v1/system/shutdown",
        body_sha256=hashlib.sha256(body).hexdigest(), request_bytes=len(body), now_monotonic_ns=later)
    authority.release(admission, outcome="completed", status=200, now_monotonic_ns=later)
    assert observed == ["echo"]
