"""Failed cleanup remains visible and cannot be mistaken for a retryable error."""
import json
from dataclasses import replace

import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
from agent_rocko.model_provider import (
    ModelExecutionCancelled, ModelProviderCleanupError, ModelProviderError,
)
from agent_rocko.operation_debug_log import activity_detail
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_task_budget import _approve, _compose, _events, _one, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _fixture_registry


@pytest.mark.parametrize("primary", [
    None, ModelProviderError("timeout", "Original timeout"), ModelExecutionCancelled(),
    RuntimeError("Original callback failed"),
])
def test_activity_cleanup_failure_is_durable_and_keeps_original_cause(tmp_path, monkeypatch, primary):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [
        ("Finished", ()) if primary is None else primary,
    ])
    composition = _compose(environment, provider)
    original_confirm = environment.broker.confirm_activity_stopped

    def cannot_confirm(**kwargs):
        raise RuntimeError("PRIVATE storage diagnostic")

    progress = []
    with monkeypatch.context() as scoped:
        scoped.setattr(environment.broker, "confirm_activity_stopped", cannot_confirm)
        with pytest.raises(ModelProviderCleanupError) as stopped:
            composition.runner.run(replace(_request(), stream=True), on_stream_event=progress.append)
        assert stopped.value.code == "resource_release_failed"
        assert stopped.value.primary_error is primary
        assert stopped.value.__cause__ is primary
        failed = _one(_events(environment), "mediated_model_turn.model_failed")
        assert failed.payload["error_code"] == "resource_release_failed"
        detail = json.loads(failed.payload["failure_detail"])
        assert detail["cleanup_failure_code"] == "resource_release_failed"
        if isinstance(primary, ModelProviderError):
            assert detail["primary_failure_code"] == primary.code
        assert "PRIVATE" not in json.dumps(dict(failed.payload))
        assert not [event for event in _events(environment)
                    if event.event_type == "mediated_model_turn.completed"]
        assert environment.broker.snapshot()["active_activity_count"] == 1
        assert progress[-1].activity["status"] == "failed"
        assert "resource_release_failed" in progress[-1].activity["detail"]
        # Restoring the journal in a new runner may not retry terminal work.
        fresh = _compose(environment, provider)
        with pytest.raises(ModelProviderCleanupError) as replay:
            fresh.runner.run(replace(_request(), stream=True))
        assert replay.value.code == "resource_release_failed"
        assert len(provider.requests) == 1

    # The fixture's provider has returned; retire only its exact owned activity.
    active, = environment.broker.activity_bindings(active_only=True)
    original_confirm(
        lease_id=active.lease_id, fencing_token=environment.fencing_token,
        owner_instance_id="capsule-tool-worker", operation_id="operation-tool-1",
        activity_kind=active.activity_kind, activity_id=active.activity_id,
        now_ns=composition.runner.tool_executor.clock_ns(), reason="fixture_cleanup_confirmed",
    )
    assert environment.broker.snapshot()["active_activity_count"] == 0


def test_nested_cleanup_failures_preserve_both_stages_without_raw_diagnostics():
    primary = ModelProviderError("cli_exit_error", "Original model failure", process_returncode=1)
    native = ModelProviderCleanupError("cli_cleanup_failed", primary)
    activity = ModelProviderCleanupError("resource_release_failed", native)
    detail = json.loads(activity_detail(activity))
    assert detail["cleanup_failure_code"] == "resource_release_failed"
    assert detail["primary_failure"]["cleanup_failure_code"] == "cli_cleanup_failed"
    assert detail["primary_failure"]["primary_failure_code"] == "cli_exit_error"
    assert detail["primary_failure"]["primary_failure"]["message"] == "Original model failure"


def test_cleanup_failure_after_approved_write_never_repeats_completed_effect(tmp_path):
    environment = _environment(tmp_path)
    calls = []

    def write_once(_context, arguments):
        calls.append(arguments["value"])
        with (environment.root / "effect.txt").open("x") as stream:
            stream.write(str(arguments["value"]))
        return {"written": arguments["value"]}

    registry = _fixture_registry(write_once, effect="workspace_write")
    failure = ModelProviderCleanupError("cli_cleanup_failed", ModelProviderError("timeout", "Timed out"))
    provider = _ScriptedProvider(environment.binding.route, [
        ("", (ModelToolCall("write-once", "fixture_operation", {"value": 3}),)), failure,
    ])
    composition = _compose(environment, provider, registry)
    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        composition.runner.run(_request())
    _approve(environment, composition, pending.value.invocation)
    with pytest.raises(ModelProviderCleanupError) as stopped:
        composition.runner.run(_request())
    assert stopped.value is failure
    receipt = composition.runner.tool_executor.terminal_receipt(pending.value.invocation.invocation_id)
    assert receipt.status == "succeeded"
    assert (environment.root / "effect.txt").read_text() == "3"
    fresh = _compose(environment, provider, registry)
    with pytest.raises(ModelProviderCleanupError) as replay:
        fresh.runner.run(_request())
    assert replay.value.code == "cli_cleanup_failed"
    assert replay.value.primary_error.code == "timeout"
    assert len(provider.requests) == 2 and calls == [3]
    assert fresh.runner.tool_executor.terminal_receipt(pending.value.invocation.invocation_id) == receipt
    assert environment.broker.snapshot()["active_activity_count"] == 0


@pytest.mark.parametrize("code", ["timeout", "PRIVATE", None, [], True])
def test_cleanup_code_is_closed_to_arbitrary_labels(code):
    with pytest.raises(ValueError):
        ModelProviderCleanupError(code)


def test_cleanup_projection_remains_bounded_with_recursive_input():
    error = ModelProviderCleanupError("cli_cleanup_failed")
    error.primary_error = error
    detail = activity_detail(error)
    assert "TRUNCATED" in detail
    assert len(detail.encode()) <= 6000


def test_cleanup_metadata_uses_normal_redaction_even_if_exception_was_modified():
    error = ModelProviderCleanupError("cli_cleanup_failed")
    # Exception fields are mutable. Diagnostic projection must still apply
    # its own redaction and collection bounds after constructor validation.
    error.code = {"api_key": "PRIVATE-credential", "entries": list(range(1000))}
    detail = activity_detail(error)
    projected = json.loads(detail)["cleanup_failure_code"]
    assert projected["api_key"] == "[REDACTED]"
    assert "PRIVATE-credential" not in detail
    assert len(projected["entries"]) < 1000
    assert len(detail.encode()) <= 6000
