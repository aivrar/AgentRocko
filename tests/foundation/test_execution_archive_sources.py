from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agent_rocko.execution_archive_sources import (
    ExecutionArchiveBudgetExhausted,
    ExecutionArchiveIntegrityError,
    ExecutionReadBudget,
    ExecutionSourceReader,
    canonical_bytes,
)
from agent_rocko.harness_event_store import HarnessEventSpec
from agent_rocko.mediated_tool_contracts import READ_ONLY_REFUSAL_CODE, MediatedToolApproval
from agent_rocko.mediated_tool_execution import MediatedToolExecutionError
from tests.foundation.test_mediated_tool_execution import _environment, _executor, _fixture_registry


def _reader(env, **kwargs):
    return ExecutionSourceReader(env.event_store, env.artifact_store, **kwargs)


def _run(env, *, failure=False, value="secret-archive-sentinel-😀"):
    calls = []

    def handler(_context, arguments):
        calls.append(arguments)
        if failure:
            raise ValueError(value)
        return {"nested": {"authorization": value}}

    executor = _executor(env, _fixture_registry(handler))
    invocation = env.invocation("archive-tool", tool_id="fixture.operation", arguments={"value": 3})
    if failure:
        with pytest.raises(MediatedToolExecutionError):
            executor.execute(invocation, env.binding)
    else:
        executor.execute(invocation, env.binding)
    events = executor.events_for_invocation(invocation.invocation_id)
    return calls, [e for e in events if e.event_type == "mediated_tool.prepared"][0], events[-1]


def _append(env, kind, payload, correlation="archive-fixture"):
    return env.event_store.append_command(
        command_id=f"archive-{kind}", command={"kind": kind}, stream_id=env.graph.stream_id,
        stream_kind="operation", session=env.graph.session, operation_id=env.graph.operation_id,
        correlation_id=correlation, events=(HarnessEventSpec(kind, payload),),
    )[0]


def test_real_tool_receipt_and_arguments_recall_without_repeating_effect(tmp_path):
    env = _environment(tmp_path)
    calls, prepared, terminal = _run(env)
    reader = _reader(env)
    arguments = reader.resolve(prepared.stream_id, prepared.sequence)
    result = reader.resolve(terminal.stream_id, terminal.sequence)
    assert arguments.metadata["selector"] == "arguments"
    assert result.metadata["selector"] == "result"
    assert result.metadata["capsule_id"] == "capsule-tool-worker"
    assert "secret-archive-sentinel" not in json.dumps(result.metadata)
    page = reader.recall(arguments, readable_capsule_ids=("capsule-tool-worker",))
    assert page["content"] == '{"value":3}'
    page = reader.recall(result, readable_capsule_ids=("capsule-tool-worker",))
    assert json.loads(page["content"])["nested"]["authorization"] == "secret-archive-sentinel-😀"
    assert len(calls) == 1


@pytest.mark.parametrize("readers", [(), ("capsule-rocko",), ("sibling",)])
def test_parent_and_sibling_cannot_read_raw_worker_results(tmp_path, readers, monkeypatch):
    env = _environment(tmp_path)
    _, _, terminal = _run(env)
    reader = _reader(env)
    record = reader.resolve(terminal.stream_id, terminal.sequence)
    monkeypatch.setattr(env.artifact_store, "read", lambda _: pytest.fail("Unauthorized body read"))
    with pytest.raises(PermissionError):
        reader.recall(record, readable_capsule_ids=readers)


def test_failure_metadata_excludes_detail_but_exact_authorized_receipt_retains_it(tmp_path):
    env = _environment(tmp_path)
    _, _, terminal = _run(env, failure=True)
    reader = _reader(env)
    record = reader.resolve(terminal.stream_id, terminal.sequence)
    assert record.metadata["status"] == "failed"
    assert record.metadata["selector"] == "receipt"
    assert "sentinel" not in json.dumps(record.metadata)
    page = reader.recall(record, readable_capsule_ids=("capsule-tool-worker",))
    assert "sentinel" in json.loads(page["content"])["failure_detail"]


def test_utf8_pages_reconstruct_exact_result_with_fresh_verification(tmp_path):
    env = _environment(tmp_path)
    _, _, terminal = _run(env, value="😀€日" * 9)
    record = _reader(env).resolve(terminal.stream_id, terminal.sequence)
    offset, parts = 0, []
    while offset is not None:
        page = _reader(env).recall(record, readable_capsule_ids=("capsule-tool-worker",), offset=offset, limit=5)
        assert len(page["content"].encode("utf-8")) <= 5
        if page["next_offset"] is not None:
            assert page["next_offset"] > offset
        parts.append(page["content"])
        offset = page["next_offset"]
    assert "".join(parts).encode("utf-8") == env.artifact_store.read(record.artifact)
    contents = "".join(parts).encode("utf-8")
    inside = contents.index("😀".encode("utf-8")) + 1
    with pytest.raises(ExecutionArchiveIntegrityError, match="UTF-8"):
        _reader(env).recall(record, readable_capsule_ids=("capsule-tool-worker",), offset=inside)


@pytest.mark.parametrize("field,value", [("capsule_id", "capsule-rocko"), ("selector", "output"),
                                        ("content_sha256", "0" * 64), ("receipt_sha256", "0" * 64)])
def test_mutable_projection_cannot_change_canonical_owner_or_content(tmp_path, field, value):
    env = _environment(tmp_path)
    _, _, terminal = _run(env)
    record = _reader(env).resolve(terminal.stream_id, terminal.sequence)
    forged = replace(record, metadata={**record.metadata, field: value})
    with pytest.raises(ExecutionArchiveIntegrityError):
        _reader(env).recall(forged, readable_capsule_ids=("capsule-rocko", "capsule-tool-worker"))


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_changed_artifact_between_pages_fails_before_returning_content(tmp_path):
    env = _environment(tmp_path)
    _, _, terminal = _run(env)
    record = _reader(env).resolve(terminal.stream_id, terminal.sequence)
    page = _reader(env).recall(record, readable_capsule_ids=("capsule-tool-worker",), limit=4)
    target = env.artifact_store.root / record.artifact.relative_path
    target.write_bytes(b"x" * record.artifact.size_bytes)
    with pytest.raises(ValueError, match="integrity"):
        _reader(env).recall(record, readable_capsule_ids=("capsule-tool-worker",), offset=page["next_offset"])


def test_budget_is_checked_before_event_or_artifact_io(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    _, _, terminal = _run(env)
    reader = _reader(env, budget=ExecutionReadBudget(events_left=0))
    monkeypatch.setattr(env.event_store, "read_stream_page", lambda *a, **k: pytest.fail("event over budget"))
    with pytest.raises(ExecutionArchiveBudgetExhausted):
        reader.resolve(terminal.stream_id, terminal.sequence)
    reader = _reader(env, budget=ExecutionReadBudget(artifacts_left=0))
    monkeypatch.setattr(env.artifact_store, "read", lambda *a: pytest.fail("artifact over budget"))
    with pytest.raises(ExecutionArchiveBudgetExhausted):
        reader.artifact_bytes(env.artifact_store.put_text("bounded"))


def test_graph_bytes_are_verified_once_per_request_and_again_for_next_request(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    _, prepared, terminal = _run(env)
    observed, original = [], env.artifact_store.read

    def read(artifact):
        observed.append(artifact.media_type)
        return original(artifact)

    monkeypatch.setattr(env.artifact_store, "read", read)
    reader = _reader(env)
    reader.resolve(prepared.stream_id, prepared.sequence)
    reader.resolve(terminal.stream_id, terminal.sequence)
    assert observed == ["application/vnd.agent-rocko.global-work-graph+json"]
    _reader(env).resolve(terminal.stream_id, terminal.sequence)
    assert len(observed) == 2


def _output(env, *, bad_plan=False, content="Published evidence 😀"):
    graph = env.graph.snapshot().graph
    spec = {"workload_id": "tool-workload-1", "capsule_id": "capsule-tool-worker",
            "role": "worker", "routing_phase": "operation.repository-tool.worker"}
    plan = {"schema_version": 1, "operation_id": env.graph.operation_id,
            "owner_capsule_id": "capsule-rocko", "graph_sha256": graph.sha256(),
            "workloads": [{**spec, **({"capsule_id": "wrong"} if bad_plan else {})}]}
    artifact = env.artifact_store.put_bytes(canonical_bytes(plan), media_type="application/vnd.agent-rocko.orchestrator-operation-plan+json")
    _append(env, "orchestrator.operation.plan_bound", {
        "operation_id": env.graph.operation_id, "graph_sha256": graph.sha256(), "plan_artifact": artifact.as_dict(),
    })
    output = env.artifact_store.put_text(content)
    return _append(env, "orchestrator.workload.output_recorded", {
        **spec, "operation_id": env.graph.operation_id, "attempt": 1,
        "artifact": output.as_dict(), "model_result_sha256": "a" * 64,
    })


def test_published_output_preserves_operation_owner_policy(tmp_path):
    env = _environment(tmp_path)
    event = _output(env)
    record = _reader(env).resolve(event.stream_id, event.sequence)
    assert record.metadata["capsule_id"] == "capsule-rocko"
    assert _reader(env).recall(record, readable_capsule_ids=("capsule-rocko",))["content"] == "Published evidence 😀"
    with pytest.raises(PermissionError):
        _reader(env).recall(record, readable_capsule_ids=("capsule-tool-worker",))


def test_output_cannot_override_canonical_plan_owner(tmp_path):
    env = _environment(tmp_path)
    event = _output(env, bad_plan=True)
    with pytest.raises(ExecutionArchiveIntegrityError):
        _reader(env).resolve(event.stream_id, event.sequence)


def test_duplicate_preparation_fails_closed(tmp_path):
    env = _environment(tmp_path)
    _, prepared, terminal = _run(env)
    _append(env, "mediated_tool.prepared", dict(prepared.payload), prepared.correlation_id)
    with pytest.raises(ExecutionArchiveIntegrityError):
        _reader(env).resolve(terminal.stream_id, terminal.sequence)


@pytest.mark.parametrize("defect", ["binding_hash", "envelope_hash", "early", "late", "declined", "invalid_arguments"])
def test_approved_pre_execution_refusal_requires_an_ordered_bound_approval(tmp_path, defect):
    env = _environment(tmp_path)
    registry = _fixture_registry(lambda *_: pytest.fail("Archive verification ran a handler"), effect="external_effect")
    executor = _executor(env, registry)
    invocation = env.invocation("archive-refusal", tool_id="fixture.operation", arguments={"value": 3})
    correlation = f"tool/{invocation.invocation_id}"
    definition = registry.resolve(invocation.tool_id, invocation.tool_version).definition
    binding = {
        "schema_version": invocation.schema_version,
        "invocation_sha256": invocation.invocation_sha256,
        "routing_receipt_sha256": invocation.routing_receipt_sha256,
        "definition_sha256": definition.definition_sha256,
        "catalog_sha256": registry.catalog_sha256,
    }
    approval = MediatedToolApproval("card-1", invocation.invocation_sha256, "first-party-ui:user",
                                    env.now_ns, env.now_ns + 10**12)
    approved = {**binding, "approval": approval.as_dict()}
    if defect == "binding_hash":
        approved["invocation_sha256"] = "0" * 64
    if defect == "envelope_hash":
        approved["approval"]["invocation_sha256"] = "0" * 64

    pending = {**binding, "invocation": invocation.as_dict(), "decision": "require_approval"}
    if defect == "early":
        _append(env, "mediated_tool.approved", approved, correlation)
    _append(env, "mediated_tool.approval_required", pending, correlation)
    if defect not in {"early", "late"}:
        _append(env, "mediated_tool.approved", approved, correlation)
    error_code = {"declined": "approval_declined", "invalid_arguments": "invalid_arguments"}.get(
        defect, READ_ONLY_REFUSAL_CODE)
    now = executor.clock_ns()
    failure = executor._terminal_payload(
        invocation, definition=definition, routing_sha256=invocation.routing_receipt_sha256,
        decision="deny", approval_id=None, status="failed", result_artifact=None, error_code=error_code,
        started_at_ns=now, completed_at_ns=now, prepared_event_hash=None,
    )
    terminal = _append(env, "mediated_tool.failed", failure, correlation)
    if defect == "late":
        _append(env, "mediated_tool.approved", approved, correlation)

    with pytest.raises(ExecutionArchiveIntegrityError):
        _reader(env).resolve(terminal.stream_id, terminal.sequence)
