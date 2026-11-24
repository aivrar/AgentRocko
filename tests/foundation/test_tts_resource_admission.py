from agent_rocko.contract_spine import CapabilityRegistration
from agent_rocko.contract_spine.ingress import InternalListenerEndpoint
from agent_rocko.internal_listener_authority import InternalListenerAuthorityState
from agent_rocko.resource_authority import ResourceAuthorityState
from agent_rocko.resource_contracts import AdmissionClass, AdmissionDecision, ReservationRequest, ResourceBudget, ResourceVector
from agent_rocko.tts_resource_admission import TtsResourceAdmissionOutcome, admit_tts_reservation
from agent_rocko.tts_route import TTS_ROUTE_AMBIGUOUS, TTS_ROUTE_EXPIRED, TTS_ROUTE_INVALID, TTS_ROUTE_MISSING, TTS_ROUTE_SUCCESS, TtsRouteOutcome


def _vector(**values):
    defaults = dict(cpu_millicores=10, ram_bytes=10, process_slots=1, io_read_bytes_per_second=0, io_write_bytes_per_second=0, vram_bytes_by_device={})
    defaults.update(values)
    return ResourceVector(**defaults)


def _state():
    zero = _vector(cpu_millicores=0, ram_bytes=0, process_slots=0)
    return ResourceAuthorityState(ResourceBudget(_vector(cpu_millicores=100, ram_bytes=100, process_slots=10), zero, zero))


def _request(request_id="request-1", admission_class="batch", requested=None):
    return ReservationRequest(request_id, AdmissionClass(admission_class), requested or _vector())


def _registration():
    return CapabilityRegistration(1, "tts", "build-1", "instance-1", "cap-1", 1, 100, InternalListenerEndpoint("127.0.0.1", 18443))


def _call(request=None, resource_state=None):
    return admit_tts_reservation(InternalListenerAuthorityState(), resource_state or _state(), request or _request(), build_id="build-1", instance_id="instance-1", capability_id="cap-1", now=10)


def test_success_returns_exact_registration_and_admitted_reservation(monkeypatch):
    registration = _registration()
    monkeypatch.setattr("agent_rocko.tts_resource_admission.resolve_tts_route", lambda *a, **k: TtsRouteOutcome(TTS_ROUTE_SUCCESS, "ok", registration))
    outcome = _call()
    assert isinstance(outcome, TtsResourceAdmissionOutcome)
    assert outcome.registration is registration
    assert outcome.decision.admitted is True
    assert outcome.resource_state.reservations["request-1"].reserved == _request().requested


def test_route_success_preserves_typed_rejection(monkeypatch):
    monkeypatch.setattr("agent_rocko.tts_resource_admission.resolve_tts_route", lambda *a, **k: TtsRouteOutcome(TTS_ROUTE_SUCCESS, "ok", _registration()))
    cases = [
        (_request(admission_class="unsupported"), "unsupported_admission_class"),
        (_request(request_id="duplicate"), "duplicate_request_id"),
        (_request(request_id="unknown", requested=_vector(vram_bytes_by_device={"cuda0": 1})), "unknown_vram_device"),
        (_request(request_id="short", requested=_vector(cpu_millicores=101)), "insufficient_resources"),
    ]
    duplicate_state = _state()
    from agent_rocko.resource_authority import reserve
    _, duplicate_state = reserve(duplicate_state, cases[1][0])
    for request, reason in cases:
        resource_state = duplicate_state if reason == "duplicate_request_id" else _state()
        outcome = _call(request, resource_state)
        assert outcome.decision.admitted is False
        assert reason in outcome.decision.reason
        assert outcome.resource_state is resource_state


def test_each_route_failure_is_distinct_and_does_not_admit(monkeypatch):
    for kind in (TTS_ROUTE_INVALID, TTS_ROUTE_MISSING, TTS_ROUTE_AMBIGUOUS, TTS_ROUTE_EXPIRED):
        route = TtsRouteOutcome(kind, kind + " detail")
        monkeypatch.setattr("agent_rocko.tts_resource_admission.resolve_tts_route", lambda *a, route=route, **k: route)
        state = _state()
        outcome = _call(resource_state=state)
        assert outcome.route.kind == kind
        assert outcome.route.detail == route.detail
        assert outcome.decision is None
        assert outcome.resource_state is state


def test_route_precedes_reserve_and_failure_never_calls_reserve(monkeypatch):
    events = []
    monkeypatch.setattr("agent_rocko.tts_resource_admission.resolve_tts_route", lambda *a, **k: (events.append("route") or TtsRouteOutcome(TTS_ROUTE_MISSING, "missing")))
    monkeypatch.setattr("agent_rocko.tts_resource_admission.reserve", lambda *a, **k: events.append("reserve"))
    _call()
    assert events == ["route"]


def test_route_failure_precedes_request_mapping_normalization(monkeypatch):
    route = TtsRouteOutcome(TTS_ROUTE_MISSING, "missing")
    monkeypatch.setattr(
        "agent_rocko.tts_resource_admission.resolve_tts_route",
        lambda *a, **k: route,
    )
    state = _state()

    outcome = _call(request={"not": "a reservation"}, resource_state=state)

    assert outcome.route is route
    assert outcome.decision is None
    assert outcome.resource_state is state


def test_success_reserves_exactly_once_after_route(monkeypatch):
    events = []
    registration = _registration()
    monkeypatch.setattr("agent_rocko.tts_resource_admission.resolve_tts_route", lambda *a, **k: (events.append("route") or TtsRouteOutcome(TTS_ROUTE_SUCCESS, "ok", registration)))
    decision = AdmissionDecision(_request().request_id, _request().admission_class, False, "insufficient_resources")
    next_state = _state()
    monkeypatch.setattr("agent_rocko.tts_resource_admission.reserve", lambda *a, **k: (events.append("reserve") or (decision, next_state)))
    outcome = _call()
    assert events == ["route", "reserve"]
    assert outcome.decision is decision
    assert outcome.resource_state is next_state
