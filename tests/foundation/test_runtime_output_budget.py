"""Incomplete provider generations never become answers or review evidence."""

import json
from dataclasses import replace

import pytest

import agent_rocko.model_harness_runtime as runtime_module
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_event_store import operation_stream_id, session_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector

from .test_model_harness_runtime import _repository, _runtime, _session
from .test_recursive_operation_request_identity import _arguments, _governed_runtime, _request
from .test_workflow_notification_runtime import NotificationHost


def _truncate(monkeypatch, executor, *, tool_calls=()):
    execute = executor.execute

    def truncated(request, **kwargs):
        return replace(execute(request, **kwargs), finish_reason="length", tool_calls=tool_calls)

    monkeypatch.setattr(executor, "execute", truncated)


def test_recursive_context_failure_retains_redacted_reason_without_dispatch_or_replay(tmp_path):
    runtime, broker = _governed_runtime(tmp_path)
    receipt = broker.admit(_request(runtime, 'context'), now_ns=1001).receipt
    def exhausted(_request, _binding, **_kwargs):
        raise ModelProviderError('context_budget_exhausted', 'Required receipts exceed context capacity')
    arguments = {**_arguments('context'), 'receipt': receipt, 'model_execution': exhausted}
    with pytest.raises(ModelProviderError):
        runtime.execute_borrowed_role(_session(), **arguments)
    stream = operation_stream_id(_session(), 'context')
    events = runtime.store.read_stream(stream)
    failure = next(e for e in events if e.event_type == 'recursive.model.failed')
    assert 'Required receipts exceed context capacity' in failure.payload['failure_detail']
    with pytest.raises((ModelHarnessRuntimeError, ModelProviderError)):
        runtime.execute_borrowed_role(_session(), **arguments)
    assert runtime.store.read_stream(stream) == events and not runtime.worker.requests
    assert broker.snapshot()['active_activity_count'] == 0
    broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                   owner_instance_id='worker-one', operation_id='context', now_ns=1005,
                   reason='terminal context test failure')
    assert not broker.active_leases()


def _evidence(runtime, stream_id, *, content=None):
    events = runtime.store.read_stream(stream_id)
    failures = [e for e in events if e.event_type == "model.execution.output-exhausted"]
    assert len(failures) == 1
    event = failures[0]
    artifact = runtime_module._artifact(event.payload["result_artifact"])
    raw = runtime.artifacts.read(artifact)
    retained = json.loads(raw)
    assert retained["request_id"] == event.payload["model_request_id"]
    assert retained["finish_reason"] == "length"
    if content is not None:
        assert retained["content"] == content
    assert not any(e.event_type in {
        "chat.assistant.message", "model.inference.completed", "recursive.model.completed",
        "operation.completed", "model.reviewer.completed",
    } for e in events)
    assert runtime.store.verify_stream(stream_id)
    return events, retained, raw


@pytest.mark.parametrize("mode", ["chat", "infer", "custom_chat", "notification"])
@pytest.mark.parametrize("content", ["", "An answer that ends mid sentence"])
def test_partial_plain_and_callback_responses_keep_evidence_and_release_ownership(
    tmp_path, monkeypatch, mode, content,
):
    runtime, broker = _governed_runtime(tmp_path)
    # The recursive fixture reserves no interactive capacity; ordinary chat
    # requires its real protected interactive reserve.
    broker = GlobalResourceBroker(tmp_path / "interactive.sqlite3", ResourceBudget(
        ResourceVector(2000, 2_000_000_000, 16, 0, 0, {}),
        ResourceVector(100, 10_000_000, 1, 0, 0, {}),
        ResourceVector(0, 0, 0, 0, 0, {}),
    ))
    runtime.resource_governor.broker = broker
    runtime.worker.outputs[:] = [content]
    calls = (ModelToolCall("partial-call", "example_tool", {"value": 1}),)
    _truncate(monkeypatch, runtime.worker, tool_calls=calls)
    streamed = []
    session = _session()
    request = ModelRequest("limited", (ModelMessage("user", "Answer once."),))
    host = NotificationHost(runtime, runtime.worker) if mode == "notification" else None

    def invoke():
        if mode == "infer":
            return runtime.infer(session, request, on_stream_event=streamed.append)
        if host is not None:
            return host.call(on_stream_event=streamed.append)
        kwargs = {}
        if mode == "custom_chat":
            kwargs["model_execution"] = lambda req, _binding, **kw: runtime.worker.execute(req, **kw)
        return runtime.chat(session, request_id="limited", prompt="Answer once.",
                            on_stream_event=streamed.append, **kwargs)

    with pytest.raises(ModelProviderError) as caught:
        invoke()
    assert caught.value.code == "output_budget_exhausted"
    events, retained, raw = _evidence(runtime, session_stream_id(session), content=content)
    assert retained["tool_calls"] == [call.as_dict() for call in calls]
    assert len(runtime.worker.requests) == 1
    assert not runtime.reviewer.requests
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_activity_count"] == 0
    assert runtime.route_activity(runtime.worker.route)["active_invocation_count"] == 0
    assert not any(event.event_type == "activity.progress" and event.activity.get("label") == "Model response received"
                   for event in streamed)
    with pytest.raises((ModelHarnessRuntimeError, ModelProviderError)):
        invoke()
    assert len(runtime.worker.requests) == 1
    assert runtime.store.read_stream(session_stream_id(session)) == events
    assert _evidence(runtime, session_stream_id(session))[2] == raw
    if host is not None:
        host.assert_released()


@pytest.mark.parametrize("role", ["worker", "reviewer"])
def test_truncated_worker_or_valid_json_review_cannot_complete_analysis(tmp_path, monkeypatch, role):
    runtime, worker, reviewer = _runtime(tmp_path, ["Verified source evidence."])
    _truncate(monkeypatch, worker if role == "worker" else reviewer)
    with pytest.raises(ModelProviderError) as caught:
        runtime.analyze_repository(
            _session(), operation_id="analysis", request_id="analysis-request",
            objective="Read the sample.", repository_root=_repository(tmp_path),
            inspection_paths=("sample.txt",), start=True,
        )
    assert caught.value.code == "output_budget_exhausted"
    _, retained, _ = _evidence(runtime, operation_stream_id(_session(), "analysis"))
    if role == "reviewer":
        assert json.loads(retained["content"])["verdict"] == "approved"
    else:
        assert not reviewer.requests
    assert runtime.route_activity(worker.route)["active_invocation_count"] == 0
    assert runtime.route_activity(reviewer.route)["active_invocation_count"] == 0


@pytest.mark.parametrize("callback", [False, True])
def test_recursive_borrowed_result_keeps_partial_evidence_without_readmission(tmp_path, monkeypatch, callback):
    runtime, broker = _governed_runtime(tmp_path)
    _truncate(monkeypatch, runtime.worker)
    request = _request(runtime, "recursive")
    receipt = broker.admit(request, now_ns=1001).receipt
    arguments = {**_arguments("recursive"), "receipt": receipt}
    if callback:
        arguments["model_execution"] = lambda req, _binding, **kw: runtime.worker.execute(req, **kw)
    with pytest.raises(ModelProviderError) as caught:
        runtime.execute_borrowed_role(_session(), **arguments)
    assert caught.value.code == "output_budget_exhausted"
    events, _, _ = _evidence(runtime, operation_stream_id(_session(), "recursive"))
    with pytest.raises((ModelHarnessRuntimeError, ModelProviderError)):
        runtime.execute_borrowed_role(_session(), **arguments)
    assert len(runtime.worker.requests) == 1
    assert runtime.store.read_stream(operation_stream_id(_session(), "recursive")) == events
    assert broker.snapshot()["active_activity_count"] == 0
    # The caller still owns the borrowed lease and releases it exactly once.
    broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                   owner_instance_id="worker-one", operation_id="recursive", now_ns=1005,
                   reason="terminal test failure")
    assert not broker.active_leases()


@pytest.mark.parametrize("mode", ["chat", "infer", "worker", "reviewer", "notification"])
def test_legacy_truncated_success_is_rejected_without_rewriting_or_model_replay(tmp_path, monkeypatch, mode):
    runtime, worker, reviewer = _runtime(tmp_path, ["Old incomplete output."])
    _truncate(monkeypatch, reviewer if mode == "reviewer" else worker)
    session = _session()
    repository = _repository(tmp_path)
    request = ModelRequest("legacy", (ModelMessage("user", "Answer once."),))
    host = NotificationHost(runtime, worker) if mode == "notification" else None

    def invoke():
        if mode == "chat":
            return runtime.chat(session, request_id="legacy", prompt="Answer once.")
        if mode == "infer":
            return runtime.infer(session, request, model_executor=worker, model_route_ref="fixed-test")
        if host is not None:
            return host.call()
        return runtime.analyze_repository(session, operation_id="analysis", request_id="legacy",
                                          objective="Read once.", repository_root=repository,
                                          inspection_paths=("sample.txt",), start=True)

    # Produce a real immutable old-style stream with only the former completion
    # behavior restored. No database rows or hashes are fabricated or rewritten.
    reader = runtime_module._model_result
    with monkeypatch.context() as legacy:
        legacy.setattr(runtime, "_reject_truncated_result", lambda *a, **kw: None)
        legacy.setattr(runtime_module, "_model_result", lambda v: replace(
            reader({**v, "finish_reason": "stop"}), finish_reason=v["finish_reason"],
        ))
        assert invoke().status == "completed"
    stream_id = (operation_stream_id(session, "analysis") if mode in {"worker", "reviewer"}
                 else session_stream_id(session))
    before = runtime.store.read_stream(stream_id)
    with pytest.raises(ModelProviderError) as caught:
        invoke()
    assert caught.value.code == "output_budget_exhausted"
    if mode == "infer":
        with pytest.raises(ModelProviderError):
            runtime.completed_inference(session, request, model_route_ref="fixed-test")
    assert runtime.store.read_stream(stream_id) == before
    assert len(worker.requests) == 1
    assert len(reviewer.requests) == int(mode in {"worker", "reviewer"})
