from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationPrincipal,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceDefinition,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    ApplicationServiceRoute,
    ApplicationServiceStreamEvent,
    ApplicationServiceCatalogError,
    build_application_service_registry,
    declare_application_service_catalog,
    load_application_service_catalog,
)


ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "config" / "product" / "application-services.json"


@pytest.mark.parametrize("capability,action,expected", [
    ("components.read", "first_run", True), ("components.read", "capabilities", True),
    ("components.read", "inspect", False),
    ("components.read", "runtime_updates", True), ("components.read", "runtime_update_status", True),
    ("components.read", "runtime_update_check", False), ("components.read", "runtime_native_install", False),
    ("models.fleet", "status", True), ("models.fleet", "presets", True),
    ("models.fleet", "endpoints.status", True), ("models.fleet", "load", False),
    ("models.fleet", "endpoints.update", False),
    ("resources.read", "hardware", True), ("resources.read", "unknown", False),
    ("vme.projects", "load", True), ("vme.projects", "replace", False),
    ("vme.timeline", "capabilities", True), ("vme.timeline", "apply", False),
    ("vme.render", "capabilities", True), ("vme.render", "submit", False),
    ("comfy.manage", "instances", True), ("comfy.manage", "start", False),
    ("comfy.workflows", "catalog_list", True), ("comfy.workflows", "catalog_save", False),
    ("tts.synthesize", "load", False), ("vme.projects", ["load"], False),
])
def test_audit_read_classification_is_host_owned_and_never_copies_payload(capability, action, expected):
    events = []
    registry = ApplicationServiceRegistry(audit_sink=lambda value: events.append(dict(value)))
    registry.register(_definition(capability_id=capability), lambda *_: {"ok": True}, lambda: _ready_status(capability))
    result = registry.invoke(capability, _context(), {"action": action, "routine_read": True, "secret": "not-for-logs"})
    assert result.status == 200
    assert len(events) == 2
    assert all((value.get("routine_read") is True) == expected for value in events)
    assert all("action" not in value and "secret" not in value for value in events)


def _definition(**changes):
    values = {
        "capability_id": "tts.synthesize",
        "summary": "Submit bounded speech synthesis.",
        "routes": (ApplicationServiceRoute("POST", "/api/v1/tts/synthesize"),),
        "required_scopes": ("tts:invoke",),
        "execution_boundaries": ("private_worker",),
        "operation_modes": ("job",),
        "request_max_bytes": 1024,
        "response_max_bytes": 2048,
        "emits_events": True,
        "supports_cancellation": True,
    }
    values.update(changes)
    return ApplicationServiceDefinition(**values)


def _context(*, scopes=("tts:invoke",), remote=False, authenticated=True, **changes):
    values = {
        "request_id": "request-1",
        "principal": ApplicationPrincipal(
            "operator",
            "http" if remote else "internal",
            tuple(scopes),
            authenticated,
            remote,
        ),
        "operation_id": "operation-1",
    }
    values.update(changes)
    return ApplicationServiceContext(**values)


def _ready_status(capability_id="tts.synthesize"):
    return ApplicationCapabilityStatus(
        capability_id,
        "available",
        "ready",
        "verified",
        True,
        build_id="build-1",
        instance_ids=("instance-1",),
    )


@pytest.mark.parametrize("operation", ["invoke", "stream"])
@pytest.mark.parametrize("reason", ["cancelled", "deadline_exceeded"])
@pytest.mark.parametrize("audit_raises", [False, True])
def test_expiry_during_audit_never_enters_service_handler(monkeypatch, operation, reason, audit_raises):
    clock = [100]
    monkeypatch.setattr(time, "monotonic_ns", lambda: clock[0])
    cancellation = threading.Event()
    events, effects, emitted = [], [], []

    def audit(event):
        events.append(dict(event))
        if event["event_type"].endswith(".started"):
            if reason == "cancelled":
                cancellation.set()
            else:
                clock[0] = 200
            if audit_raises:
                raise OSError("audit unavailable")

    def handler(*_args):
        effects.append("effect")
        return {"accepted": True}

    registry = ApplicationServiceRegistry(audit_sink=audit)
    registry.register(_definition(operation_modes=("streaming",)), handler, _ready_status, handler)
    context = _context(cancel_event=cancellation, deadline_monotonic_ns=200)
    result = (registry.invoke("tts.synthesize", context, {}) if operation == "invoke"
              else registry.stream("tts.synthesize", context, {}, emitted.append))
    assert result.error_code == "capability." + reason
    assert result.status == (409 if reason == "cancelled" else 408)
    assert effects == [] and emitted == []
    assert [event["event_type"] for event in events] == [
        f"capability.{operation}.started", f"capability.{operation}.rejected"]


@pytest.mark.parametrize("operation", ["invoke", "stream"])
def test_effect_completed_before_cancellation_keeps_its_success_receipt(operation):
    cancellation = threading.Event()

    def handler(*_args):
        cancellation.set()
        return {"committed": True}

    registry = ApplicationServiceRegistry()
    registry.register(_definition(operation_modes=("streaming",)), handler, _ready_status, handler)
    context = _context(cancel_event=cancellation)
    result = (registry.invoke("tts.synthesize", context, {}) if operation == "invoke"
              else registry.stream("tts.synthesize", context, {}, lambda _event: True))
    assert result.ok and result.as_dict()["result"] == {"committed": True}


def _register(registry, definition, handler, status=None):
    registry.register(
        definition,
        handler,
        (lambda: _ready_status(definition.capability_id)) if status is None else status,
    )


def test_registration_catalog_route_lookup_freeze_and_duplicate_rejection():
    registry = ApplicationServiceRegistry()
    definition = _definition()
    _register(registry, definition, lambda _context, payload: {"text": payload["text"]})

    assert registry.capability_for_route("post", "/api/v1/tts/synthesize") == (
        "tts.synthesize"
    )
    assert registry.resolve_route("post", "/api/v1/tts/synthesize").capability_id == (
        "tts.synthesize"
    )
    assert registry.catalog() == {
        "schema_version": 1,
        "api_version": "v1",
        "capabilities": [definition.as_dict() | {"status": _ready_status().as_dict()}],
    }
    with pytest.raises(ValueError, match="already registered"):
        registry.register(
            definition,
            lambda _context, _payload: {},
            lambda: _ready_status(),
        )

    registry.freeze()
    assert registry.frozen
    with pytest.raises(RuntimeError, match="frozen"):
        registry.register(
            _definition(capability_id="omni.generate", routes=()),
            lambda _context, _payload: {},
            lambda: _ready_status("omni.generate"),
        )


def test_direct_and_remote_callers_use_the_same_handler_and_scope_boundary():
    calls = []
    registry = ApplicationServiceRegistry()

    def handler(context, payload):
        calls.append((context.principal.transport, dict(payload)))
        return {"accepted": True}

    _register(registry, _definition(), handler)
    direct = registry.invoke("tts.synthesize", _context(), {"text": "hello"})
    remote = registry.invoke("tts.synthesize", _context(remote=True), {"text": "world"})
    denied = registry.invoke(
        "tts.synthesize",
        _context(remote=True, scopes=()),
        {"text": "not dispatched"},
    )

    assert direct.ok and remote.ok
    assert denied.status == 403
    assert denied.error_code == "capability.forbidden"
    assert calls == [
        ("internal", {"text": "hello"}),
        ("http", {"text": "world"}),
    ]


def test_remote_disabled_unavailable_missing_cancelled_and_expired_fail_closed():
    calls = []
    registry = ApplicationServiceRegistry()
    _register(
        registry,
        _definition(remote_policy="disabled"),
        lambda _context, _payload: calls.append(True) or {},
    )
    assert registry.invoke("missing", _context(), {}).status == 404
    assert registry.invoke("tts.synthesize", _context(remote=True), {}).status == 403

    unavailable = ApplicationServiceRegistry()
    _register(
        unavailable,
        _definition(),
        lambda _context, _payload: calls.append(True) or {},
        lambda: ApplicationCapabilityStatus(
            "tts.synthesize",
            "unavailable",
            "not_installed",
            "deferred",
            False,
            reason="Optional capability is not installed",
        ),
    )
    assert unavailable.invoke("tts.synthesize", _context(), {}).status == 503

    cancel = threading.Event()
    cancel.set()
    assert (
        registry.invoke("tts.synthesize", _context(cancel_event=cancel), {}).error_code
        == "capability.cancelled"
    )
    assert (
        registry.invoke(
            "tts.synthesize",
            _context(deadline_monotonic_ns=time.monotonic_ns() - 1),
            {},
        ).error_code
        == "capability.deadline_exceeded"
    )
    assert calls == []


def test_request_response_bounds_json_validation_and_payload_immutability():
    observed = []
    registry = ApplicationServiceRegistry()

    def handler(_context, payload):
        observed.append(payload)
        with pytest.raises(TypeError):
            payload["changed"] = True
        return {"value": payload["value"]}

    _register(
        registry,
        _definition(request_max_bytes=20, response_max_bytes=20),
        handler,
    )
    good = registry.invoke("tts.synthesize", _context(), {"value": "ok"})
    assert good.ok
    assert good.as_dict()["result"] == {"value": "ok"}
    assert (
        registry.invoke("tts.synthesize", _context(), {"value": "x" * 100}).status
        == 413
    )
    assert (
        registry.invoke("tts.synthesize", _context(), {"value": float("nan")}).status
        == 400
    )

    oversized_response = ApplicationServiceRegistry()
    _register(
        oversized_response,
        _definition(response_max_bytes=10),
        lambda _context, _payload: {"value": "too large"},
    )
    assert oversized_response.invoke("tts.synthesize", _context(), {}).status == 502
    assert len(observed) == 1


def test_safe_errors_unknown_exceptions_and_payload_free_audit_records():
    events = []
    registry = ApplicationServiceRegistry(
        audit_sink=lambda event: events.append(dict(event))
    )

    def failing_handler(_context, payload):
        if payload.get("known"):
            raise ApplicationServiceError(
                "tts.voice_missing",
                "Voice not found",
                status=404,
            )
        raise RuntimeError("secret detail")

    _register(
        registry,
        _definition(),
        failing_handler,
    )
    known = registry.invoke(
        "tts.synthesize", _context(), {"known": True, "secret": "x"}
    )
    unknown = registry.invoke("tts.synthesize", _context(), {"secret": "y"})

    assert known.as_dict()["error"] == {
        "code": "tts.voice_missing",
        "message": "Voice not found",
    }
    assert unknown.as_dict()["error"] == {
        "code": "capability.internal_error",
        "message": "Capability execution failed",
    }
    assert [event["event_type"] for event in events] == [
        "capability.invoke.started",
        "capability.invoke.rejected",
        "capability.invoke.started",
        "capability.invoke.failed",
    ]
    assert "secret" not in repr(events)


def test_stop_takes_effect_before_its_audit_and_other_actions_keep_their_order():
    order = []
    registry = ApplicationServiceRegistry(audit_sink=lambda value: order.append(value["event_type"]))
    registry.register(_definition(capability_id="orchestrators.chat"), lambda *_: order.append("effect") or {},
                      lambda: _ready_status("orchestrators.chat"))
    assert registry.invoke("orchestrators.chat", _context(), {"action": "cancel"}).ok
    assert order == ["effect", "capability.invoke.started", "capability.invoke.completed"]
    order.clear()
    assert registry.invoke("orchestrators.chat", _context(), {"action": "send"}).ok
    assert order == ["capability.invoke.started", "effect", "capability.invoke.completed"]


def test_a_stop_that_fails_is_still_recorded():
    events = []
    registry = ApplicationServiceRegistry(audit_sink=lambda value: events.append(value["event_type"]))

    def refused(*_):
        raise ApplicationServiceError("chat.busy", "Busy", status=409)
    registry.register(_definition(capability_id="orchestrators.chat"), refused, lambda: _ready_status("orchestrators.chat"))
    assert registry.invoke("orchestrators.chat", _context(), {"action": "cancel"}).status == 409
    assert events == ["capability.invoke.rejected"]


def test_only_a_chat_stream_letting_go_is_no_rejection():
    def one_event(_context, _payload, emit):
        emit(ApplicationServiceStreamEvent(1, "content.delta", {"text": "a"}))
        return {}

    for capability, expected in (("orchestrators.chat", "capability.stream.completed"), ("tts.synthesize", "capability.stream.rejected")):
        events = []
        registry = ApplicationServiceRegistry(audit_sink=lambda value: events.append(dict(value)))
        registry.register(_definition(capability_id=capability, operation_modes=("streaming",)), lambda *_: {},
                          lambda: _ready_status(capability), one_event)
        result = registry.stream(capability, _context(), {}, lambda _event: False)
        assert result.error_code == "capability.stream_disconnected"
        assert events[-1]["event_type"] == expected
        assert events[-1]["error_code"] == "capability.stream_disconnected"


def test_a_stopped_chat_is_no_rejection_and_a_real_conflict_still_is():
    def stopped(_context, _payload, _emit):
        raise ApplicationServiceError("orchestrators.chat.stopped", "Stopped", status=409)

    def conflict(_context, _payload, _emit):
        raise ApplicationServiceError("orchestrators.chat.conflict", "Busy", status=409)

    for handler, expected in ((stopped, "capability.stream.completed"), (conflict, "capability.stream.rejected")):
        events = []
        registry = ApplicationServiceRegistry(audit_sink=lambda value: events.append(dict(value)))
        registry.register(_definition(capability_id="orchestrators.chat", operation_modes=("streaming",)), lambda *_: {},
                          lambda: _ready_status("orchestrators.chat"), handler)
        assert registry.stream("orchestrators.chat", _context(), {}, lambda _event: True).status == 409
        assert events[-1]["event_type"] == expected


def test_a_translated_service_failure_still_logs_where_it_came_from():
    # Source195 (proof 1): services raise their own 5xx error `from None`; the failure row keeps the original's type
    # and frames, never its message, and a 4xx carries no diagnostic.
    events = []
    registry = ApplicationServiceRegistry(audit_sink=lambda event: events.append(dict(event)))

    def failing_handler(_context, payload):
        try:
            raise FileNotFoundError("private path detail")
        except FileNotFoundError:
            raise ApplicationServiceError("tts.state_failed", "Generic", status=payload["status"]) from None

    _register(registry, _definition(), failing_handler)
    registry.invoke("tts.synthesize", _context(), {"status": 500})
    registry.invoke("tts.synthesize", _context(), {"status": 404})
    ended = [event for event in events if event["event_type"] != "capability.invoke.started"]
    assert [event["event_type"] for event in ended] == ["capability.invoke.failed", "capability.invoke.rejected"]
    assert ended[0]["exception"]["type"] == "FileNotFoundError"
    assert any(frame["function"] == "failing_handler" for frame in ended[0]["exception"]["frames"])
    assert "exception" not in ended[1]
    assert "private path detail" not in repr(events)


def test_deep_exception_diagnostic_keeps_the_failure_location_without_messages():
    from agent_rocko.application_services import _exception_diagnostic

    def descend(depth):
        if depth:
            return descend(depth - 1)
        raise OSError("private exception content")

    try:
        descend(30)
    except OSError as error:
        diagnostic = _exception_diagnostic(error)
    assert diagnostic["type"] == "OSError" and diagnostic["truncated"]
    assert len(diagnostic["frames"]) == 24
    assert diagnostic["frames"][-1]["function"] == "descend"
    assert diagnostic["message_omitted"]
    assert "private exception content" not in repr(diagnostic)


@pytest.mark.parametrize(
    "factory, message",
    [
        (
            lambda: ApplicationServiceRoute("TRACE", "/api/v1/test"),
            "method",
        ),
        (
            lambda: ApplicationServiceRoute("GET", "/api/test"),
            "/api/v1",
        ),
        (
            lambda: _definition(required_scopes=("z", "a")),
            "unique and sorted",
        ),
        (
            lambda: _definition(request_max_bytes=0),
            "between",
        ),
    ],
)
def test_definitions_reject_invalid_or_nondeterministic_contracts(factory, message):
    with pytest.raises((TypeError, ValueError), match=message):
        factory()


def test_route_templates_resolve_exact_bounded_path_parameters():
    registry = ApplicationServiceRegistry()
    definition = _definition(
        capability_id="operations.read",
        routes=(
            ApplicationServiceRoute(
                "GET",
                "/api/v1/operations/{operation_id}",
            ),
        ),
    )
    _register(
        registry,
        definition,
        lambda _context, payload: {"operation_id": payload["operation_id"]},
    )

    match = registry.resolve_route("GET", "/api/v1/operations/operation-1")
    assert match.capability_id == "operations.read"
    assert dict(match.parameters) == {"operation_id": "operation-1"}
    assert registry.resolve_route("GET", "/api/v1/operations/") is None
    assert registry.resolve_route("POST", "/api/v1/operations/operation-1") is None
    with pytest.raises(ValueError, match="parameter"):
        ApplicationServiceRoute("GET", "/api/v1/operations/{bad-name}")


def test_product_catalog_declares_complete_namespaces_without_fake_availability():
    definitions = load_application_service_catalog(CATALOG_PATH)
    registry = ApplicationServiceRegistry()
    assert declare_application_service_catalog(registry, definitions) == definitions
    registry.freeze()

    identities = tuple(item.capability_id for item in definitions)
    assert len(identities) == 74  # Rocko Apps v1: apps.read, apps.actions
    assert identities == tuple(sorted(identities))
    assert "models.catalog" in identities
    assert "product.state.supplemental" in identities
    assert "vme.beats" in identities
    assert "vme.media_upload" in identities
    assert "vme.speech" in identities
    assert "comfy.bridge" in identities
    assert {"connectors.invoke", "connectors.manage"} <= set(identities)
    comfy_manage = next(
        item for item in definitions if item.capability_id == "comfy.manage"
    )
    assert comfy_manage.summary == (
        "Discover, enumerate, start, stop, inspect, and search bounded live node and "
        "installed-model catalogs of private ComfyUI instances."
    )
    assert comfy_manage.operation_modes == ("immediate",)
    assert comfy_manage.emits_events is False
    assert comfy_manage.supports_cancellation is False
    assert comfy_manage.supports_idempotency is False
    assert comfy_manage.supports_dry_run is True
    for prefix in (
        "artifacts.",
        "capabilities.",
        "canvases.",
        "components.",
        "comfy.",
        "connectors.",
        "harness.",
        "history.",
        "implementation.",
        "logs.",
        "media.",
        "models.",
        "observability.",
        "omni.",
        "operations.",
        "product.",
        "publications.",
        "orchestrators.",
        "resources.",
        "settings.",
        "self_build.",
        "skills.",
        "system.",
        "tts.",
        "vme.",
        "workspaces.",
    ):
        assert any(identity.startswith(prefix) for identity in identities)
    assert registry.catalog(include_unavailable=False)["capabilities"] == []
    assert {
        entry["status"]["lifecycle_state"]
        for entry in registry.catalog()["capabilities"]
    } == {"not_installed"}


def test_declared_unbound_stale_and_wrong_identity_statuses_fail_closed():
    registry = ApplicationServiceRegistry()
    registry.declare(_definition())
    unbound = registry.invoke("tts.synthesize", _context(), {"text": "hello"})
    assert unbound.error_code == "capability.unavailable"

    stale = ApplicationServiceRegistry()
    _register(
        stale,
        _definition(),
        lambda _context, _payload: {"unexpected": True},
        lambda: ApplicationCapabilityStatus(
            "tts.synthesize",
            "available",
            "ready",
            "verified",
            True,
            observed_at_unix_ns=1,
            expires_at_unix_ns=2,
        ),
    )
    stale_result = stale.invoke("tts.synthesize", _context(), {})
    assert stale_result.error_code == "capability.unavailable"
    assert stale.catalog()["capabilities"][0]["status"]["partial"] is True

    mismatched = ApplicationServiceRegistry()
    _register(
        mismatched,
        _definition(),
        lambda _context, _payload: {"unexpected": True},
        lambda: _ready_status("omni.generate"),
    )
    assert (
        mismatched.invoke("tts.synthesize", _context(), {}).error_code
        == "capability.unavailable"
    )


def test_catalog_loader_rejects_unknown_fields_and_duplicate_identities(tmp_path):
    source = CATALOG_PATH.read_text(encoding="utf-8")
    unknown = tmp_path / "unknown.json"
    unknown.write_text(
        source.replace('"product_id":', '"unknown": true, "product_id":', 1)
    )
    with pytest.raises(ApplicationServiceCatalogError, match="unknown field"):
        load_application_service_catalog(unknown)

    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text(
        source.replace(
            '"capability_id": "artifacts.read"',
            '"capability_id": "artifacts.manage"',
            1,
        ),
        encoding="utf-8",
    )
    with pytest.raises(ApplicationServiceCatalogError, match="identities"):
        load_application_service_catalog(duplicate)


def test_product_composition_owns_discovery_and_exposes_authorization_separately():
    registry = build_application_service_registry(
        (
            ApplicationServiceBinding(
                "tts.synthesize",
                lambda _context, payload: {"text": payload["text"]},
                lambda: _ready_status(),
            ),
        ),
    )
    discover_only = ApplicationServiceContext(
        "request-discover",
        ApplicationPrincipal("remote-user", "http", ("capabilities:read",), True, True),
    )
    result = registry.invoke(
        "capabilities.discover",
        discover_only,
        {"include_unavailable": False},
    )

    assert registry.frozen
    assert result.ok
    entries = {
        item["capability_id"]: item
        for item in result.as_dict()["result"]["capabilities"]
    }
    assert set(entries) == {"capabilities.discover", "tts.synthesize"}
    assert entries["capabilities.discover"]["authorized"] is True
    assert entries["tts.synthesize"]["authorized"] is False

    allowed = ApplicationServiceContext(
        "request-allowed",
        ApplicationPrincipal(
            "remote-user",
            "http",
            ("capabilities:read", "tts:invoke"),
            True,
            True,
        ),
    )
    allowed_result = registry.invoke(
        "capabilities.discover",
        allowed,
        {"include_unavailable": False},
    )
    allowed_entries = {
        item["capability_id"]: item
        for item in allowed_result.as_dict()["result"]["capabilities"]
    }
    assert allowed_entries["tts.synthesize"]["authorized"] is True


def test_product_composition_rejects_ambiguous_bindings():
    binding = ApplicationServiceBinding(
        "tts.synthesize",
        lambda _context, _payload: {},
        lambda: _ready_status(),
    )
    with pytest.raises(ValueError, match="unique"):
        build_application_service_registry((binding, binding))
    with pytest.raises(KeyError, match="not declared"):
        build_application_service_registry(
            (
                ApplicationServiceBinding(
                    "missing.service",
                    lambda _context, _payload: {},
                    lambda: _ready_status("missing.service"),
                ),
            ),
        )
    with pytest.raises(TypeError, match="ApplicationServiceBinding"):
        build_application_service_registry((object(),))


def test_streaming_uses_common_preflight_contiguous_events_and_bounded_final_result():
    registry = ApplicationServiceRegistry()
    definition = _definition(operation_modes=("streaming",))

    def stream_handler(_context, payload, emit):
        assert emit(ApplicationServiceStreamEvent(1, "content.delta", {"text": "a"}))
        assert emit(ApplicationServiceStreamEvent(2, "content.delta", {"text": "b"}))
        return {"text": payload["text"]}

    registry.register(
        definition,
        lambda _context, _payload: {"non_stream": True},
        lambda: _ready_status(),
        stream_handler,
    )
    events = []
    result = registry.stream(
        "tts.synthesize",
        _context(),
        {"text": "ab"},
        lambda event: events.append(event.as_dict()) or True,
    )

    assert result.ok
    assert result.as_dict()["result"] == {"text": "ab"}
    assert [event["sequence"] for event in events] == [1, 2]


def test_streaming_fails_closed_on_disconnect_sequence_or_unsupported_mode():
    disconnected = ApplicationServiceRegistry()

    def one_event(_context, _payload, emit):
        emit(ApplicationServiceStreamEvent(1, "content.delta", {"text": "a"}))
        return {}

    disconnected.register(
        _definition(operation_modes=("streaming",)),
        lambda _context, _payload: {},
        lambda: _ready_status(),
        one_event,
    )
    result = disconnected.stream("tts.synthesize", _context(), {}, lambda _event: False)
    assert result.error_code == "capability.stream_disconnected"

    def progress_after_disconnect(_context, _payload, emit):
        assert not emit(ApplicationServiceStreamEvent(1, "content.delta", {"text": "a"}))
        assert not emit(ApplicationServiceStreamEvent(2, "activity.progress", {}))
        assert not emit(ApplicationServiceStreamEvent(3, "activity.progress", {}))
        return {}

    stopped = ApplicationServiceRegistry()
    stopped.register(_definition(operation_modes=("streaming",)), lambda *_: {},
                     lambda: _ready_status(), progress_after_disconnect)
    delivered = []
    result = stopped.stream("tts.synthesize", _context(), {},
                            lambda event: delivered.append(event) or False)
    assert result.error_code == "capability.stream_disconnected"
    assert len(delivered) == 1

    def cancelled_after_disconnect(_context, _payload, emit):
        if not emit(ApplicationServiceStreamEvent(1, "content.delta", {"text": "a"})):
            raise ApplicationServiceError(
                "tts.synthesize.cancelled",
                "provider observed cancellation",
                status=409,
            )
        return {}

    translated = ApplicationServiceRegistry()
    translated.register(
        _definition(operation_modes=("streaming",)),
        lambda _context, _payload: {},
        lambda: _ready_status(),
        cancelled_after_disconnect,
    )
    translated_result = translated.stream(
        "tts.synthesize", _context(), {}, lambda _event: False
    )
    assert translated_result.error_code == "capability.stream_disconnected"

    out_of_order = ApplicationServiceRegistry()

    def wrong_sequence(_context, _payload, emit):
        emit(ApplicationServiceStreamEvent(2, "content.delta", {}))
        return {}

    out_of_order.register(
        _definition(operation_modes=("streaming",)),
        lambda _context, _payload: {},
        lambda: _ready_status(),
        wrong_sequence,
    )
    assert (
        out_of_order.stream(
            "tts.synthesize", _context(), {}, lambda _event: True
        ).error_code
        == "capability.stream_failed"
    )

    immediate = ApplicationServiceRegistry()
    _register(immediate, _definition(operation_modes=("immediate",)), lambda *_: {})
    assert (
        immediate.stream(
            "tts.synthesize", _context(), {}, lambda _event: True
        ).error_code
        == "capability.streaming_unsupported"
    )
