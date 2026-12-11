from __future__ import annotations

import json
import ssl
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_service_http import (
    MAX_APPLICATION_SERVICE_HEADER_BYTES,
    ApplicationServiceHttpAdapter,
    ApplicationServiceHttpRequest,
    application_service_http_json_response,
    validate_unique_security_headers,
)
from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
    ApplicationServiceRoute,
    ApplicationServiceStreamEvent,
    build_application_service_registry,
)
from agent_rocko.bounded_json import BoundedJsonError
from agent_rocko.remote_ingress import (
    RemoteIngressAuthority,
    RemoteIngressBindPolicy,
    RemoteIngressError,
    RemoteIngressLimits,
)


ROOT = Path(__file__).resolve().parents[2]


def _headers(token, request_id="request-one", **changes):
    values = {
        "Authorization": f"Bearer {token}",
        "X-Agent-Rocko-Request-Id": request_id,
        "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
    }
    values.update(changes)
    return values


def _request(token, **changes):
    request_id = changes.pop("request_id", "request-one")
    values = {
        "method": "GET",
        "path": "/api/v1/capabilities",
        "query": "",
        "headers": _headers(token, request_id),
        "body": b"",
        "peer_host": "127.0.0.1",
    }
    values.update(changes)
    return ApplicationServiceHttpRequest(**values)


def _composition(tmp_path, scopes=("capabilities:read",)):
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    issued = authority.issue_credential(
        "client.one",
        "operator-one",
        scopes,
    )
    registry = build_application_service_registry()
    adapter = ApplicationServiceHttpAdapter(
        registry,
        authority,
        RemoteIngressBindPolicy(),
    )
    return adapter, issued.bearer_token


def _native_composition(tmp_path, events):
    authority = RemoteIngressAuthority(
        tmp_path / "native-ingress.sqlite3",
        audit_sink=lambda event: events.append(dict(event)),
    )
    issued = authority.issue_credential(
        "native.client",
        "native-operator",
        ("artifacts:read",),
    )
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "artifacts.content",
            "Authorize one native artifact response.",
            routes=(
                ApplicationServiceRoute(
                    "GET", "/api/v1/artifacts/{artifact_id}/content"
                ),
            ),
            required_scopes=("artifacts:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus(
            "artifacts.content", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    return (
        ApplicationServiceHttpAdapter(
            registry,
            authority,
            RemoteIngressBindPolicy(),
        ),
        issued.bearer_token,
    )


def _completed_audit(events):
    return [
        event for event in events if event["event_type"] == "ingress.request.completed"
    ]


def test_http_json_response_uses_the_same_utf8_encoding_as_service_bounds():
    response = application_service_http_json_response(
        200,
        {"content": "Rocko says: café 你好"},
        request_id="unicode-response",
    )
    assert response.body == json.dumps(
        {"content": "Rocko says: café 你好"},
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    assert b"\\u00e9" not in response.body


def test_authenticated_discovery_uses_shared_registry_and_safe_http_result(tmp_path):
    adapter, token = _composition(tmp_path)
    response = adapter.handle(_request(token, query="include_unavailable=false"))
    value = json.loads(response.body)

    assert response.status == 200
    assert response.headers["X-Agent-Rocko-API-Version"] == "v1"
    assert value["capability_id"] == "capabilities.discover"
    assert value["result"]["capabilities"][0]["capability_id"] == (
        "capabilities.discover"
    )
    assert value["result"]["capabilities"][0]["authorized"] is True


def test_ordinary_context_receives_credential_revocation_cancellation(tmp_path):
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    token = authority.issue_credential(
        "client.one", "operator-one", ("system:read",)
    ).bearer_token
    registry = ApplicationServiceRegistry()

    def read_status(context, _payload):
        assert context.cancelled() is False
        authority.revoke_credential("client.one")
        return {"cancelled": context.cancelled()}

    registry.register(
        ApplicationServiceDefinition(
            "system.read",
            "Read cancellation propagation.",
            routes=(ApplicationServiceRoute("GET", "/api/v1/system/status"),),
            required_scopes=("system:read",),
        ),
        read_status,
        lambda: ApplicationCapabilityStatus(
            "system.read", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    adapter = ApplicationServiceHttpAdapter(
        registry, authority, RemoteIngressBindPolicy()
    )

    response = adapter.handle(_request(token, path="/api/v1/system/status"))

    assert response.status == 200
    assert json.loads(response.body)["result"] == {"cancelled": True}


def test_get_query_projection_uses_explicit_scalar_and_array_types(tmp_path):
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    issued = authority.issue_credential(
        "client.one",
        "operator-one",
        (
            "artifacts:read",
            "canvases:read",
            "components:read",
            "observability:read",
            "orchestrators:read",
            "product-state:read",
            "resources:read",
            "settings:read",
        ),
    )
    observed = []
    registry = ApplicationServiceRegistry()
    for capability_id, route, scope in (
        ("artifacts.read", "/api/v1/artifacts/curation", "artifacts:read"),
        (
            "observability.read",
            "/api/v1/observability",
            "observability:read",
        ),
        ("components.read", "/api/v1/components", "components:read"),
        ("orchestrators.read", "/api/v1/orchestrators", "orchestrators:read"),
        ("product.state", "/api/v1/product/state", "product-state:read"),
        (
            "product.state.supplemental",
            "/api/v1/product/state/supplemental",
            "product-state:read",
        ),
        ("resources.read", "/api/v1/resources", "resources:read"),
        ("settings.read", "/api/v1/settings", "settings:read"),
        ("canvases.read", "/api/v1/canvases", "canvases:read"),
    ):
        registry.register(
            ApplicationServiceDefinition(
                capability_id,
                "Read typed query input.",
                routes=(ApplicationServiceRoute("GET", route),),
                required_scopes=(scope,),
            ),
            lambda _context, payload: observed.append(dict(payload)) or dict(payload),
            lambda capability_id=capability_id: ApplicationCapabilityStatus(
                capability_id, "available", "ready", "verified", True
            ),
        )
    registry.freeze()
    adapter = ApplicationServiceHttpAdapter(
        registry, authority, RemoteIngressBindPolicy()
    )

    artifacts = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/artifacts/curation",
            query=(
                "action=curation_page&limit=25&pinned=true&"
                "expected_artifact_inventory_revision=2&expected_curation_revision=0"
            ),
            headers=_headers(issued.bearer_token, "typed-artifact-curation"),
        )
    )
    observability = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/observability",
            query="action=events&after_sequence=0&limit=100&since_ns=1",
            headers=_headers(issued.bearer_token, "typed-observability"),
        )
    )
    components = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/components",
            query=(
                "action=plan&component_ids=one&component_ids=two&"
                "confirm_expensive=false"
            ),
            headers=_headers(issued.bearer_token, "typed-components"),
        )
    )
    orchestrators = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/orchestrators",
            query=(
                "action=overview&capsule_id=rocko&operation_ids=operation-one&"
                "operation_ids=operation-two"
            ),
            headers=_headers(issued.bearer_token, "typed-orchestrators"),
        )
    )
    product_state = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/product/state",
            query=("supplemental_provider=optional-components&supplemental_limit=25"),
            headers=_headers(issued.bearer_token, "typed-product-state"),
        )
    )
    supplemental_state = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/product/state/supplemental",
            query="provider_id=optional-components&limit=25",
            headers=_headers(issued.bearer_token, "typed-supplemental-state"),
        )
    )
    resources = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/resources",
            query="action=events&after_sequence=0&limit=25",
            headers=_headers(issued.bearer_token, "typed-resources"),
        )
    )
    settings = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/settings",
            query=(
                "view=events&scopes=app%3Aagent-rocko&scopes=user%3Aoperator-one&"
                "after_sequence=0&limit=25"
            ),
            headers=_headers(issued.bearer_token, "typed-settings"),
        )
    )
    canvases = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/canvases",
            query="action=directory&owner_capsule_id=rocko&limit=25&include_deleted=false",
            headers=_headers(issued.bearer_token, "typed-canvases"),
        )
    )
    invalid = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/observability",
            query="action=events&after_sequence=-1",
            headers=_headers(issued.bearer_token, "invalid-integer"),
        )
    )

    assert artifacts.status == 200
    assert observability.status == 200
    assert components.status == 200
    assert orchestrators.status == 200
    assert product_state.status == 200
    assert supplemental_state.status == 200
    assert resources.status == 200
    assert settings.status == 200
    assert canvases.status == 200
    assert observed == [
        {
            "action": "curation_page",
            "limit": 25,
            "pinned": True,
            "expected_artifact_inventory_revision": 2,
            "expected_curation_revision": 0,
        },
        {"action": "events", "after_sequence": 0, "limit": 100, "since_ns": 1},
        {
            "action": "plan",
            "component_ids": ("one", "two"),
            "confirm_expensive": False,
        },
        {
            "action": "overview",
            "capsule_id": "rocko",
            "operation_ids": ("operation-one", "operation-two"),
        },
        {
            "supplemental_provider": "optional-components",
            "supplemental_limit": 25,
        },
        {"provider_id": "optional-components", "limit": 25},
        {"action": "events", "after_sequence": 0, "limit": 25},
        {
            "view": "events",
            "scopes": ("app:agent-rocko", "user:operator-one"),
            "after_sequence": 0,
            "limit": 25,
        },
        {
            "action": "directory",
            "owner_capsule_id": "rocko",
            "limit": 25,
            "include_deleted": False,
        },
    ]
    assert invalid.status == 400
    assert len(observed) == 9


def test_missing_token_stale_timestamp_replay_and_wrong_version_are_deterministic(
    tmp_path,
):
    adapter, token = _composition(tmp_path)
    missing = adapter.handle(_request(token, headers={}))
    assert missing.status == 400
    assert json.loads(missing.body)["error"]["code"] == "ingress.header_required"

    stale = adapter.handle(
        _request(
            token,
            headers=_headers(
                token,
                request_id="request-stale",
                **{"X-Agent-Rocko-Timestamp-Ns": "1"},
            ),
        )
    )
    assert stale.status == 408

    request = _request(token, request_id="request-replay")
    assert adapter.handle(request).status == 200
    replay = adapter.handle(request)
    assert replay.status == 409
    assert json.loads(replay.body)["error"]["code"] == "ingress.replay"

    wrong = adapter.handle(
        _request(token, path="/api/v2/capabilities", headers=_headers(token, "wrong"))
    )
    assert wrong.status == 404
    assert json.loads(wrong.body)["error"]["code"] == "ingress.version_invalid"


def test_scope_enforcement_and_invalid_json_happen_on_same_service_path(tmp_path):
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    issued = authority.issue_credential(
        "client.one",
        "operator-one",
        ("capabilities:read",),
    )
    calls = []
    definition = ApplicationServiceDefinition(
        "tts.synthesize",
        "Synthesize speech.",
        routes=(ApplicationServiceRoute("POST", "/api/v1/tts/synthesis"),),
        required_scopes=("tts:invoke",),
        execution_boundaries=("private_worker",),
        operation_modes=("job",),
    )
    registry = ApplicationServiceRegistry()
    registry.register(
        definition,
        lambda _context, payload: calls.append(dict(payload)) or {"accepted": True},
        lambda: ApplicationCapabilityStatus(
            "tts.synthesize", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    adapter = ApplicationServiceHttpAdapter(
        registry, authority, RemoteIngressBindPolicy()
    )
    denied = adapter.handle(
        _request(
            issued.bearer_token,
            method="POST",
            path="/api/v1/tts/synthesis",
            headers=_headers(
                issued.bearer_token,
                "request-denied",
                **{"Content-Type": "application/json"},
            ),
            body=b'{"text":"hello"}',
        )
    )
    assert denied.status == 403
    assert json.loads(denied.body)["error"]["code"] == "capability.forbidden"
    assert calls == []

    malformed = adapter.handle(
        _request(
            issued.bearer_token,
            method="POST",
            path="/api/v1/tts/synthesis",
            headers=_headers(
                issued.bearer_token,
                "request-malformed",
                **{"Content-Type": "application/json"},
            ),
            body=b"{",
        )
    )
    assert malformed.status == 400
    assert calls == []


def test_path_parameters_are_strictly_decoded_and_collisions_are_rejected(tmp_path):
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    issued = authority.issue_credential(
        "client.one", "operator-one", ("operations:read",)
    )
    observed = []
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "operations.read",
            "Read an operation.",
            routes=(
                ApplicationServiceRoute("GET", "/api/v1/operations/{operation_id}"),
            ),
            required_scopes=("operations:read",),
        ),
        lambda _context, payload: observed.append(dict(payload)) or dict(payload),
        lambda: ApplicationCapabilityStatus(
            "operations.read", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    adapter = ApplicationServiceHttpAdapter(
        registry, authority, RemoteIngressBindPolicy()
    )
    response = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/operations/operation-%CE%B1",
            query="detail=summary",
            headers=_headers(issued.bearer_token, "request-path"),
        )
    )
    assert response.status == 200
    assert observed == [{"operation_id": "operation-α", "detail": "summary"}]

    collision = adapter.handle(
        _request(
            issued.bearer_token,
            path="/api/v1/operations/operation-2",
            query="operation_id=other",
            headers=_headers(issued.bearer_token, "request-collision"),
        )
    )
    assert collision.status == 400


def test_transport_body_and_duplicate_security_header_bounds_fail_before_dispatch(
    tmp_path,
):
    adapter, token = _composition(tmp_path)
    insecure = ApplicationServiceHttpAdapter(
        adapter.registry,
        adapter.authority,
        RemoteIngressBindPolicy.trusted_reverse_proxy("p" * 32),
    ).handle(_request(token, request_id="request-insecure"))
    assert insecure.status == 403

    assert adapter.request_body_limit("GET", "/api/v1/capabilities") == 65536
    oversized = adapter.handle(
        _request(
            token,
            method="GET",
            body=b"x" * 65537,
            headers=_headers(token, "request-large"),
        )
    )
    assert oversized.status == 413

    with pytest.raises(RemoteIngressError) as duplicate:
        validate_unique_security_headers(
            {"authorization": ["Bearer one", "Bearer two"]}
        )
    assert duplicate.value.code == "ingress.duplicate_security_header"

    for selector in ("range", "if-none-match"):
        with pytest.raises(RemoteIngressError) as duplicate_selector:
            validate_unique_security_headers({selector: ["first", "second"]})
        assert duplicate_selector.value.code == ("ingress.duplicate_security_header")
    validate_unique_security_headers({"range": ["bytes=0-3"], "if-none-match": []})
    with pytest.raises(RemoteIngressError) as oversized_headers:
        validate_unique_security_headers(
            {
                "x-fill": [
                    "x" * (MAX_APPLICATION_SERVICE_HEADER_BYTES // 2),
                    "y" * (MAX_APPLICATION_SERVICE_HEADER_BYTES // 2),
                ]
            }
        )
    assert oversized_headers.value.code == "ingress.headers_too_large"
    assert oversized_headers.value.status == 431


def test_public_success_error_and_credential_shapes_validate_against_packaged_schemas(
    tmp_path,
):
    adapter, token = _composition(tmp_path)
    response_schema = json.loads(
        (
            ROOT / "contracts/product/application-service-http-response.schema.json"
        ).read_text()
    )
    credential_schema = json.loads(
        (ROOT / "contracts/product/remote-ingress-credential.schema.json").read_text()
    )
    Draft202012Validator.check_schema(response_schema)
    Draft202012Validator.check_schema(credential_schema)

    success = json.loads(adapter.handle(_request(token)).body)
    error = json.loads(
        adapter.handle(
            _request(token, path="/api/v2/capabilities", request_id="wrong")
        ).body
    )
    Draft202012Validator(response_schema).validate(success)
    Draft202012Validator(response_schema).validate(error)

    credential = adapter.authority.list_credentials()[0].as_dict()
    listed = {"schema_version": 1, "credentials": [credential]}
    Draft202012Validator(credential_schema).validate(credential)
    Draft202012Validator(credential_schema).validate(listed)


def test_authenticated_streaming_emits_ordered_events_without_buffering(tmp_path):
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    token = authority.issue_credential(
        "client.one", "operator-one", ("harness:chat",)
    ).bearer_token
    registry = ApplicationServiceRegistry()

    def stream_handler(_context, payload, emit):
        assert emit(
            ApplicationServiceStreamEvent(
                1, "content.delta", {"delta": payload["prompt"][:1]}
            )
        )
        assert emit(
            ApplicationServiceStreamEvent(
                2, "content.delta", {"delta": payload["prompt"][1:]}
            )
        )
        return {"finish_reason": "stop"}

    registry.register(
        ApplicationServiceDefinition(
            "harness.chat",
            "Stream one chat turn.",
            routes=(ApplicationServiceRoute("POST", "/api/v1/harness/chat"),),
            required_scopes=("harness:chat",),
            execution_boundaries=("external_provider",),
            operation_modes=("streaming",),
        ),
        lambda _context, _payload: {},
        lambda: ApplicationCapabilityStatus(
            "harness.chat", "available", "ready", "verified", True
        ),
        stream_handler,
    )
    registry.freeze()
    adapter = ApplicationServiceHttpAdapter(
        registry, authority, RemoteIngressBindPolicy()
    )
    events = []
    request = _request(
        token,
        method="POST",
        path="/api/v1/harness/chat",
        body=b'{"prompt":"hello"}',
        headers=_headers(
            token,
            "request-stream",
            **{
                "Accept": "text/event-stream",
                "Content-Type": "application/json",
            },
        ),
    )
    response = adapter.handle_stream(
        request, lambda event: events.append(event.as_dict()) or True
    )

    assert response.status == 200
    assert [event["sequence"] for event in events] == [1, 2]
    assert json.loads(response.body)["result"] == {"finish_reason": "stop"}


def test_stream_accept_and_disconnect_fail_closed(tmp_path):
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    token = authority.issue_credential(
        "client.one", "operator-one", ("harness:chat",)
    ).bearer_token
    registry = ApplicationServiceRegistry()

    def stream_handler(context, _payload, emit):
        assert context.cancelled() is False
        emit(ApplicationServiceStreamEvent(1, "content.delta", {"delta": "x"}))
        assert context.cancelled() is True
        return {}

    registry.register(
        ApplicationServiceDefinition(
            "harness.chat",
            "Stream one chat turn.",
            routes=(ApplicationServiceRoute("POST", "/api/v1/harness/chat"),),
            required_scopes=("harness:chat",),
            execution_boundaries=("external_provider",),
            operation_modes=("streaming",),
        ),
        lambda _context, _payload: {},
        lambda: ApplicationCapabilityStatus(
            "harness.chat", "available", "ready", "verified", True
        ),
        stream_handler,
    )
    adapter = ApplicationServiceHttpAdapter(
        registry, authority, RemoteIngressBindPolicy()
    )
    no_accept = adapter.handle_stream(_request(token), lambda _event: True)
    assert no_accept.status == 406

    disconnected = adapter.handle_stream(
        _request(
            token,
            method="POST",
            path="/api/v1/harness/chat",
            body=b"{}",
            headers=_headers(
                token,
                "request-disconnected",
                **{
                    "Accept": "text/event-stream",
                    "Content-Type": "application/json",
                },
            ),
        ),
        lambda _event: False,
    )
    assert disconnected.status == 409
    assert json.loads(disconnected.body)["error"]["code"] == (
        "capability.stream_disconnected"
    )


@pytest.mark.parametrize(
    ("status", "outcome"),
    (
        (200, "completed"),
        (206, "completed"),
        (304, "completed"),
        (404, "rejected"),
        (416, "rejected"),
        (500, "failed"),
        (499, "disconnected"),
    ),
)
def test_native_response_reports_exact_transport_status_to_ingress_audit(
    tmp_path,
    status,
    outcome,
):
    events = []
    adapter, token = _native_composition(tmp_path, events)
    request = _request(
        token,
        path="/api/v1/artifacts/artifact-one/content",
        request_id=f"native-{status}",
    )

    with adapter.admit_native_response(
        request,
        expected_capability_id="artifacts.content",
    ) as admission:
        assert admission.payload == {"artifact_id": "artifact-one"}
        admission.report_response(status, outcome)

    assert _completed_audit(events) == [
        {
            "schema_version": 1,
            "event_type": "ingress.request.completed",
            "credential_id": "native.client",
            "principal_id": "native-operator",
            "request_id": f"native-{status}",
            "outcome": outcome,
            "error_code": None,
            "details": {"status": status, "request_bytes": 0},
            "duration_ms": _completed_audit(events)[0]["duration_ms"],
        }
    ]
    assert _completed_audit(events)[0]["duration_ms"] >= 0


def test_native_response_defaults_to_completed_200_only_on_normal_unreported_exit(
    tmp_path,
):
    events = []
    adapter, token = _native_composition(tmp_path, events)

    with adapter.admit_native_response(
        _request(
            token,
            path="/api/v1/artifacts/artifact-default/content",
            request_id="native-default",
        ),
        expected_capability_id="artifacts.content",
    ) as admission:
        assert admission.response_status is None
        assert admission.response_outcome is None

    completed = _completed_audit(events)
    assert len(completed) == 1
    assert completed[0]["outcome"] == "completed"
    assert completed[0]["details"]["status"] == 200


def test_native_context_receives_credential_revocation_cancellation(tmp_path):
    events = []
    adapter, token = _native_composition(tmp_path, events)

    with adapter.admit_native_response(
        _request(
            token,
            path="/api/v1/artifacts/artifact-cancel/content",
            request_id="native-cancel",
        ),
        expected_capability_id="artifacts.content",
    ) as admission:
        assert admission.context.cancelled() is False
        adapter.authority.revoke_credential("native.client")
        assert admission.context.cancelled() is True
        admission.report_response(499, "disconnected")

    completed = _completed_audit(events)
    assert len(completed) == 1
    assert completed[0]["outcome"] == "disconnected"
    assert completed[0]["details"]["status"] == 499


def test_deferred_normal_response_holds_concurrency_until_transport_completion(
    tmp_path,
):
    events = []
    authority = RemoteIngressAuthority(
        tmp_path / "deferred-ingress.sqlite3",
        audit_sink=lambda event: events.append(dict(event)),
    )
    token = authority.issue_credential(
        "client.one",
        "operator-one",
        ("capabilities:read",),
        limits=RemoteIngressLimits(max_concurrent_requests=1),
    ).bearer_token
    adapter = ApplicationServiceHttpAdapter(
        build_application_service_registry(),
        authority,
        RemoteIngressBindPolicy(),
    )

    response = adapter.handle(
        _request(token, request_id="deferred-first"),
        defer_completion=True,
    )
    assert response.status == 200
    assert response.transport_completion_pending is True
    assert not any(
        event["event_type"] == "ingress.request.completed"
        and event["request_id"] == "deferred-first"
        for event in events
    )

    limited = adapter.handle(_request(token, request_id="deferred-second"))
    assert limited.status == 429
    assert response.complete_transport() is True
    assert response.complete_transport() is False
    assert response.transport_completion_pending is False

    replacement = adapter.handle(
        _request(token, request_id="deferred-second"),
        defer_completion=True,
    )
    assert replacement.status == 200
    assert (
        replacement.complete_transport(
            status=499,
            outcome="disconnected",
        )
        is True
    )
    completed = {
        event["request_id"]: event
        for event in events
        if event["event_type"] == "ingress.request.completed"
    }
    assert completed["deferred-first"]["details"]["status"] == 200
    assert completed["deferred-first"]["outcome"] == "completed"
    assert completed["deferred-second"]["details"]["status"] == 499
    assert completed["deferred-second"]["outcome"] == "disconnected"


def test_native_malformed_query_projection_is_a_safe_audited_400(tmp_path):
    events = []
    adapter, token = _native_composition(tmp_path, events)

    with pytest.raises(RemoteIngressError) as malformed:
        with adapter.admit_native_response(
            _request(
                token,
                path="/api/v1/artifacts/artifact-query/content",
                query="start=-1",
                request_id="native-query-invalid",
            ),
            expected_capability_id="artifacts.content",
        ):
            pass

    assert malformed.value.code == "ingress.invalid_request"
    assert malformed.value.status == 400
    completed = _completed_audit(events)
    assert len(completed) == 1
    assert completed[0]["outcome"] == "rejected"
    assert completed[0]["details"]["status"] == 400


@pytest.mark.parametrize(
    "error_type",
    (TypeError, UnicodeError, BoundedJsonError),
)
def test_native_projection_failures_are_normalized_to_400(
    tmp_path,
    monkeypatch,
    error_type,
):
    events = []
    adapter, token = _native_composition(tmp_path, events)

    def fail_projection(*_args, **_kwargs):
        raise error_type("invalid projection")

    monkeypatch.setattr(
        "agent_rocko.application_service_http.application_service_http_payload",
        fail_projection,
    )
    with pytest.raises(RemoteIngressError) as malformed:
        with adapter.admit_native_response(
            _request(
                token,
                path="/api/v1/artifacts/artifact-projection/content",
                request_id=f"native-{error_type.__name__}",
            ),
            expected_capability_id="artifacts.content",
        ):
            pass

    assert malformed.value.code == "ingress.invalid_request"
    assert malformed.value.status == 400
    assert _completed_audit(events)[0]["details"]["status"] == 400


def test_native_response_reporting_is_idempotent_and_conflicts_fail(tmp_path):
    events = []
    adapter, token = _native_composition(tmp_path, events)

    with adapter.admit_native_response(
        _request(
            token,
            path="/api/v1/artifacts/artifact-idempotent/content",
            request_id="native-idempotent",
        ),
        expected_capability_id="artifacts.content",
    ) as admission:
        admission.report_response(206, "completed")
        admission.report_response(206, "completed")
        with pytest.raises(ValueError, match="status is invalid"):
            admission.report_response(True, "completed")
        with pytest.raises(ValueError, match="outcome is invalid"):
            admission.report_response(206, "unknown")
        with pytest.raises(RuntimeError, match="already reported differently"):
            admission.report_response(200, "completed")
        with pytest.raises(RuntimeError, match="already reported differently"):
            admission.report_response(206, "failed")

    completed = _completed_audit(events)
    assert len(completed) == 1
    assert completed[0]["outcome"] == "completed"
    assert completed[0]["details"]["status"] == 206


@pytest.mark.parametrize(
    "exception_type",
    (
        BrokenPipeError,
        ConnectionResetError,
        ConnectionAbortedError,
        ssl.SSLEOFError,
        GeneratorExit,
    ),
)
def test_native_disconnect_exception_overrides_an_earlier_success_report(
    tmp_path,
    exception_type,
):
    events = []
    adapter, token = _native_composition(tmp_path, events)

    with pytest.raises(exception_type):
        with adapter.admit_native_response(
            _request(
                token,
                path="/api/v1/artifacts/artifact-disconnect/content",
                request_id=f"native-{exception_type.__name__}",
            ),
            expected_capability_id="artifacts.content",
        ) as admission:
            admission.report_response(206, "completed")
            raise exception_type("client disconnected")

    completed = _completed_audit(events)
    assert len(completed) == 1
    assert completed[0]["outcome"] == "disconnected"
    assert completed[0]["details"]["status"] == 499


def test_native_unreported_failure_is_accounted_as_failed_500(tmp_path):
    events = []
    adapter, token = _native_composition(tmp_path, events)

    with pytest.raises(RuntimeError, match="response failed"):
        with adapter.admit_native_response(
            _request(
                token,
                path="/api/v1/artifacts/artifact-failed/content",
                request_id="native-failed",
            ),
            expected_capability_id="artifacts.content",
        ):
            raise RuntimeError("response failed")

    completed = _completed_audit(events)
    assert len(completed) == 1
    assert completed[0]["outcome"] == "failed"
    assert completed[0]["details"]["status"] == 500


def test_http_service_rejections_pass_on_code_and_malformed_body_records_ingress_code(tmp_path):
    from agent_rocko.cli import _remote_ingress_audit_sink
    from agent_rocko.log_failure import failure_of as read_failure
    from agent_rocko.operation_debug_log import OperationDebugLog

    log = OperationDebugLog(tmp_path / "logs")
    events = []
    sink = _remote_ingress_audit_sink(log)

    def audit(event):
        events.append(dict(event))
        sink(event)

    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3", audit_sink=audit)
    issued = authority.issue_credential("client.one", "operator-one", ("capabilities:read",))
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "tts.synthesize",
            "Synthesize speech.",
            routes=(ApplicationServiceRoute("POST", "/api/v1/tts/synthesis"),),
            required_scopes=("tts:invoke",),
        ),
        lambda _c, _p: {},
        lambda: ApplicationCapabilityStatus("tts.synthesize", "available", "ready", "verified", True),
    )
    registry.freeze()
    adapter = ApplicationServiceHttpAdapter(registry, authority, RemoteIngressBindPolicy())

    # Service-level rejection (403 capability.forbidden) is passed on, not double-counted as unstated.
    denied = adapter.handle(
        _request(
            issued.bearer_token,
            method="POST",
            path="/api/v1/tts/synthesis",
            headers=_headers(issued.bearer_token, "req-svc-403", **{"Content-Type": "application/json"}),
            body=b"{}",
        )
    )
    assert denied.status == 403
    # Pure ingress malformed JSON (400) carries ingress.invalid_request instead of unstated.
    bad = adapter.handle(
        _request(
            issued.bearer_token,
            method="POST",
            path="/api/v1/tts/synthesis",
            headers=_headers(issued.bearer_token, "req-bad-400", **{"Content-Type": "application/json"}),
            body=b"{",
        )
    )
    assert bad.status == 400

    records = [
        json.loads(line)
        for line in (tmp_path / "logs" / "operations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    records = [r for r in records if r["event_type"] == "ingress.request.completed"]
    by_req = {r["correlation"]["request_id"]: r for r in records}
    assert by_req["req-svc-403"]["details"]["error_code"] == "capability.forbidden"
    assert read_failure(by_req["req-svc-403"]) is None
    assert by_req["req-bad-400"]["details"]["error_code"] == "ingress.invalid_request"
    failure = read_failure(by_req["req-bad-400"])
    assert failure is not None and failure["code"] == "ingress.invalid_request" and failure["kind"] == "input"
