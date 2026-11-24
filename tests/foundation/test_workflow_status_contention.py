"""Transient status reads never claim that resources are clear or replay work."""
import sqlite3

import pytest

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _read, _registry


@pytest.mark.parametrize("code", [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY | (2 << 8)])
def test_workflow_status_busy_is_retryable_without_replaying_work(tmp_path, monkeypatch, code):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    scenario.run()
    controller = scenario.controller
    baseline = controller.read(scenario.workflow_id)
    journal = controller._journal(scenario.workflow_id).snapshot()
    calls = (len(scenario.worker.requests), len(scenario.reviewer.requests))
    failure = sqlite3.OperationalError("private resource database detail")
    failure.sqlite_errorcode = code
    real = scenario.broker.lease_view

    def busy(_lease):
        raise failure

    monkeypatch.setattr(scenario.broker, "lease_view", busy)
    response = _read(_registry(scenario), scenario)
    assert response.status == 503
    assert response.error_code == "orchestrators.read.status_busy"
    with pytest.raises(Exception) as raised:
        controller.read(scenario.workflow_id)
    assert type(raised.value).__name__ == "WorkflowStatusBusyError"
    assert raised.value.__cause__ is failure
    assert "private resource" not in str(raised.value)
    assert "Retry this status read" in str(raised.value)
    # The same observation used by mutation guards still fails closed as before.
    _, saved = controller._current_operation(journal)
    with pytest.raises(sqlite3.OperationalError) as raw:
        controller._resource_status(journal, saved)
    assert raw.value is failure
    assert controller._journal(scenario.workflow_id).snapshot() == journal
    assert (len(scenario.worker.requests), len(scenario.reviewer.requests)) == calls
    monkeypatch.setattr(scenario.broker, "lease_view", real)
    assert controller.read(scenario.workflow_id) == baseline


@pytest.mark.parametrize("kind", ["io", "untyped", "invalid", "receipt"])
def test_status_read_does_not_mislabel_integrity_errors_as_busy(monkeypatch, kind):
    if kind == "invalid":
        failure = ValueError("workflow resource owner mismatch")
    elif kind == "receipt":
        failure = ValueError("workflow resource lease receipt mismatch")
    else:
        failure = sqlite3.OperationalError("database is locked")
        if kind == "io":
            failure.sqlite_errorcode = sqlite3.SQLITE_IOERR
    controller = object.__new__(OrchestrationWorkflowController)

    def failed(_workflow_id):
        raise failure

    monkeypatch.setattr(controller, "_journal", failed)
    with pytest.raises(type(failure)) as raised:
        controller.read("workflow")
    assert raised.value is failure
