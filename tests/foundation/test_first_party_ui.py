from __future__ import annotations

import hashlib
import json
import threading
from http.cookies import SimpleCookie
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_service_http import ApplicationServiceHttpRequest
from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    ApplicationServiceRoute,
    ApplicationServiceStreamEvent,
)
from agent_rocko.first_party_ui import (
    FIRST_PARTY_UI_COOKIE_NAME,
    FIRST_PARTY_UI_CSRF_HEADER,
    FIRST_PARTY_UI_INITIAL_SCOPES,
    FIRST_PARTY_UI_MARKER_HEADER,
    FIRST_PARTY_UI_REQUEST_ID_HEADER,
    FirstPartyUiError,
    FirstPartyUiHttpAdapter,
    FirstPartyUiLimits,
    FirstPartyUiSessionAuthority,
    validate_unique_first_party_ui_headers,
)


ORIGIN = "http://127.0.0.1:10190"
HOST = "127.0.0.1:10190"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def _status(capability_id: str) -> ApplicationCapabilityStatus:
    return ApplicationCapabilityStatus(
        capability_id,
        "available",
        "ready",
        "verified",
        True,
    )


def _composition(
    *,
    limits: FirstPartyUiLimits | None = None,
    stream_handler=None,
    audit_sink=None,
):
    observed = []
    registry = ApplicationServiceRegistry()

    def echo(context, payload):
        observed.append((context, dict(payload)))
        return {
            "principal_id": context.principal.principal_id,
            "transport": context.principal.transport,
            "scopes": list(context.principal.scopes),
            "authenticated": context.principal.authenticated,
            "remote": context.principal.remote,
        }

    registry.register(
        ApplicationServiceDefinition(
            "system.echo",
            "Project the authenticated caller.",
            routes=(
                ApplicationServiceRoute("GET", "/api/v1/echo"),
                ApplicationServiceRoute("POST", "/api/v1/echo"),
            ),
            required_scopes=("system:read",),
        ),
        echo,
        lambda: _status("system.echo"),
    )
    registry.register(
        ApplicationServiceDefinition(
            "system.stream",
            "Exercise bounded first-party streaming.",
            routes=(ApplicationServiceRoute("POST", "/api/v1/stream"),),
            required_scopes=("system:read",),
            operation_modes=("streaming",),
            supports_cancellation=True,
        ),
        lambda _context, _payload: {},
        lambda: _status("system.stream"),
        stream_handler,
    )
    registry.register(
        ApplicationServiceDefinition(
            "assets.content",
            "Authorize one native response body.",
            routes=(
                ApplicationServiceRoute(
                    "GET", "/api/v1/assets/{asset_id}/content"
                ),
            ),
            required_scopes=("system:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: _status("assets.content"),
    )
    registry.register(
        ApplicationServiceDefinition(
            "components.manage",
            "Observe component download admission without external effects.",
            routes=(ApplicationServiceRoute("POST", "/api/v1/components/actions"),),
            required_scopes=("components:manage",),
        ),
        echo,
        lambda: _status("components.manage"),
    )
    registry.freeze()
    authority = FirstPartyUiSessionAuthority(
        FIRST_PARTY_UI_INITIAL_SCOPES,
        limits=limits,
        audit_sink=audit_sink,
    )
    return (
        FirstPartyUiHttpAdapter(registry, authority, ORIGIN),
        authority,
        observed,
    )


def _request(
    method: str,
    path: str,
    *,
    headers: dict[str, str],
    body: bytes = b"",
    query: str = "",
    peer_host: str = "127.0.0.1",
) -> ApplicationServiceHttpRequest:
    return ApplicationServiceHttpRequest(
        method,
        path,
        query,
        headers,
        body,
        peer_host,
    )


def _browser_headers(request_id: str) -> dict[str, str]:
    return {
        "Host": HOST,
        "Sec-Fetch-Site": "same-origin",
        FIRST_PARTY_UI_MARKER_HEADER: "1",
        FIRST_PARTY_UI_REQUEST_ID_HEADER: request_id,
    }


def _open_session(
    adapter: FirstPartyUiHttpAdapter,
    *,
    request_id: str = "session-open",
    cookie_token: str | None = None,
):
    headers = _browser_headers(request_id)
    if cookie_token is not None:
        headers["Cookie"] = f"{FIRST_PARTY_UI_COOKIE_NAME}={cookie_token}"
    response = adapter.open_session(
        _request("GET", "/api/ui/session", headers=headers)
    )
    assert response.status == 200
    payload = json.loads(response.body)
    cookie = SimpleCookie()
    cookie.load(response.headers["Set-Cookie"])
    return response, payload, cookie[FIRST_PARTY_UI_COOKIE_NAME].value


def _service_headers(
    token: str,
    csrf_token: str | None,
    request_id: str,
    *,
    mutation: bool = False,
) -> dict[str, str]:
    headers = _browser_headers(request_id)
    headers["Cookie"] = f"{FIRST_PARTY_UI_COOKIE_NAME}={token}"
    if csrf_token is not None:
        headers[FIRST_PARTY_UI_CSRF_HEADER] = csrf_token
    if mutation:
        headers["Origin"] = ORIGIN
        headers["Content-Type"] = "application/json"
    return headers


def _error_code(response) -> str:
    return json.loads(response.body)["error"]["code"]


def _authorize(
    authority: FirstPartyUiSessionAuthority,
    token: str,
    csrf_token: str,
    request_id: str,
    *,
    body_sha256: str = EMPTY_SHA256,
    request_bytes: int = 0,
    query: str = "",
    timeout_ms: int | None = None,
    now_monotonic_ns: int,
):
    return authority.authorize(
        cookie_token=token,
        csrf_token=csrf_token,
        request_id=request_id,
        method="GET",
        path="/api/v1/echo",
        body_sha256=body_sha256,
        request_bytes=request_bytes,
        query=query,
        timeout_ms=timeout_ms,
        now_monotonic_ns=now_monotonic_ns,
    )


def test_session_issue_and_resume_keep_raw_cookie_token_out_of_json():
    adapter, authority, _observed = _composition()

    response, issued, token = _open_session(adapter)
    response_text = response.body.decode("utf-8")

    assert token not in response_text
    assert "cookie_token" not in issued
    assert issued["csrf_token"] != token
    assert issued["api_prefix"] == "/api/ui/v1"
    assert response.headers["X-Agent-Rocko-UI-Session"] == issued["session_id"]
    assert "Path=/api/ui" in response.headers["Set-Cookie"]
    assert "HttpOnly" in response.headers["Set-Cookie"]
    assert "SameSite=Strict" in response.headers["Set-Cookie"]
    assert "Domain=" not in response.headers["Set-Cookie"]
    assert "Max-Age=" not in response.headers["Set-Cookie"]

    resumed_response, resumed, resumed_token = _open_session(
        adapter,
        request_id="session-resume",
        cookie_token=token,
    )

    assert resumed_token == token
    assert resumed["session_id"] == issued["session_id"]
    assert resumed["csrf_token"] == issued["csrf_token"]
    assert token not in resumed_response.body.decode("utf-8")
    assert authority.active_session_count == 1


def test_session_bootstrap_matches_the_browser_contract():
    adapter, _authority, _observed = _composition()
    _response, issued, token = _open_session(adapter)
    schema = json.loads(
        (Path(__file__).resolve().parents[2] / "contracts/product/first-party-ui-session.schema.json").read_text(
            encoding="utf-8"
        )
    )

    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(issued)
    assert token not in json.dumps(issued, sort_keys=True)


def test_initial_browser_scopes_are_the_exact_ui_foundation_minimum():
    assert FIRST_PARTY_UI_INITIAL_SCOPES == (
        "apps:manage",
        "apps:read",
        "artifacts:manage",
        "artifacts:read",
        "browser:control",
        "canvases:manage",
        "canvases:read",
        "capabilities:read",
        "comfy:invoke",
        "comfy:manage",
        "components:manage",
        "components:read",
        "connectors:invoke",
        "connectors:manage",
        "contracts:read",
        "history:read",
        "implementation:read",
        "logs:read",
        "media:finish",
        "media:hosted",
        "media:hosted:manage-all",
        "media:process",
        "models:invoke",
        "models:manage",
        "observability:read",
        "omni:invoke",
        "omni:manage",
        "operations:control",
        "operations:read",
        "orchestrators:chat",
        "orchestrators:manage",
        "orchestrators:read",
        "product-state:read",
        "resources:read",
        "self-build:manage",
        "server:manage",
        "settings:manage",
        "settings:read",
        "storage:manage",
        "system:read",
        "system:shutdown",
        "tts:invoke",
        "tts:manage",
        "vme:projects",
        "vme:render",
        "vme:timeline",
        "workspaces:manage",
        "workspaces:read",
    )
    assert "logs:read" in FIRST_PARTY_UI_INITIAL_SCOPES
    assert "components:manage" in FIRST_PARTY_UI_INITIAL_SCOPES
    assert "operations:control" in FIRST_PARTY_UI_INITIAL_SCOPES
    assert "resources:control" not in FIRST_PARTY_UI_INITIAL_SCOPES


def test_cookie_session_invokes_shared_registry_as_scoped_local_http_principal():
    adapter, _authority, observed = _composition()
    _response, issued, token = _open_session(adapter)

    response = adapter.handle(
        _request(
            "GET",
            "/api/ui/v1/echo",
            headers=_service_headers(
                token,
                issued["csrf_token"],
                "principal-projection",
            ),
        )
    )

    assert response.status == 200
    result = json.loads(response.body)["result"]
    assert result == {
        "principal_id": f"first-party-ui:{issued['session_id']}",
        "transport": "http",
        "scopes": list(FIRST_PARTY_UI_INITIAL_SCOPES),
        "authenticated": True,
        "remote": False,
    }
    assert len(observed) == 1
    assert observed[0][0].principal.remote is False


@pytest.mark.parametrize(
    ("header_change", "peer_host", "expected_code"),
    (
        ({"Host": "localhost:10190"}, "127.0.0.1", "ui.host_invalid"),
        ({"Sec-Fetch-Site": "cross-site"}, "127.0.0.1", "ui.fetch_site_invalid"),
        ({"Sec-Fetch-Site": None}, "127.0.0.1", "ui.fetch_site_invalid"),
        ({FIRST_PARTY_UI_MARKER_HEADER: None}, "127.0.0.1", "ui.marker_required"),
        ({"Origin": "http://127.0.0.1:9999"}, "127.0.0.1", "ui.origin_invalid"),
        ({"Authorization": "Bearer remote"}, "127.0.0.1", "ui.authorization_conflict"),
        ({}, "192.0.2.10", "ui.loopback_required"),
    ),
)
def test_browser_posture_rejects_untrusted_host_peer_fetch_origin_and_auth(
    header_change,
    peer_host,
    expected_code,
):
    adapter, _authority, observed = _composition()
    _response, issued, token = _open_session(adapter)
    headers = _service_headers(
        token,
        issued["csrf_token"],
        "posture-check",
    )
    for name, value in header_change.items():
        if value is None:
            headers.pop(name, None)
        else:
            headers[name] = value

    response = adapter.handle(
        _request(
            "GET",
            "/api/ui/v1/echo",
            headers=headers,
            peer_host=peer_host,
        )
    )

    assert response.status in {400, 403}
    assert _error_code(response) == expected_code
    assert observed == []


def test_csrf_is_required_for_reads_and_mutations_need_exact_origin():
    adapter, _authority, observed = _composition()
    _response, issued, token = _open_session(adapter)

    missing_read_csrf = adapter.handle(
        _request(
            "GET",
            "/api/ui/v1/echo",
            headers=_service_headers(token, None, "read-without-csrf"),
        )
    )
    mutation_headers = _service_headers(
        token,
        issued["csrf_token"],
        "mutation-without-origin",
        mutation=True,
    )
    mutation_headers.pop("Origin")
    missing_mutation_origin = adapter.handle(
        _request(
            "POST",
            "/api/ui/v1/echo",
            headers=mutation_headers,
            body=b"{}",
        )
    )
    wrong_mutation_headers = _service_headers(
        token,
        issued["csrf_token"],
        "mutation-wrong-origin",
        mutation=True,
    )
    wrong_mutation_headers["Origin"] = "http://127.0.0.1:9999"
    wrong_mutation_origin = adapter.handle(
        _request(
            "POST",
            "/api/ui/v1/echo",
            headers=wrong_mutation_headers,
            body=b"{}",
        )
    )
    missing_mutation_csrf = adapter.handle(
        _request(
            "POST",
            "/api/ui/v1/echo",
            headers=_service_headers(
                token,
                None,
                "mutation-without-csrf",
                mutation=True,
            ),
            body=b"{}",
        )
    )

    assert missing_read_csrf.status == 403
    assert _error_code(missing_read_csrf) == "ui.csrf_required"
    assert missing_mutation_origin.status == 403
    assert _error_code(missing_mutation_origin) == "ui.origin_required"
    assert wrong_mutation_origin.status == 403
    assert _error_code(wrong_mutation_origin) == "ui.origin_invalid"
    assert missing_mutation_csrf.status == 403
    assert _error_code(missing_mutation_csrf) == "ui.csrf_required"
    assert observed == []


def test_a_request_stuck_past_a_minute_logs_where_every_thread_is_once():
    # Source163 (P152L): reads and a chat waited 4.5 minutes on something that wrote no log row.
    events = []
    authority = FirstPartyUiSessionAuthority(("system:read",), audit_sink=events.append)
    issued = authority.issue_or_resume(None)
    admission = authority.authorize(cookie_token=issued.cookie_token, csrf_token=issued.csrf_token,
        request_id="request-slow", method="GET", path="/api/v1/echo", body_sha256=EMPTY_SHA256, request_bytes=0)
    authority.authorize(cookie_token=issued.cookie_token, csrf_token=issued.csrf_token, request_id="request-chat",
        method="GET", path="/api/v1/chat-stand-in", body_sha256=EMPTY_SHA256, request_bytes=0, chat_turn=True)
    started = authority._inflight["request-slow"][1]
    assert "request-chat" not in authority._inflight  # A chat turn is long by nature.
    assert authority.check_slow_requests(started + 59_000_000_000) is False
    # Source190: a busy server has more threads than the row lists; the slow request's own is never the one cut.
    park = threading.Event()
    parked = [threading.Thread(target=park.wait, name=f"parked-{index}", daemon=True) for index in range(60)]
    for thread in parked:
        thread.start()
    try:
        assert authority.check_slow_requests(started + 61_000_000_000) is True
    finally:
        park.set()
        for thread in parked:
            thread.join()
    row = [event for event in events if event["event_type"] == "ui.request.slow_threads"]
    assert len(row) == 1
    assert row[0]["details"]["slow_requests"] == [
        {"path": "/api/v1/echo", "age_s": 61, "thread": threading.current_thread().name}]
    mine = next(item for item in row[0]["details"]["threads"] if item["thread"] == threading.current_thread().name)
    assert mine["places"][0].startswith("first_party_ui.py:") and mine["places"][0].endswith("in check_slow_requests")
    assert authority.check_slow_requests(started + 200_000_000_000) is False  # At most one row per five minutes.
    authority.release(admission, outcome="completed", status=200)
    assert authority.check_slow_requests(started + 400_000_000_000) is False  # Nothing in flight.


def test_replay_and_request_identity_conflict_are_distinct():
    authority = FirstPartyUiSessionAuthority(("system:read",))
    issued = authority.issue_or_resume(
        None,
        now_monotonic_ns=1_000,
        now_wall_ns=2_000,
    )
    _authorize(
        authority,
        issued.cookie_token,
        issued.csrf_token,
        "request-one",
        now_monotonic_ns=1_001,
    )

    with pytest.raises(FirstPartyUiError) as replay:
        _authorize(
            authority,
            issued.cookie_token,
            issued.csrf_token,
            "request-one",
            now_monotonic_ns=1_002,
        )
    with pytest.raises(FirstPartyUiError) as conflict:
        _authorize(
            authority,
            issued.cookie_token,
            issued.csrf_token,
            "request-one",
            body_sha256=hashlib.sha256(b"different").hexdigest(),
            now_monotonic_ns=1_003,
        )

    assert replay.value.code == "ui.replay"
    assert replay.value.status == 409
    assert conflict.value.code == "ui.request_id_conflict"
    assert conflict.value.status == 409


def test_replay_fingerprint_includes_the_exact_query():
    authority = FirstPartyUiSessionAuthority(("system:read",))
    issued = authority.issue_or_resume(None, now_monotonic_ns=1_000, now_wall_ns=2_000)
    _authorize(
        authority,
        issued.cookie_token,
        issued.csrf_token,
        "query-request",
        query="after=1",
        now_monotonic_ns=1_001,
    )

    with pytest.raises(FirstPartyUiError) as conflict:
        _authorize(
            authority,
            issued.cookie_token,
            issued.csrf_token,
            "query-request",
            query="after=2",
            now_monotonic_ns=1_002,
        )

    assert conflict.value.code == "ui.request_id_conflict"


def test_replay_capacity_never_evicts_an_unexpired_identity():
    authority = FirstPartyUiSessionAuthority(
        ("system:read",), limits=FirstPartyUiLimits(max_replay_records=1)
    )
    issued = authority.issue_or_resume(None, now_monotonic_ns=1_000, now_wall_ns=2_000)
    admission = _authorize(
        authority,
        issued.cookie_token,
        issued.csrf_token,
        "retained-request",
        now_monotonic_ns=1_001,
    )
    authority.release(
        admission,
        outcome="completed",
        status=200,
        now_monotonic_ns=1_002,
    )

    with pytest.raises(FirstPartyUiError) as capacity:
        _authorize(
            authority,
            issued.cookie_token,
            issued.csrf_token,
            "new-request",
            now_monotonic_ns=1_003,
        )
    assert capacity.value.code == "ui.replay_capacity"

    with pytest.raises(FirstPartyUiError) as replay:
        _authorize(
            authority,
            issued.cookie_token,
            issued.csrf_token,
            "retained-request",
            now_monotonic_ns=1_004,
        )
    assert replay.value.code == "ui.replay"


def test_media_upload_quota_is_bounded_and_does_not_starve_normal_ui_reads():
    authority = FirstPartyUiSessionAuthority(
        ("vme:timeline",),
        limits=FirstPartyUiLimits(
            max_requests_per_window=1,
            max_request_bytes_per_window=1,
            max_upload_requests_per_window=2,
            max_upload_bytes_per_window=10,
        ),
    )
    issued = authority.issue_or_resume(None, now_monotonic_ns=1_000, now_wall_ns=2_000)

    def admitted(request_id, byte_count):
        return authority.authorize(
            cookie_token=issued.cookie_token, csrf_token=issued.csrf_token,
            request_id=request_id, method="POST", path="/api/v1/vme/media-upload",
            body_sha256=EMPTY_SHA256, request_bytes=byte_count,
            now_monotonic_ns=1_001,
        )

    first = admitted("upload-one", 6)
    authority.release(first, outcome="completed", status=200, duration_ms=1)
    with pytest.raises(FirstPartyUiError) as full:
        admitted("upload-two", 5)
    assert full.value.code == "ui.upload_byte_quota"
    normal = _authorize(
        authority, issued.cookie_token, issued.csrf_token, "normal-read",
        request_bytes=1, now_monotonic_ns=1_002,
    )
    authority.release(normal, outcome="completed", status=200, duration_ms=1)


def test_media_upload_replay_records_leave_room_for_normal_ui_requests():
    authority = FirstPartyUiSessionAuthority(
        ("vme:timeline",),
        limits=FirstPartyUiLimits(
            max_replay_records=4, max_upload_requests_per_window=4,
            max_upload_bytes_per_window=100,
        ),
    )
    issued = authority.issue_or_resume(None, now_monotonic_ns=1_000, now_wall_ns=2_000)

    def upload(request_id):
        return authority.authorize(
            cookie_token=issued.cookie_token, csrf_token=issued.csrf_token,
            request_id=request_id, method="POST", path="/api/v1/vme/media-upload",
            body_sha256=EMPTY_SHA256, request_bytes=1, now_monotonic_ns=1_001,
        )

    for index in range(3):
        authority.release(upload(f"upload-{index}"), outcome="completed", status=200, duration_ms=1)
    with pytest.raises(FirstPartyUiError) as upload_full:
        upload("upload-fourth")
    assert upload_full.value.code == "ui.upload_replay_capacity"

    normal = _authorize(
        authority, issued.cookie_token, issued.csrf_token, "normal-read",
        request_bytes=1, now_monotonic_ns=1_002,
    )
    authority.release(normal, outcome="completed", status=200, duration_ms=1)


def test_session_bootstrap_and_resume_have_independent_rate_limits():
    bootstrap_limited = FirstPartyUiSessionAuthority(
        ("system:read",),
        limits=FirstPartyUiLimits(max_bootstrap_requests_per_window=1),
    )
    bootstrap_limited.issue_or_resume(
        None, now_monotonic_ns=1_000, now_wall_ns=2_000
    )
    with pytest.raises(FirstPartyUiError) as bootstrap:
        bootstrap_limited.issue_or_resume(
            None, now_monotonic_ns=1_001, now_wall_ns=2_001
        )
    assert bootstrap.value.code == "ui.bootstrap_rate_limit"

    resume_limited = FirstPartyUiSessionAuthority(
        ("system:read",),
        limits=FirstPartyUiLimits(
            max_bootstrap_requests_per_window=3,
            max_session_resumes_per_window=1,
        ),
    )
    issued = resume_limited.issue_or_resume(
        None, now_monotonic_ns=1_000, now_wall_ns=2_000
    )
    resume_limited.issue_or_resume(
        issued.cookie_token, now_monotonic_ns=1_001, now_wall_ns=2_001
    )
    with pytest.raises(FirstPartyUiError) as resume:
        resume_limited.issue_or_resume(
            issued.cookie_token, now_monotonic_ns=1_002, now_wall_ns=2_002
        )
    assert resume.value.code == "ui.session_resume_rate_limit"


def test_session_expiry_audit_is_payload_free_and_distinguishes_the_reason():
    events = []
    authority = FirstPartyUiSessionAuthority(
        ("system:read",),
        limits=FirstPartyUiLimits(
            idle_timeout_ns=10,
            max_lifetime_ns=100,
        ),
        audit_sink=lambda event: events.append(dict(event)),
    )
    idle_session = authority.issue_or_resume(
        None,
        now_monotonic_ns=1_000,
        now_wall_ns=2_000,
    )
    absolute_session = authority.issue_or_resume(
        idle_session.cookie_token,
        now_monotonic_ns=1_010,
        now_wall_ns=2_010,
    )
    admission = _authorize(
        authority,
        absolute_session.cookie_token,
        absolute_session.csrf_token,
        "absolute-expiry",
        now_monotonic_ns=1_011,
    )

    with pytest.raises(FirstPartyUiError) as expired:
        _authorize(
            authority,
            absolute_session.cookie_token,
            absolute_session.csrf_token,
            "after-absolute-expiry",
            now_monotonic_ns=1_110,
        )

    expiry_events = [
        event for event in events if event["event_type"] == "ui.session.expired"
    ]
    assert expired.value.code == "ui.session_expired"
    assert admission.cancel_event.is_set()
    assert [event["details"] for event in expiry_events] == [
        {"reason": "idle"},
        {"reason": "absolute"},
    ]
    assert [event["session_id"] for event in expiry_events] == [
        idle_session.session_id,
        absolute_session.session_id,
    ]
    assert all(event["request_id"] is None for event in expiry_events)
    serialized = json.dumps(expiry_events, sort_keys=True)
    assert idle_session.cookie_token not in serialized
    assert idle_session.csrf_token not in serialized
    assert absolute_session.cookie_token not in serialized
    assert absolute_session.csrf_token not in serialized


def test_admission_deadline_is_clamped_to_the_session_absolute_expiry():
    authority = FirstPartyUiSessionAuthority(
        ("system:read",),
        limits=FirstPartyUiLimits(
            idle_timeout_ns=500_000_000,
            max_lifetime_ns=1_000_000_000,
        ),
    )
    issued = authority.issue_or_resume(
        None,
        now_monotonic_ns=1_000_000_000,
        now_wall_ns=2_000_000_000,
    )

    admission = _authorize(
        authority,
        issued.cookie_token,
        issued.csrf_token,
        "clamped-deadline",
        timeout_ms=10_000,
        now_monotonic_ns=1_100_000_000,
    )

    assert admission.deadline_monotonic_ns == 2_000_000_000


def test_session_capacity_rate_and_concurrency_bounds_release_cleanly():
    capacity_authority = FirstPartyUiSessionAuthority(
        ("system:read",),
        limits=FirstPartyUiLimits(max_sessions=1),
    )
    capacity_authority.issue_or_resume(
        None,
        now_monotonic_ns=1_000,
        now_wall_ns=2_000,
    )
    with pytest.raises(FirstPartyUiError) as capacity:
        capacity_authority.issue_or_resume(
            None,
            now_monotonic_ns=1_001,
            now_wall_ns=2_001,
        )
    assert capacity.value.code == "ui.session_capacity"
    assert capacity.value.status == 429

    rate_authority = FirstPartyUiSessionAuthority(
        ("system:read",),
        limits=FirstPartyUiLimits(
            max_requests_per_window=1,
            max_concurrent_requests=2,
        ),
    )
    rate_session = rate_authority.issue_or_resume(
        None,
        now_monotonic_ns=2_000,
        now_wall_ns=3_000,
    )
    _authorize(
        rate_authority,
        rate_session.cookie_token,
        rate_session.csrf_token,
        "rate-one",
        now_monotonic_ns=2_001,
    )
    with pytest.raises(FirstPartyUiError) as rate:
        _authorize(
            rate_authority,
            rate_session.cookie_token,
            rate_session.csrf_token,
            "rate-two",
            now_monotonic_ns=2_002,
        )
    assert rate.value.code == "ui.rate_limit"
    assert rate.value.status == 429

    concurrency_authority = FirstPartyUiSessionAuthority(
        ("system:read",),
        limits=FirstPartyUiLimits(
            max_requests_per_window=10,
            max_concurrent_requests=1,
        ),
    )
    concurrent_session = concurrency_authority.issue_or_resume(
        None,
        now_monotonic_ns=3_000,
        now_wall_ns=4_000,
    )
    admission = _authorize(
        concurrency_authority,
        concurrent_session.cookie_token,
        concurrent_session.csrf_token,
        "concurrent-one",
        now_monotonic_ns=3_001,
    )
    with pytest.raises(FirstPartyUiError) as concurrent:
        _authorize(
            concurrency_authority,
            concurrent_session.cookie_token,
            concurrent_session.csrf_token,
            "concurrent-two",
            now_monotonic_ns=3_002,
        )
    assert concurrent.value.code == "ui.concurrent_limit"
    assert concurrent.value.status == 429

    concurrency_authority.release(admission, outcome="completed", status=200)
    replacement = _authorize(
        concurrency_authority,
        concurrent_session.cookie_token,
        concurrent_session.csrf_token,
        "concurrent-three",
        now_monotonic_ns=3_003,
    )
    assert replacement.request_id == "concurrent-three"


def test_chat_turns_leave_the_pages_request_slots_free():
    authority = FirstPartyUiSessionAuthority(
        ("system:read",),
        limits=FirstPartyUiLimits(max_requests_per_window=40, max_concurrent_requests=2),
    )
    session = authority.issue_or_resume(None, now_monotonic_ns=1_000, now_wall_ns=2_000)

    def admit(name, *, chat_turn=False):
        return authority.authorize(
            cookie_token=session.cookie_token, csrf_token=session.csrf_token, request_id=name, method="GET",
            path="/api/v1/echo", body_sha256=EMPTY_SHA256, request_bytes=0, chat_turn=chat_turn, now_monotonic_ns=1_001,
        )

    chats = [admit(f"chat-{index}", chat_turn=True) for index in range(5)]
    plain = [admit("plain-1"), admit("plain-2")]
    with pytest.raises(FirstPartyUiError) as full:
        admit("plain-3")
    assert full.value.code == "ui.concurrent_limit"
    assert admit("chat-past-a-full-page", chat_turn=True).chat_turn is True
    authority.release(plain[0], outcome="completed", status=200)
    assert admit("plain-4").chat_turn is False
    record = next(iter(authority._sessions.values()))
    assert (record.active_requests, record.chat_turns) == (8, 6)
    for admission in chats:
        authority.release(admission, outcome="completed", status=200)
    assert (record.active_requests, record.chat_turns) == (3, 1)


def test_a_session_with_a_running_chat_does_not_expire_as_idle():
    authority = FirstPartyUiSessionAuthority(("system:read",))
    session = authority.issue_or_resume(None, now_monotonic_ns=1_000, now_wall_ns=2_000)
    admission = authority.authorize(
        cookie_token=session.cookie_token, csrf_token=session.csrf_token, request_id="chat", method="GET",
        path="/api/v1/echo", body_sha256=EMPTY_SHA256, request_bytes=0, chat_turn=True, now_monotonic_ns=1_001,
    )
    record = next(iter(authority._sessions.values()))
    later = 1_001 + authority.limits.idle_timeout_ns + 1
    assert authority._expiration_reason(record, later) is None
    authority.release(admission, outcome="completed", status=200, now_monotonic_ns=1_002)
    assert authority._expiration_reason(record, later + 2) == "idle"


def test_revoke_and_revoke_all_immediately_invalidate_sessions():
    authority = FirstPartyUiSessionAuthority(
        ("system:read",),
        limits=FirstPartyUiLimits(max_sessions=3),
    )
    first = authority.issue_or_resume(
        None,
        now_monotonic_ns=1_000,
        now_wall_ns=2_000,
    )
    second = authority.issue_or_resume(
        None,
        now_monotonic_ns=1_001,
        now_wall_ns=2_001,
    )

    assert authority.revoke(first.cookie_token, reason="test") is True
    assert authority.revoke(first.cookie_token, reason="test") is False
    with pytest.raises(FirstPartyUiError) as revoked:
        _authorize(
            authority,
            first.cookie_token,
            first.csrf_token,
            "revoked-request",
            now_monotonic_ns=1_002,
        )
    assert revoked.value.status == 401

    assert authority.revoke_all(reason="server_shutdown") == 1
    assert authority.active_session_count == 0
    with pytest.raises(FirstPartyUiError) as all_revoked:
        _authorize(
            authority,
            second.cookie_token,
            second.csrf_token,
            "all-revoked-request",
            now_monotonic_ns=1_003,
        )
    assert all_revoked.value.status == 401


def test_stream_receiver_disconnect_sets_request_cancellation():
    observed = {}

    def stream_handler(context, _payload, emit):
        accepted = emit(
            ApplicationServiceStreamEvent(1, "content.delta", {"delta": "x"})
        )
        observed["accepted"] = accepted
        observed["cancelled"] = context.cancelled()
        return {}

    adapter, _authority, _calls = _composition(stream_handler=stream_handler)
    _response, issued, token = _open_session(adapter)
    headers = _service_headers(
        token,
        issued["csrf_token"],
        "stream-disconnect",
        mutation=True,
    )
    headers["Accept"] = "text/event-stream"

    response = adapter.handle_stream(
        _request(
            "POST",
            "/api/ui/v1/stream",
            headers=headers,
            body=b"{}",
        ),
        lambda _event: False,
    )

    assert response.status == 409
    assert _error_code(response) == "capability.stream_disconnected"
    assert observed == {"accepted": False, "cancelled": True}


def test_a_chat_page_letting_go_of_its_stream_is_no_rejection(monkeypatch):
    monkeypatch.setattr("agent_rocko.first_party_ui.HOST_OWNED_STREAMS", frozenset({"system.stream"}))
    # 3246c97: the audit outcome is read through application_services.quiet_answer, which reads its own set.
    monkeypatch.setattr("agent_rocko.application_services.HOST_OWNED_STREAMS", frozenset({"system.stream"}))
    audits = []

    def stream_handler(_context, _payload, emit):
        emit(ApplicationServiceStreamEvent(1, "content.delta", {"delta": "x"}))
        return {}

    adapter, _authority, _calls = _composition(stream_handler=stream_handler, audit_sink=audits.append)
    _response, issued, token = _open_session(adapter)
    headers = _service_headers(token, issued["csrf_token"], "stream-released", mutation=True)
    headers["Accept"] = "text/event-stream"
    response = adapter.handle_stream(_request("POST", "/api/ui/v1/stream", headers=headers, body=b"{}"), lambda _event: False)
    assert response.status == 409
    assert [row["outcome"] for row in audits if row["event_type"] == "ui.request.completed"] == ["completed"]


def test_a_person_stopping_a_chat_is_no_rejection_and_a_real_conflict_still_is(monkeypatch):
    monkeypatch.setattr("agent_rocko.first_party_ui.HOST_OWNED_STREAMS", frozenset({"system.stream"}))
    # 3246c97: the audit outcome is read through application_services.quiet_answer, which reads its own set.
    monkeypatch.setattr("agent_rocko.application_services.HOST_OWNED_STREAMS", frozenset({"system.stream"}))
    for code, expected in (("orchestrators.chat.stopped", "completed"), ("orchestrators.chat.conflict", "rejected")):
        audits = []

        def stream_handler(_context, _payload, _emit, code=code):
            raise ApplicationServiceError(code, "Ended", status=409)

        adapter, _authority, _calls = _composition(stream_handler=stream_handler, audit_sink=audits.append)
        _response, issued, token = _open_session(adapter)
        headers = _service_headers(token, issued["csrf_token"], "stream-ended", mutation=True)
        headers["Accept"] = "text/event-stream"
        response = adapter.handle_stream(_request("POST", "/api/ui/v1/stream", headers=headers, body=b"{}"), lambda _event: True)
        assert response.status == 409
        assert [row["outcome"] for row in audits if row["event_type"] == "ui.request.completed"] == [expected]


def test_revoke_all_cancels_an_active_stream():
    started = threading.Event()
    observed = {}

    def stream_handler(context, _payload, emit):
        started.set()
        observed["cancelled"] = context.cancel_event.wait(0.5)
        emit(ApplicationServiceStreamEvent(1, "content.delta", {"delta": "x"}))
        return {}

    adapter, authority, _calls = _composition(stream_handler=stream_handler)
    _response, issued, token = _open_session(adapter)
    headers = _service_headers(
        token,
        issued["csrf_token"],
        "stream-revoke",
        mutation=True,
    )
    headers["Accept"] = "text/event-stream"
    response_box = {}

    def invoke_stream():
        response_box["response"] = adapter.handle_stream(
            _request(
                "POST",
                "/api/ui/v1/stream",
                headers=headers,
                body=b"{}",
            ),
            lambda _event: True,
        )

    thread = threading.Thread(target=invoke_stream, daemon=True)
    thread.start()
    assert started.wait(1)

    assert authority.revoke_all(reason="server_shutdown") == 1
    thread.join(2)

    assert not thread.is_alive()
    assert observed["cancelled"] is True
    assert response_box["response"].status == 409
    assert _error_code(response_box["response"]) == "capability.cancelled"


def test_native_response_requires_browser_posture_and_cookie_but_not_csrf(
    monkeypatch,
):
    now_ns = 1_000_000_000
    monkeypatch.setattr(
        "agent_rocko.first_party_ui.time.monotonic_ns", lambda: now_ns
    )
    limits = FirstPartyUiLimits(native_media_timeout_ms=120_000)
    adapter, _authority, _observed = _composition(limits=limits)
    _response, _issued, token = _open_session(adapter)
    headers = {
        "Host": HOST,
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Dest": "audio",
        "Cookie": f"{FIRST_PARTY_UI_COOKIE_NAME}={token}",
    }
    request = _request(
        "GET",
        "/api/ui/v1/assets/asset-one/content",
        headers=headers,
    )

    with adapter.admit_native_response(
        request,
        expected_capability_id="assets.content",
    ) as admission:
        assert admission.capability_id == "assets.content"
        assert admission.payload == {"asset_id": "asset-one"}
        assert admission.context.principal.authenticated is True
        assert admission.context.principal.remote is False
        assert admission.context.deadline_monotonic_ns == (
            now_ns + limits.native_media_timeout_ms * 1_000_000
        )

    missing_cookie_headers = {
        name: value for name, value in headers.items() if name != "Cookie"
    }
    with pytest.raises(FirstPartyUiError) as missing_cookie:
        with adapter.admit_native_response(
            _request(
                "GET",
                "/api/ui/v1/assets/asset-one/content",
                headers=missing_cookie_headers,
            ),
            expected_capability_id="assets.content",
        ):
            pass
    assert missing_cookie.value.status == 401

    cross_site_headers = dict(headers)
    cross_site_headers["Sec-Fetch-Site"] = "cross-site"
    with pytest.raises(FirstPartyUiError) as cross_site:
        with adapter.admit_native_response(
            _request(
                "GET",
                "/api/ui/v1/assets/asset-one/content",
                headers=cross_site_headers,
            ),
            expected_capability_id="assets.content",
        ):
            pass
    assert cross_site.value.code == "ui.fetch_site_invalid"

    invalid_marker_headers = dict(headers)
    invalid_marker_headers[FIRST_PARTY_UI_MARKER_HEADER] = "0"
    with pytest.raises(FirstPartyUiError) as invalid_marker:
        with adapter.admit_native_response(
            _request(
                "GET",
                "/api/ui/v1/assets/asset-one/content",
                headers=invalid_marker_headers,
            ),
            expected_capability_id="assets.content",
        ):
            pass
    assert invalid_marker.value.code == "ui.marker_required"


def test_native_response_rejects_malformed_query_as_a_safe_ui_error():
    adapter, _authority, _observed = _composition()
    _response, _issued, token = _open_session(adapter)
    headers = {
        "Host": HOST,
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Dest": "audio",
        "Cookie": f"{FIRST_PARTY_UI_COOKIE_NAME}={token}",
    }

    with pytest.raises(FirstPartyUiError) as malformed:
        with adapter.admit_native_response(
            _request(
                "GET",
                "/api/ui/v1/assets/asset-one/content",
                headers=headers,
                query="broken-query-field",
            ),
            expected_capability_id="assets.content",
        ):
            pass

    assert malformed.value.code == "ui.invalid_request"
    assert malformed.value.status == 400


def test_native_disconnect_overrides_an_earlier_success_report():
    events = []
    adapter, _authority, _observed = _composition(
        audit_sink=lambda event: events.append(dict(event))
    )
    _response, _issued, token = _open_session(adapter)
    headers = {
        "Host": HOST,
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Dest": "audio",
        "Cookie": f"{FIRST_PARTY_UI_COOKIE_NAME}={token}",
    }

    with pytest.raises(ConnectionAbortedError):
        with adapter.admit_native_response(
            _request(
                "GET",
                "/api/ui/v1/assets/asset-one/content",
                headers=headers,
            ),
            expected_capability_id="assets.content",
        ) as admission:
            admission.report_response(206, "completed")
            raise ConnectionAbortedError("client closed")

    completed = [
        event
        for event in events
        if event["event_type"] == "ui.request.completed"
    ]
    assert len(completed) == 1
    assert completed[0]["details"]["status"] == 499
    assert completed[0]["outcome"] == "disconnected"


def test_duplicate_security_headers_are_rejected_before_projection():
    with pytest.raises(FirstPartyUiError) as duplicate:
        validate_unique_first_party_ui_headers(
            {
                "host": [HOST, HOST],
                "cookie": [],
                "origin": [],
            }
        )

    assert duplicate.value.code == "ui.duplicate_security_header"
    assert duplicate.value.status == 400

    with pytest.raises(FirstPartyUiError) as duplicate_destination:
        validate_unique_first_party_ui_headers(
            {"sec-fetch-dest": ["audio", "video"]}
        )
    assert duplicate_destination.value.code == "ui.duplicate_security_header"


@pytest.mark.parametrize("path,action,timeout,csrf,expected", [
    ("/components/actions", "pack_acquire", 1_800_000, True, 200),
    ("/components/actions", "pack_acquire", 1_800_001, True, 400),
    ("/components/actions", "pack_install", 1_800_000, True, 400),
    ("/echo", "pack_acquire", 1_800_000, True, 400),
    ("/components/actions", "pack_acquire", 1_800_000, False, 403),
])
def test_pack_download_long_timeout_is_action_scoped(path, action, timeout, csrf, expected):
    import time

    adapter, authority, observed = _composition()
    _response, session, token = _open_session(adapter)
    headers = _service_headers(token, session["csrf_token"] if csrf else None,
                               "long-download", mutation=True)
    headers["X-Agent-Rocko-Timeout-Ms"] = str(timeout)
    before = time.monotonic_ns()
    response = adapter.handle(_request("POST", "/api/ui/v1" + path,
        headers=headers, body=json.dumps({"action": action, "timeout_seconds": 1795}).encode()))
    assert response.status == expected
    if expected == 200:
        context, payload = observed[0]
        assert payload["action"] == "pack_acquire"
        assert context.deadline_monotonic_ns >= before + 1_795_000_000_000
        assert context.principal.authenticated
        assert "components:manage" in context.principal.scopes
    else:
        assert observed == []
    assert authority.limits.max_timeout_ms == 900_000
