"""Slow audit diagnostics remain bounded and cannot suppress either sink."""
from unittest.mock import Mock

import pytest

from agent_rocko import cli


@pytest.mark.parametrize("slow", [False, True])
@pytest.mark.parametrize("failed_sink", [None, "log", "observation"])
def test_audit_timing_preserves_independent_delivery(monkeypatch, slow, failed_sink):
    ticks = iter([0, 1_000_000, 1_000_000, 301_000_000 if slow else 2_000_000])
    monkeypatch.setattr(cli.time, "monotonic_ns", lambda: next(ticks))
    log_sink = Mock(side_effect=OSError("fixture") if failed_sink == "log" else None)
    observation_sink = Mock(side_effect=OSError("fixture") if failed_sink == "observation" else None)
    monkeypatch.setattr(cli, "_application_service_audit_sink", lambda _log: log_sink)
    operation_log, observability = Mock(), Mock()
    observability.application_service_audit_sink.return_value = observation_sink
    event = {"event_type": "capability.invoke.started", "capability_id": "settings.read",
             "request_id": "request-1", "payload": "must not appear in timing"}
    cli._combined_application_service_audit_sink(operation_log, observability)(event)
    log_sink.assert_called_once_with(event)
    observation_sink.assert_called_once_with(event)
    if slow:
        operation_log.emit.assert_called_once()
        record = operation_log.emit.call_args.kwargs
        assert record["event_type"] == "application.audit.slow"
        assert record["details"] == {"source_event_type": "capability.invoke.started",
                                    "operation_log_ms": 1, "observability_ms": 300}
        assert record["duration_ms"] == 301 and record["outcome"] == "observed"
        assert "payload" not in str(record)
    else:
        operation_log.emit.assert_not_called()
