"""Public failures preserve actionable causes without copying diagnostic text."""

import json

import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor

from .test_recursive_operation_supervisor import _authority, _clock, _work


class _MisleadingCode(str):
    def __hash__(self):
        return hash("timeout")

    def __eq__(self, _other):
        return True


@pytest.mark.parametrize("code,expected", [
    ("output_budget_exhausted", "output_budget_exhausted"),
    ("context_budget_exhausted", "context_budget_exhausted"),
    ("timeout", "timeout"),
    ("cli_exit_error", "cli_exit_error"),
    ("cli_cleanup_failed", "cli_cleanup_failed"),
    ("resource_release_failed", "resource_release_failed"),
    ("upstream_status", "upstream_status"),
    ("cli_start_busy", "cli_start_busy"),
    ("invalid_tool_protocol", "invalid_tool_protocol"),
    ("SECRET-unrecognized-provider-code", "ModelProviderError"),
    (["SECRET-invalid-code"], "ModelProviderError"),
    (_MisleadingCode("SECRET-custom-string"), "ModelProviderError"),
])
def test_failure_cause_is_retained_without_sensitive_text_or_retry(tmp_path, code, expected):
    authority, broker = _authority(tmp_path, (_work("worker"), _work("review", ("worker",))))
    calls = []

    def execute(_context):
        calls.append("worker")
        raise ModelProviderError(code, "SECRET-provider-message", status_code=500)

    def review(_context):
        calls.append("review")
        raise AssertionError("Failed worker must not be reviewed")

    supervisor = RecursiveOperationSupervisor(authority, broker, {"worker": execute, "review": review}, clock_ns=_clock())
    result = supervisor.run(run_id="diagnostic-trial")
    state = next(item for item in result.snapshot.workloads if item.workload_id == "worker")
    assert state.state == "failed"
    assert state.failure_reason == "executor_error:" + expected
    assert "SECRET" not in json.dumps(result.snapshot.as_dict())
    assert calls == ["worker"]
    assert broker.snapshot()["active_count"] == 0
    assert broker.lease_view(state.lease_id).status == "released"

    # Re-observation of terminal work preserves the exact failure and never
    # attempts the provider again, regardless of whether the code seems transient.
    repeated = supervisor.run(run_id="diagnostic-observation")
    repeated_state = next(item for item in repeated.snapshot.workloads if item.workload_id == "worker")
    assert repeated_state == state
    assert calls == ["worker"]


def test_untyped_exception_cannot_supply_a_provider_failure_code(tmp_path):
    authority, broker = _authority(tmp_path, (_work("worker"),))

    def execute(_context):
        error = ValueError("SECRET-untyped-message")
        error.code = "timeout"
        raise error

    result = RecursiveOperationSupervisor(authority, broker, {"worker": execute}, clock_ns=_clock()).run(run_id="untyped")
    assert result.snapshot.workloads[0].failure_reason == "executor_error:ValueError"
    assert "SECRET" not in json.dumps(result.snapshot.as_dict())
    assert broker.snapshot()["active_count"] == 0


def test_blocked_author_output_is_identified_without_disclosure_or_retry(tmp_path):
    from agent_rocko.staged_self_build import _candidate_id

    authority, broker = _authority(tmp_path, (_work("author"), _work("review", ("author",))))
    calls = []

    def execute(_context):
        calls.append("author")
        _candidate_id("Blocked: SECRET-evidence is unavailable in this role.")

    def review(_context):
        raise AssertionError("Invalid candidate output cannot reach a reviewer")

    supervisor = RecursiveOperationSupervisor(
        authority, broker, {"author": execute, "review": review}, clock_ns=_clock())
    result = supervisor.run(run_id="blocked-author")
    state = next(row for row in result.snapshot.workloads if row.workload_id == "author")
    assert state.state == "failed"
    assert state.failure_reason == "executor_error:CandidateHandoffError"
    assert "SECRET" not in json.dumps(result.snapshot.as_dict())
    assert broker.snapshot()["active_count"] == 0
    assert broker.lease_view(state.lease_id).status == "released"
    repeated = supervisor.run(run_id="observe-blocked-author")
    assert next(row for row in repeated.snapshot.workloads if row.workload_id == "author") == state
    assert calls == ["author"]
