"""Source281 (C): a limit AR enforces says what it was, in AR's own words and whole numbers only."""
import json
import re
from pathlib import Path

import pytest

from agent_rocko.harness_reportable_errors import (
    MAX_REPORTABLE_MESSAGE_BYTES, MAX_REPORTABLE_NUMBER, REPORTABLE, HarnessReportableError, reportable,
    reportable_reason_code,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor

from .test_recursive_operation_supervisor import _authority, _clock, _work

ROOT = Path(__file__).resolve().parents[2]


class _Wide(int):
    def __format__(self, spec):
        return "SECRET-" + "x" * 500


def _numbers(code, value):
    return {name: value for name in re.findall(r"\{(\w+)\}", REPORTABLE[code])}


@pytest.mark.parametrize("code", sorted(REPORTABLE))
def test_every_template_fits_its_bound_at_the_largest_numbers(code):
    error = HarnessReportableError(code, **_numbers(code, MAX_REPORTABLE_NUMBER))
    assert len(str(error).encode("utf-8")) <= MAX_REPORTABLE_MESSAGE_BYTES
    assert reportable(error) is error and error.reportable_code == code
    assert isinstance(error, ValueError)  # Never a ModelProviderError: the failure-step table must not see it.


@pytest.mark.parametrize("value", ["SECRET-text", True, 1.5, -1, MAX_REPORTABLE_NUMBER + 1, _Wide(3), None])
def test_only_bounded_whole_numbers_reach_a_message(value):
    with pytest.raises(TypeError):
        HarnessReportableError("evidence_prompt_over_bound", bytes=value, limit=262144)


def test_an_unregistered_code_or_a_subclass_is_not_reportable():
    with pytest.raises(TypeError):
        HarnessReportableError("SECRET-free-text", bytes=1, limit=2)

    class Sub(HarnessReportableError):
        pass

    assert reportable(Sub("evidence_prompt_over_bound", bytes=1, limit=2)) is None
    assert reportable(ValueError("evidence prompt exceeds byte bound")) is None
    assert reportable_reason_code("executor_error:evidence_prompt_over_bound") == "evidence_prompt_over_bound"
    assert reportable_reason_code("executor_error:ValueError") is None
    assert reportable_reason_code("waiting_resolver_error:evidence_prompt_over_bound") is None


def test_each_template_keeps_the_old_message_as_its_opening_words():
    old = {"public_evidence_over_bound": "Public source evidence exceeds byte bound; no sources were silently omitted",
           "public_evidence_rounds_over_bound":
               "Public source evidence exceeds byte bound; no sources were silently omitted",
           "evidence_artifact_over_bound": "evidence prompt exceeds byte bound",
           "evidence_prompt_over_bound": "evidence prompt exceeds byte bound",
           "observation_evidence_over_bound": "Workflow observation evidence exceeds byte bound"}
    assert set(old) == set(REPORTABLE)
    for code, opening in old.items():
        assert REPORTABLE[code].startswith(opening)


def test_the_supervisor_keeps_the_code_and_logs_the_numbers(tmp_path):
    authority, broker = _authority(tmp_path, (_work("worker"),))
    log = OperationDebugLog(tmp_path / "log")
    rows = []
    log.add_record_sink(rows.append)

    def execute(_context):
        raise HarnessReportableError("public_evidence_over_bound", bytes=300_000, sources=41, limit=131_072)

    result = RecursiveOperationSupervisor(authority, broker, {"worker": execute}, clock_ns=_clock(),
                                          debug_log=log).run(run_id="reportable")
    state = result.snapshot.workloads[0]
    assert state.state == "failed" and state.failure_reason == "executor_error:public_evidence_over_bound"
    assert broker.snapshot()["active_count"] == 0
    log.settle()
    row, = [row for row in rows if row.get("event_type") == "harness.supervisor.workload.limit_reached"]
    assert "300000 bytes from 41 web results" in row["message"] and "131072" in row["message"]
    assert row["details"]["code"] == "public_evidence_over_bound" and row["details"]["workload_id"] == "worker"


def test_a_plain_value_error_still_keeps_only_its_class_name(tmp_path):
    authority, broker = _authority(tmp_path, (_work("worker"),))

    def execute(_context):
        raise ValueError("SECRET evidence prompt exceeds byte bound")

    result = RecursiveOperationSupervisor(authority, broker, {"worker": execute}, clock_ns=_clock()).run(run_id="plain")
    assert result.snapshot.workloads[0].failure_reason == "executor_error:ValueError"
    assert "SECRET" not in json.dumps(result.snapshot.as_dict())


def test_the_panels_explain_every_registered_code_and_only_those():
    text = (ROOT / "src/agent_rocko/ui/saved-chat-activity.js").read_text(encoding="utf-8")
    block = text[text.index("export const HARNESS_LIMIT_EXPLANATIONS"):]
    block = block[:block.index("});")]
    assert set(re.findall(r"^\s+(\w+): \"", block, re.M)) == set(REPORTABLE)


class _NoFabric:
    def __getattr__(self, name):
        raise AssertionError("recovery inspected saved model calls for a harness limit: " + name)


@pytest.mark.parametrize("code", sorted(REPORTABLE))
def test_recovery_refuses_a_harness_limit_before_looking_for_another_route(code):
    from types import SimpleNamespace

    from agent_rocko.workflow_failure_recovery import NotRecoverable, WorkflowFailureRecovery

    recovery = WorkflowFailureRecovery(SimpleNamespace(fabric=_NoFabric()))
    spec = {"workload_id": "ra", "role": "reviewer"}
    config = {"policy": {"failure_recovery": {"retry_once": True}, "max_repair_rounds": 3}}
    entry = {"context": {"original_workloads": [spec]}, "workloads": [spec], "round_index": 0, "operation_id": "op"}
    saved = {"operation": {"workloads": [{"workload_id": "ra", "state": "failed",
                                          "failure_reason": "executor_error:" + code}]}}
    with pytest.raises(NotRecoverable, match="harness_limit_not_retried_on_another_route"):
        recovery.plan(config, entry, saved, [])


def test_a_template_over_the_byte_bound_is_refused(monkeypatch):
    from agent_rocko import harness_reportable_errors as errors

    monkeypatch.setitem(errors.REPORTABLE, "evidence_prompt_over_bound", "é" * 200 + " {bytes} {limit}")
    with pytest.raises(TypeError, match="over its bound"):
        HarnessReportableError("evidence_prompt_over_bound", bytes=1, limit=2)  # 200 characters, 400+ bytes.


def test_the_same_limit_on_another_workload_counts_as_the_same_failure():
    from types import SimpleNamespace

    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController

    signature = OrchestrationWorkflowController._failure_signature
    first = signature(SimpleNamespace(), {"reason": "evidence_artifact_over_bound:ra", "rounds": []})
    second = signature(SimpleNamespace(), {"reason": "evidence_artifact_over_bound:rb", "rounds": []})
    assert first == second == ("evidence_artifact_over_bound", (), 0)
