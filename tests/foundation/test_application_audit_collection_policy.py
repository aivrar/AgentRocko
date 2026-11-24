"""Polling cannot queue behind permanent telemetry; effects and failures retain it."""
from unittest.mock import Mock

import pytest

from agent_rocko.cli import _combined_application_service_audit_sink


def event(**changes):
    return {"event_type": "capability.invoke.completed", "request_id": "poll-1",
            "capability_id": "product.state", "principal_id": "local-user",
            "operation_id": None, "transport": "http", "remote": False,
            "elapsed_ms": 2, **changes}


def test_local_poll_never_waits_on_permanent_storage_or_creates_a_queue():
    log, observations = Mock(), Mock()
    writer = observations.application_service_audit_sink.return_value
    writer.side_effect = AssertionError("Permanent storage must not be entered for polls")
    sink = _combined_application_service_audit_sink(log, observations)
    # Include invoke and stream lifecycle forms used by the native UI.
    for capability in ("product.state", "orchestrators.read", "settings.read", "product.state.supplemental"):
        for operation in ("invoke", "stream"):
            for phase in ("started", "completed"):
                sink(event(capability_id=capability,
                           event_type=f"capability.{operation}.{phase}"))
    assert log.emit.call_count == 16
    writer.assert_not_called()
    assert all(call.kwargs["durable"] is False for call in log.emit.call_args_list)


@pytest.mark.parametrize("phase", ["started", "completed"])
def test_local_component_catalog_read_avoids_both_synchronous_audit_sinks(phase):
    log, observations = Mock(), Mock()
    value = event(capability_id="components.read", routine_read=True,
                  event_type=f"capability.invoke.{phase}")
    _combined_application_service_audit_sink(log, observations)(value)
    log.emit.assert_not_called()
    observations.application_service_audit_sink.return_value.assert_not_called()


def test_cli_status_is_a_routine_read_and_a_change_is_not():
    from agent_rocko.application_services import _ROUTINE_AUDIT_READ_ACTIONS
    assert _ROUTINE_AUDIT_READ_ACTIONS["server.cli"] == frozenset({"status"})
    log, observations = Mock(), Mock()
    writer = observations.application_service_audit_sink.return_value
    sink = _combined_application_service_audit_sink(log, observations)
    sink(event(capability_id="server.cli", routine_read=True))
    writer.assert_not_called()
    sink(event(capability_id="server.cli"))
    writer.assert_called_once()


@pytest.mark.parametrize("changes", [
    {"event_type": "capability.invoke.failed", "error_code": "catalog.failed"},
    {"event_type": "capability.invoke.rejected", "error_code": "catalog.denied"},
    {"remote": True}, {"operation_id": "operation-1"},
])
def test_component_catalog_failures_and_nonlocal_reads_retain_both_sinks(changes):
    log, observations = Mock(), Mock()
    value = event(capability_id="components.read", routine_read=True, **changes)
    _combined_application_service_audit_sink(log, observations)(value)
    log.emit.assert_called_once()
    observations.application_service_audit_sink.return_value.assert_called_once_with(value)


@pytest.mark.parametrize("changes", [
    {"capability_id": "orchestrators.manage"},
    {"capability_id": "settings.apply"},
    {"capability_id": "settings.read", "remote": True},
    {"capability_id": "settings.read", "operation_id": "operation-1"},
    {"capability_id": "product.state.supplemental", "event_type": "capability.invoke.rejected", "error_code": "capability.deadline_exceeded"},
    {"event_type": "capability.invoke.failed", "error_code": "storage.failed"},
    {"event_type": "capability.stream.rejected", "error_code": "policy.denied"},
    {"remote": True}, {"remote": None}, {"transport": "internal"},
    {"transport": "mcp"}, {"operation_id": "operation-1"},
])
def test_required_lifecycle_records_keep_both_independent_sinks(changes):
    log, observations = Mock(), Mock()
    value = event(**changes)
    _combined_application_service_audit_sink(log, observations)(value)
    log.emit.assert_called_once()
    observations.application_service_audit_sink.return_value.assert_called_once_with(value)
    if value["event_type"].endswith(("failed", "rejected")):
        assert log.emit.call_args.kwargs["durable"] is True


def test_poll_log_failure_falls_back_to_permanent_storage():
    log, observations = Mock(), Mock()
    log.emit.side_effect = OSError("fixture log unavailable")
    value = event()
    _combined_application_service_audit_sink(log, observations)(value)
    observations.application_service_audit_sink.return_value.assert_called_once_with(value)


@pytest.mark.parametrize("changes,permanent", [
    ({}, False), ({"routine_read": False}, True), ({"routine_read": "true"}, True),
    ({"remote": True}, True), ({"transport": "internal"}, True),
    ({"transport": "mcp"}, True), ({"operation_id": "operation-1"}, True),
    ({"event_type": "capability.invoke.failed", "error_code": "storage.failed"}, True),
    ({"event_type": "capability.invoke.rejected", "error_code": "policy.denied"}, True),
])
def test_classified_mixed_capability_reads_keep_logs_and_preserve_required_telemetry(changes, permanent):
    log, observations = Mock(), Mock()
    value = event(capability_id="vme.projects", routine_read=True)
    value.update(changes)
    _combined_application_service_audit_sink(log, observations)(value)
    log.emit.assert_called_once()
    assert observations.application_service_audit_sink.return_value.call_count == int(permanent)


def test_classified_read_log_failure_still_uses_durable_storage():
    log, observations = Mock(), Mock()
    log.emit.side_effect = OSError("fixture log unavailable")
    value = event(capability_id="vme.projects", routine_read=True)
    _combined_application_service_audit_sink(log, observations)(value)
    observations.application_service_audit_sink.return_value.assert_called_once_with(value)


def test_failed_permanent_storage_does_not_suppress_durable_failure_log():
    log, observations = Mock(), Mock()
    observations.application_service_audit_sink.return_value.side_effect = OSError("fixture disk full")
    _combined_application_service_audit_sink(log, observations)(
        event(event_type="capability.invoke.failed", error_code="storage.failed"))
    assert log.emit.call_args.kwargs["durable"] is True


@pytest.mark.parametrize('capability,action', [
    ('components.read', 'runtime_updates'),
    ('models.fleet', 'status'),
    ('resources.read', 'hardware'),
])
def test_cold_native_poll_reaches_handler_without_waiting_for_permanent_audit(tmp_path, monkeypatch, capability, action):
    from agent_rocko import cli
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceRegistry
    from .test_application_services import _definition, _context, _ready_status
    clock = [1_000_000_000]
    monkeypatch.setattr(cli.time, 'monotonic_ns', lambda: clock[0])
    log, observations = Mock(), Mock()
    writer = observations.application_service_audit_sink.return_value
    def slow_permanent_write(_event):
        clock[0] += 10_000_000_000
    writer.side_effect = slow_permanent_write
    registry = ApplicationServiceRegistry(audit_sink=_combined_application_service_audit_sink(log, observations))
    calls = []
    def read(_context, _payload):
        calls.append(True)
        return {'ready': True}
    registry.register(_definition(capability_id=capability), read, lambda: _ready_status(capability))
    context = _context(principal=ApplicationPrincipal('operator', 'http', ('tts:invoke',), True, False),
                       operation_id=None, deadline_monotonic_ns=clock[0] + 5_000_000_000)
    result = registry.invoke(capability, context, {'action': action})
    assert result.status == 200, result.error_code
    assert calls == [True]
    writer.assert_not_called()
