from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest

from agent_rocko.contract_spine import (
    SESSION_IDENTITY_SCHEMA_VERSION,
    SessionIdentity,
)
from agent_rocko.context_checkpoint import CheckpointAwareContextProjector
from agent_rocko.harness_event_store import (
    MAX_HARNESS_EVENT_PAYLOAD_BYTES,
    HarnessEventStore,
    operation_stream_id,
    session_stream_id,
)
from agent_rocko.harness_routing import (
    HarnessRoutingPolicy,
    default_harness_routing_policy,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor
from agent_rocko.model_harness_runtime import (
    ExplicitOperationStartRequired,
    HarnessOperationCancelled,
    HarnessOperationPaused,
    IndeterminateModelAttempt,
    ModelHarnessRuntime,
    ModelHarnessRuntimeError,
    ModelHarnessUnavailable,
    RoutingPolicyRebindBlocked,
    RoutingPolicyRebindConflict,
)
from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelMessage,
    ModelRequest,
    ModelRoute,
    ModelStreamEvent,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.production_learning import ProductionLearningTrajectoryRecorder


def _review_output(summary: str, verdict: str = "approved"):
    """Model fixture cites the artifact actually supplied in this request."""
    def respond(request):
        payload = json.loads(next(
            message.content for message in reversed(request.messages)
            if message.role == "user"
        ))
        return json.dumps({
            "verdict": verdict,
            "summary": summary,
            "evidence_sha256": [payload["artifact_sha256"]],
            "blocking_findings": [] if verdict == "approved" else [summary],
        })
    return respond


class FakeExecutor:
    def __init__(
        self,
        provider_id: str,
        model: str,
        outputs: list[str | BaseException],
        *,
        port: int,
    ) -> None:
        self.route = ModelRoute(
            provider_id=provider_id,
            endpoint=f"http://127.0.0.1:{port}/v1",
            model=model,
        )
        self.outputs = outputs
        self.requests = []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        if not self.outputs:
            raise AssertionError("unexpected model execution")
        output = self.outputs.pop(0)
        if callable(output):
            output = output(request)
        if isinstance(output, BaseException):
            raise output
        if on_stream_event is not None:
            on_stream_event(ModelStreamEvent(1, "content.delta", delta=output))
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=output,
            finish_reason="stop",
            usage=None,
            started_at_ns=1,
            completed_at_ns=2,
            latency_ms=1,
            time_to_first_token_ms=0.5 if request.stream else None,
            stream_event_count=1 if request.stream else 0,
            response_sha256=hashlib.sha256(output.encode()).hexdigest(),
        )


class ToolCallExecutor(FakeExecutor):
    def __init__(self) -> None:
        super().__init__("worker.test", "worker-model", [], port=18001)

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        del cancellation, on_stream_event
        self.requests.append(request)
        output = "I need exact health evidence."
        call = ModelToolCall(
            "call-health",
            "application_system_health",
            {"payload_json": '{"action":"health"}'},
        )
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=output,
            finish_reason="tool_calls",
            usage=None,
            started_at_ns=1,
            completed_at_ns=2,
            latency_ms=1,
            time_to_first_token_ms=None,
            stream_event_count=0,
            response_sha256=hashlib.sha256(output.encode()).hexdigest(),
            tool_calls=(call,),
        )


class ResultFactoryExecutor(FakeExecutor):
    def __init__(self, factory) -> None:
        super().__init__("worker.test", "worker-model", [], port=18001)
        self.factory = factory

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        del cancellation, on_stream_event
        self.requests.append(request)
        return self.factory(request)


class InterruptOnceExecutor(FakeExecutor):
    def __init__(
        self,
        output: str,
        *,
        provider_id: str = "worker.test",
        model: str = "worker-model",
        port: int = 18001,
    ) -> None:
        super().__init__(provider_id, model, [output], port=port)
        self.started = threading.Event()
        self._first = True

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        if self._first:
            self._first = False
            self.requests.append(request)
            self.started.set()
            deadline = time.monotonic() + 5
            while cancellation is not None and not cancellation.is_set():
                if time.monotonic() >= deadline:
                    raise AssertionError("test operation was not interrupted")
                time.sleep(0.005)
            if cancellation is None:
                raise AssertionError("test operation has no cancellation signal")
            raise ModelExecutionCancelled()
        return super().execute(
            request,
            cancellation=cancellation,
            on_stream_event=on_stream_event,
        )


class RouteMutatingCancelledExecutor(FakeExecutor):
    def __init__(self) -> None:
        super().__init__("worker.test", "worker-model", [], port=18001)
        self.original_route = self.route
        self.replacement_route = ModelRoute(
            provider_id="replacement.test",
            endpoint="http://127.0.0.1:18003/v1",
            model="replacement-model",
        )

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        del request, cancellation, on_stream_event
        self.route = self.replacement_route
        raise ModelExecutionCancelled()


class ConcurrentRoleExecutor(FakeExecutor):
    def __init__(self) -> None:
        super().__init__("worker.test", "worker-model", [], port=18001)
        self.barrier = threading.Barrier(2)

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        self.barrier.wait(timeout=5)
        operation = any(
            "Durable operation objective:" in message.content
            for message in request.messages
        )
        output = "Concurrent analysis" if operation else "Concurrent chat"
        if on_stream_event is not None:
            on_stream_event(ModelStreamEvent(1, "content.delta", delta=output))
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=output,
            finish_reason="stop",
            usage=None,
            started_at_ns=1,
            completed_at_ns=2,
            latency_ms=1,
            time_to_first_token_ms=0.5,
            stream_event_count=1,
            response_sha256=hashlib.sha256(output.encode()).hexdigest(),
        )


def _session(name: str = "session-1") -> SessionIdentity:
    return SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        "build-1",
        "instance-1",
        name,
    )


def _runtime(
    root: Path,
    worker_outputs: list[str | BaseException],
    reviewer_outputs: list[str | BaseException] | None = None,
) -> tuple[ModelHarnessRuntime, FakeExecutor, FakeExecutor]:
    worker = FakeExecutor("worker.test", "worker-model", worker_outputs, port=18001)
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        reviewer_outputs or [_review_output('verified', 'approved')],
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(root / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=root / "artifacts",
    )
    return runtime, worker, reviewer


def test_default_runtime_composes_verified_checkpoint_aware_context(tmp_path):
    runtime, _worker, _reviewer = _runtime(tmp_path, [])

    assert isinstance(runtime.context_projector, CheckpointAwareContextProjector)
    assert runtime.context_projector.checkpoint_store is runtime.context_checkpoint_store
    assert runtime.context_checkpoint_store.event_store is runtime.store
    assert runtime.context_checkpoint_store.artifact_store is runtime.artifacts


def test_automatic_checkpoint_keeps_chat_running_without_erasing_history(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok'] * 6)
    runtime.context_projector = CheckpointAwareContextProjector(
        runtime.context_checkpoint_store, max_bytes=8192)
    session = _session('capsule-auto-fixture')
    stream = session_stream_id(session)
    for index in range(6):
        prompt = f'Exact request {index}: ' + 'x' * 2000
        outcome = runtime.chat(session, request_id=f'auto-{index}', prompt=prompt)
        assert outcome.status == 'completed'
        assert any(message.content == prompt for message in worker.requests[-1].messages)
        assert outcome.context.projected_bytes <= 8192
    events = runtime.store.read_stream(stream)
    commits = [event for event in events if event.event_type == 'context.checkpoint.committed']
    assert 1 <= len(commits) < 6
    assert len([event for event in events if event.event_type == 'chat.user.message']) == 6
    assert len([event for event in events if event.event_type == 'chat.assistant.message']) == 6
    from agent_rocko.context_checkpoint import ContextCheckpointArtifact
    last = commits[-1]
    checkpoint = runtime.context_checkpoint_store.load(ContextCheckpointArtifact.from_dict({
        'checkpoint_id': last.payload['checkpoint_id'],
        'checkpoint_sha256': last.payload['checkpoint_sha256'],
        'artifact': last.payload['artifact']}))
    assert checkpoint.capsule_id == 'auto-fixture'
    assert checkpoint.trigger == 'high_watermark' and checkpoint.omitted_event_ids
    chat_ids = {event.event_id for event in events if event.event_type == 'chat.user.message'}
    assert not chat_ids.intersection(checkpoint.required_event_ids)
    count = len(events)
    replay = runtime.chat(session, request_id='auto-5', prompt='Exact request 5: ' + 'x' * 2000)
    assert replay.replayed and len(worker.requests) == 6
    assert len(runtime.store.read_stream(stream)) == count


def test_precancelled_chat_does_not_create_an_automatic_checkpoint(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok'] * 3)
    session = _session()
    for index in range(3):
        runtime.chat(session, request_id=f'old-{index}', prompt='x' * 2000)
    runtime.context_projector = CheckpointAwareContextProjector(
        runtime.context_checkpoint_store, max_bytes=8192)
    cancellation = threading.Event()
    cancellation.set()
    with pytest.raises(ModelExecutionCancelled):
        runtime.chat(session, request_id='cancel-pressure', prompt='new prompt', cancellation=cancellation)
    events = runtime.store.read_stream(session_stream_id(session))
    assert not any(event.event_type == 'context.checkpoint.committed' for event in events)
    assert events[-1].event_type == 'chat.turn.cancelled'
    assert len(worker.requests) == 3


def _controlled_runtime(
    root: Path, output: str = "Analysis after continuation"
) -> tuple[ModelHarnessRuntime, InterruptOnceExecutor, FakeExecutor]:
    worker = InterruptOnceExecutor(output)
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    return (
        ModelHarnessRuntime(
            HarnessEventStore(root / "harness.sqlite3"),
            worker,
            reviewer=reviewer,
            artifact_root=root / "artifacts",
        ),
        worker,
        reviewer,
    )


def test_fixed_route_activity_is_live_bounded_and_released_after_cancellation(
    tmp_path: Path,
):
    runtime, worker, _reviewer = _controlled_runtime(tmp_path)
    cancellation = threading.Event()
    errors: list[BaseException] = []

    def invoke() -> None:
        try:
            runtime.infer(
                _session("route-activity"),
                ModelRequest(
                    "route-activity-request",
                    (ModelMessage("user", "Observe fixed route occupancy."),),
                ),
                cancellation=cancellation,
            )
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=invoke, name="test-fixed-route-activity")
    thread.start()
    assert worker.started.wait(timeout=5)
    activity = runtime.route_activity(worker.route)
    assert {key: value for key, value in activity.items() if key != "active_calls"} == {
        "active_invocation_count": 1,
        "queueing_enabled": True,
        "queued_invocation_count": 0,
        "accepting": True,
    }
    assert isinstance(activity["active_calls"], list) and len(activity["active_calls"]) == 1
    assert set(activity["active_calls"][0]) == {"route_ref", "owner", "purpose", "model"}
    assert activity["active_calls"][0]["model"] == worker.route.model

    cancellation.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert errors and isinstance(errors[0], ModelExecutionCancelled)
    after = runtime.route_activity(worker.route)
    assert after["active_invocation_count"] == 0
    assert after["active_calls"] == []

    runtime.stop_active()
    assert runtime.route_activity(worker.route)["accepting"] is False


def test_fixed_route_activity_pins_identity_and_preserves_provider_exception(
    tmp_path: Path,
):
    worker = RouteMutatingCancelledExecutor()
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
    )

    with pytest.raises(ModelExecutionCancelled):
        runtime.infer(
            _session("route-identity"),
            ModelRequest(
                "route-identity-request",
                (ModelMessage("user", "Preserve the original route identity."),),
            ),
        )

    assert runtime.route_activity(worker.original_route)["active_invocation_count"] == 0
    assert (
        runtime.route_activity(worker.replacement_route)["active_invocation_count"] == 0
    )


def _repository(root: Path) -> Path:
    repository = root / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("evidence", encoding="utf-8")
    return repository


def _operation_arguments(repository: Path) -> dict:
    return {
        "operation_id": "operation-1",
        "request_id": "request-1",
        "objective": "Analyze the sample",
        "repository_root": repository,
        "inspection_paths": ("sample.txt",),
    }


def _tool_call_result(
    request_id: str,
    *,
    argument_chars: int,
) -> ModelExecutionResult:
    output = "Tool requested."
    return ModelExecutionResult(
        request_id=request_id,
        provider_id="worker.test",
        endpoint_origin="http://127.0.0.1:18001",
        requested_model="worker-model",
        observed_model="worker-model",
        privacy="local_only",
        content=output,
        finish_reason="tool_calls",
        usage=None,
        started_at_ns=1,
        completed_at_ns=2,
        latency_ms=1,
        time_to_first_token_ms=None,
        stream_event_count=0,
        response_sha256=hashlib.sha256(output.encode()).hexdigest(),
        tool_calls=(
            ModelToolCall(
                "call-boundary",
                "boundary_tool",
                {"blob": "x" * argument_chars},
            ),
        ),
    )


def _completion_payload_bytes(result: ModelExecutionResult) -> int:
    return len(
        json.dumps(
            {"result": result.as_dict()},
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )


def test_model_execution_observer_receives_metrics_without_model_content(
    tmp_path: Path,
):
    worker = FakeExecutor(
        "worker.test", "worker-model", ["private response"], port=18001
    )
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    observations = []
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
        model_observation_sink=observations.append,
    )

    outcome = runtime.chat(
        _session(), request_id="chat-observed", prompt="private prompt"
    )

    assert outcome.status == "completed"
    assert len(observations) == 1
    observation = observations[0]
    assert observation["request_id"] == outcome.request_id
    assert observation["session_id"] == "session-1"
    assert observation["phase"] == "chat"
    assert observation["operation_id"] is None
    assert observation["latency_ms"] == 1.0
    assert "content" not in observation
    assert "messages" not in observation
    assert "private prompt" not in str(observation)
    assert "private response" not in str(observation)


def test_model_observation_failure_never_changes_model_outcome(tmp_path: Path):
    worker = FakeExecutor("worker.test", "worker-model", ["response"], port=18001)
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )

    def fail_observation(_event):
        raise RuntimeError("observation unavailable")

    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
        model_observation_sink=fail_observation,
    )

    assert (
        runtime.chat(
            _session(), request_id="chat-observation-failure", prompt="hello"
        ).status
        == "completed"
    )


def test_chat_worker_and_reviewer_bind_exact_global_resource_leases(tmp_path: Path):
    worker = FakeExecutor(
        "worker.test",
        "worker-model",
        ["chat response", "repository analysis"],
        port=18001,
    )
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    budget = ResourceBudget(
        ResourceVector(100, 1_000, 10, 100, 100, {}),
        ResourceVector(10, 100, 1, 10, 10, {}),
        ResourceVector(10, 100, 1, 10, 10, {}),
    )
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", budget)
    # Admission, provider-activity binding and terminal fencing each read the
    # clock. Keep all three observations inside each 100 ns fixture lease.
    times = iter((100, 110, 120, 200, 210, 220, 300, 310, 320))
    governor = HarnessResourceGovernor(
        broker,
        owner_instance_id="instance-1",
        phase_resources={
            "chat": ResourceVector(5, 50, 1, 1, 1, {}),
            "worker": ResourceVector(30, 200, 1, 5, 5, {}),
            "reviewer": ResourceVector(20, 100, 1, 2, 2, {}),
        },
        lease_duration_ns=100,
        clock_ns=lambda: next(times),
    )
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    runtime = ModelHarnessRuntime(
        store,
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
        resource_governor=governor,
    )
    session = _session()
    assert (
        runtime.chat(session, request_id="chat-1", prompt="hello").result.content
        == "chat response"
    )
    repository = _repository(tmp_path)
    result = runtime.analyze_repository(
        session,
        operation_id="operation-1",
        request_id="request-1",
        objective="Analyze the sample",
        repository_root=repository,
        inspection_paths=("sample.txt",),
        start=True,
    )
    assert result.status == "completed"
    assert broker.snapshot()["active_count"] == 0
    resource_events = broker.events()
    assert [event["event_type"] for event in resource_events] == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    admitted = [
        event["payload"]["receipt"]["request"]
        for event in resource_events
        if event["event_type"] == "admitted"
    ]
    assert [
        (item["workload_kind"], item["admission_class"]["name"]) for item in admitted
    ] == [
        ("chat", "interactive"),
        ("model", "batch"),
        ("review", "batch"),
    ]
    assert admitted[0]["operation_id"] == "session/session-1"
    assert admitted[1]["operation_id"] == "operation-1"
    assert admitted[2]["operation_id"] == "operation-1"

    session_bindings = [
        event.payload
        for event in store.read_stream(session_stream_id(session))
        if event.event_type == "model.execution.resource-admitted"
    ]
    operation_bindings = [
        event.payload
        for event in store.read_stream(operation_stream_id(session, "operation-1"))
        if event.event_type == "model.execution.resource-admitted"
    ]
    assert [item["phase"] for item in session_bindings] == ["chat"]
    assert [item["phase"] for item in operation_bindings] == ["worker", "reviewer"]
    assert all(
        item["resource_lease"]["request_sha256"]
        for item in (*session_bindings, *operation_bindings)
    )
    assert broker.integrity_check()["event_count"] == 12


def _run_in_thread(runtime: ModelHarnessRuntime, arguments: dict):
    result: dict[str, object] = {}

    def target() -> None:
        try:
            result["outcome"] = runtime.analyze_repository(
                _session(), start=True, **arguments
            )
        except BaseException as exc:  # captured for assertions in the parent thread
            result["error"] = exc

    thread = threading.Thread(target=target)
    thread.start()
    return thread, result


def test_chat_streams_and_replays_without_a_second_provider_call(tmp_path: Path):
    runtime, worker, _ = _runtime(tmp_path, ["hello from rocko"])
    worker.reasoning_effort = "high"
    streamed: list[ModelStreamEvent] = []
    replayed_stream: list[ModelStreamEvent] = []

    first = runtime.chat(
        _session(),
        request_id="chat-1",
        prompt="hello",
        on_stream_event=streamed.append,
    )
    replay = runtime.chat(
        _session(), request_id="chat-1", prompt="hello",
        on_stream_event=replayed_stream.append,
    )

    assert first.status == "completed"
    assert first.result.content == "hello from rocko"
    assert [event.delta for event in streamed if event.event_type == "content.delta"] == ["hello from rocko"]
    activity = [event.activity for event in streamed if event.event_type == "activity.progress"]
    assert [item['status'] for item in activity] == ['running', 'completed']
    assert activity[0]['label'] == 'Requesting model'
    assert json.loads(activity[0]['detail']) == {
        'provider_id': worker.route.provider_id, 'requested_model': worker.route.model,
        'model': worker.route.model, 'reasoning_effort': 'high', 'reasoning_source': 'configured',
    }
    assert activity[1]['elapsed_ms'] == first.result.latency_ms
    assert activity[1]['detail'] == activity[0]['detail']
    assert replayed_stream == []
    assert replay.replayed is True
    assert replay.result == first.result
    assert len(worker.requests) == 1

    with pytest.raises(ModelHarnessRuntimeError, match="conflicts"):
        runtime.chat(_session(), request_id="chat-1", prompt="different prompt")


@pytest.mark.parametrize('cancelled', [False, True])
def test_plain_chat_failure_progress_never_claims_model_completion(tmp_path: Path, cancelled: bool):
    failure = ModelExecutionCancelled() if cancelled else ModelHarnessRuntimeError('provider failure')
    runtime, worker, _ = _runtime(tmp_path, [failure])
    events = []
    with pytest.raises(type(failure)):
        runtime.chat(_session(), request_id='failed-progress', prompt='hello', on_stream_event=events.append)
    assert [event.activity['status'] for event in events if event.activity] == ['running']
    assert runtime.route_activity(worker.route)['active_invocation_count'] == 0


def test_plain_chat_activity_callback_failure_releases_route_before_dispatch(tmp_path: Path):
    runtime, worker, _ = _runtime(tmp_path, ['unused'])

    def fail_activity(event):
        assert event.event_type == 'activity.progress'
        raise ModelHarnessRuntimeError('activity consumer failed')

    with pytest.raises(ModelHarnessRuntimeError, match='activity consumer failed'):
        runtime.chat(_session(), request_id='callback-failure', prompt='hello', on_stream_event=fail_activity)
    assert worker.requests == []
    assert runtime.route_activity(worker.route)['active_invocation_count'] == 0


def test_context_capacity_failure_terminalizes_turn_and_allows_next_request(tmp_path: Path):
    from agent_rocko.harness_context import project_harness_context

    runtime, worker, _ = _runtime(tmp_path, ['Recovered reply'])
    runtime.context_projector = lambda events: project_harness_context(events, max_bytes=1024)
    with pytest.raises((ValueError, ModelHarnessRuntimeError), match='pinned context'):
        runtime.chat(_session(), request_id='context-overflow', prompt='x' * 1500)
    assert worker.requests == []
    events = runtime.store.read_correlation(session_stream_id(_session()), 'context-overflow')
    assert any(event.event_type == 'model.execution.failed' for event in events)
    assert any(event.event_type == 'chat.turn.failed' for event in events)
    runtime.context_projector = lambda events: project_harness_context(events)
    outcome = runtime.chat(_session(), request_id='after-context-overflow', prompt='Continue')
    assert outcome.result.content == 'Recovered reply'
    assert len(worker.requests) == 1
    with pytest.raises(ModelHarnessRuntimeError, match='terminal failure'):
        runtime.chat(_session(), request_id='context-overflow', prompt='x' * 1500)


@pytest.mark.parametrize('fail_on', ['running', 'completed'])
def test_activity_sink_error_cannot_leave_an_awaiting_chat_turn(tmp_path: Path, fail_on: str):
    runtime, worker, _ = _runtime(tmp_path, ['First response', 'Next response'])

    def failed_consumer(event):
        if event.activity is not None and event.activity['status'] == fail_on:
            raise RuntimeError('activity sink disconnected')

    with pytest.raises(RuntimeError, match='activity sink disconnected'):
        runtime.chat(_session(), request_id='sink-failed', prompt='Hello', on_stream_event=failed_consumer)
    events = runtime.store.read_correlation(session_stream_id(_session()), 'sink-failed')
    assert any(event.event_type == 'model.execution.failed' for event in events)
    assert any(event.event_type == 'chat.turn.failed' for event in events)
    assert runtime.route_activity(worker.route)['active_invocation_count'] == 0
    outcome = runtime.chat(_session(), request_id='after-sink-failed', prompt='Continue')
    assert outcome.status == 'completed'
    assert len(worker.requests) == (1 if fail_on == 'running' else 2)


def test_completed_replay_does_not_require_a_context_projector(tmp_path: Path):
    runtime, worker, _ = _runtime(tmp_path, ['Completed'])
    first = runtime.chat(_session(), request_id='already-complete', prompt='Hello')

    def failed_projection(events):
        raise ValueError('context unavailable')

    runtime.context_projector = failed_projection
    replay = runtime.chat(_session(), request_id='already-complete', prompt='Hello')
    assert replay.replayed and replay.result == first.result
    assert replay.context.messages == () and replay.context.projected_bytes == 0
    events = runtime.store.read_correlation(session_stream_id(_session()), 'already-complete')
    assert sum(event.event_type == 'model.execution.completed' for event in events) == 1
    assert not any(event.event_type in {'model.execution.failed', 'chat.turn.failed'} for event in events)
    assert len(worker.requests) == 1


@pytest.mark.parametrize('extra_rows', [1, 848])
def test_paused_routing_mismatch_preserves_pause_without_a_failed_receipt(tmp_path: Path, extra_rows):
    from dataclasses import replace
    from agent_rocko.model_harness_runtime import HarnessChatExecutionPaused

    runtime, worker, _ = _runtime(tmp_path, [])

    def pause(request, binding, **kwargs):
        raise HarnessChatExecutionPaused('approval-1', 'Approval pending', {})

    with pytest.raises(HarnessChatExecutionPaused):
        runtime.chat(_session(), request_id='paused-routing', prompt='Hello', model_execution=pause)
    original_projector = runtime.context_projector

    def different_projection(events):
        projection = original_projector(events)
        return replace(projection, messages=projection.messages + (ModelMessage('user', 'New context'),) * extra_rows)

    runtime.context_projector = different_projection
    message = 'paused chat routing' if extra_rows == 1 else 'limit is 847 messages'
    with pytest.raises(IndeterminateModelAttempt, match=message):
        runtime.chat(_session(), request_id='paused-routing', prompt='Hello', model_execution=pause)
    events = runtime.store.read_correlation(session_stream_id(_session()), 'paused-routing')
    assert sum(event.event_type == 'model.execution.paused' for event in events) == 1
    assert not any(event.event_type in {'model.execution.failed', 'chat.turn.failed'} for event in events)
    assert worker.requests == []


def test_paused_chat_after_policy_update_tells_the_person_to_send_again(tmp_path):
    from dataclasses import replace
    from agent_rocko.model_harness_runtime import HarnessChatExecutionPaused, PausedChatPolicyChanged
    runtime, worker, _ = _runtime(tmp_path, [])
    current = runtime.routing_policy
    runtime.routing_policy = replace(current, version="2.160.0")
    def pause(request, binding, **kwargs):
        raise HarnessChatExecutionPaused("card", "Approval pending", {})
    with pytest.raises(HarnessChatExecutionPaused):
        runtime.chat(_session(), request_id="update", prompt="Hello", model_execution=pause)
    runtime.routing_policy = current
    with pytest.raises(PausedChatPolicyChanged, match="Agent Rocko was updated while this message was waiting. Send it again."):
        runtime.chat(_session(), request_id="update", prompt="Hello", model_execution=pause)
    assert not worker.requests


def test_completed_chat_records_one_content_free_production_learning_trajectory(
    tmp_path: Path,
):
    worker = FakeExecutor(
        "worker.test", "worker-model", ["private model result"], port=18001
    )
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    recorder = ProductionLearningTrajectoryRecorder(
        tmp_path / "learning" / "production.sqlite3"
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
        learning_recorder=recorder,
    )

    first = runtime.chat(
        _session(), request_id="learning-chat-1", prompt="private user prompt"
    )
    replay = runtime.chat(
        _session(), request_id="learning-chat-1", prompt="private user prompt"
    )

    assert first.status == "completed"
    assert replay.replayed is True
    trajectory_ids = recorder.store.list_ids(split="production")
    assert len(trajectory_ids) == 1
    assert recorder.store.count(split="production") == 1
    trajectory = recorder.store.load(trajectory_ids[0])
    assert trajectory.outcome == "completed"
    assert trajectory.accepted is False
    assert trajectory.user_acceptance == "not_observed"
    assert trajectory.quality_micros == 0
    assert trajectory.steps[0].action_kind == "model.execute"
    assert trajectory.artifact_sha256 == (first.result.response_sha256,)
    serialized = json.dumps(trajectory.as_dict(), sort_keys=True)
    assert "private user prompt" not in serialized
    assert "private model result" not in serialized
    assert "127.0.0.1" not in serialized


def test_chat_replay_preserves_normalized_provider_tool_calls(tmp_path: Path):
    worker = ToolCallExecutor()
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
    )

    first = runtime.chat(_session(), request_id="chat-tool-replay", prompt="health?")
    replay = runtime.chat(_session(), request_id="chat-tool-replay", prompt="health?")

    assert replay.replayed is True
    assert replay.result == first.result
    assert replay.result.tool_calls[0].name == "application_system_health"
    assert replay.result.tool_calls[0].arguments == {
        "payload_json": '{"action":"health"}'
    }
    assert len(worker.requests) == 1


def test_chat_rejects_mismatched_model_result_request_id_with_durable_failure(
    tmp_path: Path,
):
    worker = ResultFactoryExecutor(
        lambda _request: _tool_call_result("different-request", argument_chars=0)
    )
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
    )

    with pytest.raises(ModelHarnessRuntimeError, match="request_id"):
        runtime.chat(_session(), request_id="chat-identity", prompt="hello")

    correlated = runtime.store.read_correlation(
        session_stream_id(_session()), "chat-identity"
    )
    assert [event.event_type for event in correlated[-2:]] == [
        "model.execution.failed",
        "chat.turn.failed",
    ]
    assert not any(
        event.event_type == "model.execution.completed" for event in correlated
    )
    with pytest.raises(ModelHarnessRuntimeError, match="terminal failure"):
        runtime.chat(_session(), request_id="chat-identity", prompt="hello")
    assert len(worker.requests) == 1


def test_chat_rejects_non_model_result_with_durable_failure(tmp_path: Path):
    worker = ResultFactoryExecutor(lambda _request: {"content": "not canonical"})
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
    )

    with pytest.raises(ModelHarnessRuntimeError, match="ModelExecutionResult"):
        runtime.chat(_session(), request_id="chat-result-type", prompt="hello")

    correlated = runtime.store.read_correlation(
        session_stream_id(_session()), "chat-result-type"
    )
    assert [event.event_type for event in correlated[-2:]] == [
        "model.execution.failed",
        "chat.turn.failed",
    ]
    assert not any(
        event.event_type == "model.execution.completed" for event in correlated
    )


def test_chat_commits_maximal_canonical_tool_call_completion_payload(tmp_path: Path):
    request_id = "chat-tool-maximal"
    empty = _tool_call_result(request_id, argument_chars=0)
    argument_chars = MAX_HARNESS_EVENT_PAYLOAD_BYTES - _completion_payload_bytes(empty)
    maximal = _tool_call_result(request_id, argument_chars=argument_chars)
    assert _completion_payload_bytes(maximal) == MAX_HARNESS_EVENT_PAYLOAD_BYTES

    worker = ResultFactoryExecutor(lambda _request: maximal)
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
    )

    outcome = runtime.chat(_session(), request_id=request_id, prompt="use the tool")
    replay = runtime.chat(_session(), request_id=request_id, prompt="use the tool")

    assert outcome.status == "completed"
    assert replay.replayed is True
    assert replay.result == maximal
    assert len(worker.requests) == 1
    completed = [event.payload for event in runtime.store.read_correlation(session_stream_id(_session()), request_id)
                 if event.event_type == "model.execution.completed"]
    assert len(completed) == 1 and "reasoning" not in completed[0], "A full result leaves the level out, not the reply"


def test_chat_rejects_oversized_tool_call_completion_with_durable_failure(
    tmp_path: Path,
):
    request_id = "chat-tool-oversized"
    empty = _tool_call_result(request_id, argument_chars=0)
    argument_chars = (
        MAX_HARNESS_EVENT_PAYLOAD_BYTES - _completion_payload_bytes(empty) + 1
    )
    oversized = _tool_call_result(request_id, argument_chars=argument_chars)
    assert _completion_payload_bytes(oversized) == (MAX_HARNESS_EVENT_PAYLOAD_BYTES + 1)

    worker = ResultFactoryExecutor(lambda _request: oversized)
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
    )

    with pytest.raises(ModelHarnessRuntimeError, match="completion payload"):
        runtime.chat(_session(), request_id=request_id, prompt="use the tool")

    correlated = runtime.store.read_correlation(
        session_stream_id(_session()), request_id
    )
    assert [event.event_type for event in correlated[-2:]] == [
        "model.execution.failed",
        "chat.turn.failed",
    ]
    failure = correlated[-2]
    assert failure.payload == {
        "error_type": "ModelHarnessRuntimeError",
        "error_code": "runtime_error",
        "cause_type": "ValueError",  # Source344a: the wrapped canonical-bound failure.
    }
    assert not any(
        event.event_type == "model.execution.completed" for event in correlated
    )
    with pytest.raises(ModelHarnessRuntimeError, match="terminal failure"):
        runtime.chat(_session(), request_id=request_id, prompt="use the tool")
    assert len(worker.requests) == 1


def test_chat_binds_system_role_skill_directory_route_and_exact_prompt_receipt(
    tmp_path: Path,
):
    runtime, worker, _ = _runtime(tmp_path, ["hello from rocko"])

    runtime.chat(_session(), request_id="chat-routing-1", prompt="hello")

    events = runtime.store.read_stream(session_stream_id(_session()))
    policy_event = next(
        event for event in events if event.event_type == "routing.policy.bound"
    )
    route_event = next(
        event for event in events if event.event_type == "model.execution.routing-bound"
    )
    receipt = route_event.payload["routing_receipt"]
    assert policy_event.payload["policy_sha256"] == receipt["policy_sha256"]
    assert policy_event.payload["policy"] == runtime.routing_policy.as_dict()
    assert receipt["phase"] == "chat"
    assert receipt["role"]["role_id"] == "orchestrator.primary"
    assert [item["skill_id"] for item in receipt["selected_skills"]] == [
        "application.services",
        "engineering.upstream-bugfix-pr",
        "omni-comfy.observe",
        "publication.execute",
        "repository.tool-inspect",
        "tts.observe",
        "vme-media.observe",
    ]
    assert receipt["route"]["provider_id"] == "worker.test"
    assert receipt["message_count"] == len(worker.requests[0].messages)
    request_text = "\n".join(message.content for message in worker.requests[0].messages)
    assert "Agent Rocko execution role binding" in request_text
    assert "orchestration.delegate" in request_text
    assert runtime.routing_policy.skill_map[
        "orchestration.delegate"
    ].instructions not in (request_text)


def test_new_operation_requires_explicit_start(tmp_path: Path):
    runtime, _, _ = _runtime(tmp_path, ["unused"])
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("evidence", encoding="utf-8")

    with pytest.raises(ExplicitOperationStartRequired):
        runtime.analyze_repository(
            _session(),
            operation_id="operation-1",
            request_id="request-1",
            objective="Analyze the sample",
            repository_root=repository,
            inspection_paths=("sample.txt",),
        )


def test_repository_analysis_completes_only_after_evidence_verification_and_review(
    tmp_path: Path,
):
    runtime, worker, reviewer = _runtime(
        tmp_path,
        ["The sample contains durable evidence."],
    )
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("evidence", encoding="utf-8")
    stream: list[str] = []

    outcome = runtime.analyze_repository(
        _session(),
        operation_id="operation-1",
        request_id="request-1",
        objective="Analyze the sample",
        repository_root=repository,
        inspection_paths=("sample.txt",),
        start=True,
        on_stream_event=lambda event: stream.append(event.delta),
    )

    assert outcome.status == "completed"
    assert outcome.review.verdict == "approved"
    assert runtime.artifacts.read(outcome.artifact).decode() == outcome.result.content
    assert stream == [outcome.result.content]
    assert len(worker.requests) == 1
    assert len(reviewer.requests) == 1
    assert worker.requests[0].messages != reviewer.requests[0].messages
    worker_text = "\n".join(message.content for message in worker.requests[0].messages)
    reviewer_text = "\n".join(
        message.content for message in reviewer.requests[0].messages
    )
    assert "role_id: worker.repository-analysis" in worker_text
    assert "skill_id: repository.inspect" in worker_text
    assert "role_id: reviewer.independent" in reviewer_text
    assert "skill_id: evidence.review" in reviewer_text
    assert "repository.inspect" not in reviewer_text

    events = runtime.store.read_stream(operation_stream_id(_session(), "operation-1"))
    event_types = [event.event_type for event in events]
    assert event_types.index("operation.evidence.recorded") < event_types.index(
        "operation.verification.recorded"
    )
    assert event_types.index("operation.verification.recorded") < event_types.index(
        "operation.review.recorded"
    )
    assert event_types.index("operation.review.recorded") < event_types.index(
        "operation.completed"
    )
    worker_start = next(
        event for event in events if event.event_type == "model.worker.started"
    )
    reviewer_start = next(
        event for event in events if event.event_type == "model.reviewer.started"
    )
    assert worker_start.payload["routing_receipt"]["role"]["role_id"] == (
        "worker.repository-analysis"
    )
    assert reviewer_start.payload["routing_receipt"]["role"]["role_id"] == (
        "reviewer.independent"
    )
    assert runtime.store.verify_stream(operation_stream_id(_session(), "operation-1"))


@pytest.mark.parametrize('contradictory', [False, True])
def test_new_review_cannot_complete_with_legacy_or_contradictory_reply(tmp_path, contradictory):
    output = 'Verified worker output.'
    reply = {'verdict': 'approved', 'summary': 'The callback race remains.'}
    if contradictory:
        reply.update(
            evidence_sha256=[hashlib.sha256(output.encode()).hexdigest()],
            blocking_findings=['Repair the callback race.'],
        )
    runtime, worker, reviewer = _runtime(tmp_path, [output], [json.dumps(reply)])
    with pytest.raises(ValueError):
        runtime.analyze_repository(
            _session(), operation_id='bad-review', request_id='bad-review-request',
            objective='Verify callback behavior', repository_root=_repository(tmp_path),
            inspection_paths=('sample.txt',), start=True,
        )
    events = runtime.store.read_stream(operation_stream_id(_session(), 'bad-review'))
    assert not any(event.event_type == 'operation.completed' for event in events)
    assert any(event.event_type == 'model.reviewer.failed' for event in events)
    assert len(worker.requests) == len(reviewer.requests) == 1
    assert runtime.route_activity(reviewer.route)['active_invocation_count'] == 0


def test_restart_rejects_changed_system_role_or_skill_policy_before_dispatch(
    tmp_path: Path,
):
    runtime, _, _ = _runtime(tmp_path, ["first result"])
    runtime.chat(_session(), request_id="chat-1", prompt="hello")
    policy = default_harness_routing_policy()
    changed = HarnessRoutingPolicy(
        policy.policy_id,
        "1.0.1",
        policy.roles,
        policy.skills,
        policy.phase_routes,
    )
    worker = FakeExecutor("worker.test", "worker-model", ["must not run"], port=18001)
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    restarted = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
        routing_policy=changed,
    )

    with pytest.raises(ModelHarnessRuntimeError, match="routing policy"):
        restarted.chat(_session(), request_id="chat-2", prompt="continue")
    assert worker.requests == []
    assert reviewer.requests == []


def test_current_routing_status_never_scans_operation_blockers(tmp_path, monkeypatch):
    runtime, worker, _ = _runtime(tmp_path, ["first result"])
    session = _session()
    runtime.chat(session, request_id="current-routing", prompt="hello")
    before = runtime.store.read_stream(session_stream_id(session))
    def forbidden(*args):
        raise AssertionError("Current policy status must not scan operation journals")
    monkeypatch.setattr(runtime, "_session_routing_policy_blockers", forbidden)
    status = runtime.session_routing_policy_status(session)
    assert status["status"] == "current" and status["blockers"] == []
    assert status["rebind_required"] is False and status["snapshot_only"] is True
    assert runtime.store.read_stream(session_stream_id(session)) == before
    assert len(worker.requests) == 1


def test_explicit_idle_session_policy_rebind_preserves_history_and_replays(
    tmp_path: Path,
):
    runtime, _, _ = _runtime(tmp_path, ["first result"])
    session = _session()
    runtime.chat(session, request_id="chat-before-rebind", prompt="hello")
    previous_policy_sha256 = runtime.routing_policy.policy_sha256
    events_before = runtime.store.read_stream(session_stream_id(session))

    policy = default_harness_routing_policy()
    changed = HarnessRoutingPolicy(
        policy.policy_id,
        "99.0.0",
        policy.roles,
        policy.skills,
        policy.phase_routes,
    )
    worker = FakeExecutor(
        "worker.test", "worker-model", ["second result"], port=18001
    )
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    restarted = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
        routing_policy=changed,
    )

    status_before = restarted.session_routing_policy_status(session)
    assert status_before["status"] == "rebind_ready"
    assert status_before["persisted_policy_sha256"] == previous_policy_sha256
    assert status_before["current_policy_sha256"] == changed.policy_sha256
    assert status_before["rebind_required"] is True
    assert status_before["rebind_allowed"] is True

    with pytest.raises(ModelHarnessRuntimeError, match="routing policy"):
        restarted.chat(session, request_id="chat-blocked", prompt="continue")
    assert worker.requests == []

    with pytest.raises(RoutingPolicyRebindConflict, match="predates"):
        restarted.rebind_session_routing_policy(
            session,
            expected_previous_policy_sha256=previous_policy_sha256,
            command_id="routing-rebind-session-1-stale-observation",
            observed_at_ns=events_before[-1].occurred_at_ns - 1,
        )

    arguments = {
        "expected_previous_policy_sha256": previous_policy_sha256,
        "command_id": "routing-rebind-session-1-v99",
        "observed_at_ns": events_before[-1].occurred_at_ns + 1,
    }
    first = restarted.rebind_session_routing_policy(session, **arguments)
    replay = restarted.rebind_session_routing_policy(session, **arguments)

    assert first == {**replay, "replayed": False}
    assert replay["replayed"] is True
    assert first["changed"] is True
    assert first["previous_policy_sha256"] == previous_policy_sha256
    assert first["policy_sha256"] == changed.policy_sha256
    events_after = restarted.store.read_stream(session_stream_id(session))
    assert events_after[: len(events_before)] == events_before
    assert [event.event_type for event in events_after[-2:]] == [
        "routing.policy.rebound",
        "routing.policy.bound",
    ]
    assert events_after[-1].payload["previous_policy_sha256"] == (
        previous_policy_sha256
    )
    status_after = restarted.session_routing_policy_status(session)
    assert status_after["status"] == "current"
    assert status_after["rebind_required"] is False
    assert status_after["rebind_allowed"] is False

    completed = restarted.chat(
        session, request_id="chat-after-rebind", prompt="continue"
    )
    assert completed.result.content == "second result"

    with pytest.raises(RoutingPolicyRebindConflict, match="different input"):
        restarted.rebind_session_routing_policy(
            session,
            **{
                **arguments,
                "expected_previous_policy_sha256": "0" * 64,
            },
        )
    with pytest.raises(RoutingPolicyRebindConflict, match="already current"):
        restarted.rebind_session_routing_policy(
            session,
            expected_previous_policy_sha256=previous_policy_sha256,
            command_id="routing-rebind-session-1-stale",
            observed_at_ns=1_001,
        )


def test_system_mismatch_is_blocked_even_when_routing_policy_matches(tmp_path: Path):
    runtime, worker, _ = _runtime(tmp_path, ["first result"])
    session = _session()
    runtime.chat(session, request_id="system-before-change", prompt="hello")
    runtime.system_prompt = runtime.system_prompt + " Changed system instructions."
    status = runtime.session_routing_policy_status(session)
    assert status['exact_policy_match'] is True
    assert status['system_policy_match'] is False
    assert status['status'] == 'blocked'
    assert status['rebind_required'] is False
    assert status['rebind_allowed'] is False
    with pytest.raises(RoutingPolicyRebindConflict, match='system policy'):
        runtime.rebind_session_routing_policy(session,
            expected_previous_policy_sha256=runtime.routing_policy.policy_sha256,
            command_id='cannot-rebind-system-change', observed_at_ns=int(status['observed_at_ns']))
    with pytest.raises(ModelHarnessRuntimeError, match='system policy'):
        runtime.chat(session, request_id='system-after-change', prompt='continue')
    assert len(worker.requests) == 1


def test_policy_rebind_refuses_paused_or_indeterminate_model_attempts(
    tmp_path: Path,
):
    runtime, _, _ = _runtime(tmp_path, ["first result"])
    session = _session()
    runtime.chat(session, request_id="chat-complete", prompt="hello")
    previous_policy_sha256 = runtime.routing_policy.policy_sha256
    runtime.store.append_command(
        command_id="seed-paused-chat",
        command={"command_name": "test.seed-paused-chat"},
        stream_id=session_stream_id(session),
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="chat-paused",
        events=(
            {
                "event_type": "model.execution.started",
                "payload": {"test_fixture": True},
            },
            {
                "event_type": "model.execution.paused",
                "payload": {"test_fixture": True},
            },
        ),
    )
    policy = default_harness_routing_policy()
    runtime.routing_policy = HarnessRoutingPolicy(
        policy.policy_id,
        "99.0.0",
        policy.roles,
        policy.skills,
        policy.phase_routes,
    )

    with pytest.raises(RoutingPolicyRebindBlocked, match="chat/chat-paused=paused"):
        runtime.rebind_session_routing_policy(
            session,
            expected_previous_policy_sha256=previous_policy_sha256,
            command_id="blocked-routing-rebind",
            observed_at_ns=max(
                event.occurred_at_ns
                for event in runtime.store.read_stream(session_stream_id(session))
            )
            + 1,
        )
    status = runtime.session_routing_policy_status(session)
    assert status["status"] == "blocked"
    assert status["rebind_allowed"] is False
    assert status["blockers"] == [
        {
            "stream_id": session_stream_id(session),
            "stream_kind": "session",
            "operation_id": None,
            "attempt_kind": "chat",
            "correlation_id": "chat-paused",
            "state": "paused",
        }
    ]
    assert not any(
        event.event_type == "routing.policy.rebound"
        for event in runtime.store.read_stream(session_stream_id(session))
    )


def test_policy_rebind_fences_exact_session_operation_stream_attempts(
    tmp_path: Path,
):
    runtime, _, _ = _runtime(tmp_path, ["first result"])
    session = _session()
    runtime.chat(session, request_id="chat-complete", prompt="hello")
    previous_policy_sha256 = runtime.routing_policy.policy_sha256
    operation_id = "recursive-operation"
    operation_stream = operation_stream_id(session, operation_id)
    correlation_id = "recursive-model/workload-1/1"
    runtime.store.append_command(
        command_id="seed-recursive-attempt",
        command={"command_name": "test.seed-recursive-attempt"},
        stream_id=operation_stream,
        stream_kind="operation",
        session=session,
        operation_id=operation_id,
        correlation_id=correlation_id,
        events=(
            {
                "event_type": "recursive.model.started",
                "payload": {"workload_id": "workload-1", "attempt": 1},
            },
        ),
    )
    policy = default_harness_routing_policy()
    runtime.routing_policy = HarnessRoutingPolicy(
        policy.policy_id,
        "99.0.0",
        policy.roles,
        policy.skills,
        policy.phase_routes,
    )

    status = runtime.session_routing_policy_status(session)
    assert status["status"] == "blocked"
    assert status["blockers"] == [
        {
            "stream_id": operation_stream,
            "stream_kind": "operation",
            "operation_id": operation_id,
            "attempt_kind": "recursive",
            "correlation_id": correlation_id,
            "state": "indeterminate",
        }
    ]
    observed_at_ns = max(
        event.occurred_at_ns
        for stream in (session_stream_id(session), operation_stream)
        for event in runtime.store.read_stream(stream)
    ) + 1
    with pytest.raises(
        RoutingPolicyRebindBlocked,
        match=(
            "operation:.*recursive/recursive-model/workload-1/1=indeterminate"
        ),
    ):
        runtime.rebind_session_routing_policy(
            session,
            expected_previous_policy_sha256=previous_policy_sha256,
            command_id="blocked-operation-routing-rebind",
            observed_at_ns=observed_at_ns,
        )

    runtime.store.append_command(
        command_id="finish-recursive-attempt",
        command={"command_name": "test.finish-recursive-attempt"},
        stream_id=operation_stream,
        stream_kind="operation",
        session=session,
        operation_id=operation_id,
        correlation_id=correlation_id,
        events=(
            {
                "event_type": "recursive.model.failed",
                "payload": {"workload_id": "workload-1", "attempt": 1},
            },
        ),
    )
    observed_at_ns = max(
        event.occurred_at_ns
        for stream in (session_stream_id(session), operation_stream)
        for event in runtime.store.read_stream(stream)
    ) + 1
    rebound = runtime.rebind_session_routing_policy(
        session,
        expected_previous_policy_sha256=previous_policy_sha256,
        command_id="completed-operation-routing-rebind",
        observed_at_ns=observed_at_ns,
    )
    assert rebound["status"] == "rebound"


@pytest.mark.parametrize("last_state", ["terminal", "indeterminate", "stale"])
def test_policy_rebind_verifies_each_stream_without_retaining_all_history(tmp_path, monkeypatch, last_state):
    import weakref
    runtime, _, _ = _runtime(tmp_path,["first result"])
    session = _session()
    runtime.chat(session,request_id="before-streamed-rebind",prompt="hello")
    previous = runtime.routing_policy.policy_sha256
    specs=sorted((operation_stream_id(session,f"streamed-history-{index}"),f"streamed-history-{index}")
                 for index in range(3))
    operation_streams=[stream for stream,_ in specs]
    for index,(stream,operation_id) in enumerate(specs):
        runtime.store.append_command(command_id=f"seed-streamed-{index}",command={"index":index},
            stream_id=stream,stream_kind="operation",session=session,operation_id=operation_id,
            correlation_id=f"attempt-{index}",events=({"event_type":
                "recursive.model.started" if index==2 and last_state in {"indeterminate","stale"}
                else "operation.cancelled", "payload":{"test_fixture":True}},))
    original=runtime.store.read_stream
    heads=[original(stream)[-1].occurred_at_ns for stream in operation_streams]
    observed=max(heads)+1
    if last_state=="stale":observed=heads[-1]-1
    policy=runtime.routing_policy
    runtime.routing_policy=HarnessRoutingPolicy(policy.policy_id,"99.0.0",policy.roles,policy.skills,policy.phase_routes)
    class ObservedEvents(list):
        pass
    prior=[]
    verified=[]
    def read(stream):
        values=original(stream)  # Preserve actual H1 integrity verification.
        if stream not in operation_streams:return values
        assert all(ref() is None for ref in prior), "a previous operation's events remain retained"
        values=ObservedEvents(values)
        prior.append(weakref.ref(values))
        verified.append(stream)
        return values
    monkeypatch.setattr(runtime.store,"read_stream",read)
    args=dict(expected_previous_policy_sha256=previous,command_id="streamed-routing-rebind",observed_at_ns=observed)
    if last_state=="terminal":
        assert runtime.rebind_session_routing_policy(session,**args)["status"]=="rebound"
    elif last_state=="indeterminate":
        with pytest.raises(RoutingPolicyRebindBlocked,match="indeterminate"):
            runtime.rebind_session_routing_policy(session,**args)
    else:
        # A later operation head still wins over a blocker, as before.
        with pytest.raises(RoutingPolicyRebindConflict,match="operation stream head"):
            runtime.rebind_session_routing_policy(session,**args)
    assert verified==operation_streams
    assert all(ref() is None for ref in prior)


def test_policy_rebind_releases_sorted_operation_leases_after_contention(
    tmp_path: Path,
):
    runtime, _, _ = _runtime(tmp_path, ["first result"])
    session = _session()
    runtime.chat(session, request_id="chat-complete", prompt="hello")
    previous_policy_sha256 = runtime.routing_policy.policy_sha256
    for index in (1, 2):
        operation_id = f"terminal-operation-{index}"
        runtime.store.append_command(
            command_id=f"seed-terminal-operation-{index}",
            command={"command_name": "test.seed-terminal-operation"},
            stream_id=operation_stream_id(session, operation_id),
            stream_kind="operation",
            session=session,
            operation_id=operation_id,
            correlation_id=f"terminal-operation-{index}",
            events=(
                {
                    "event_type": "operation.cancelled",
                    "payload": {"operation_id": operation_id},
                },
            ),
        )
    streams = runtime.store.enumerate_streams(
        stream_kind="operation", session=session
    )
    assert len(streams) == 2
    held = runtime.store.acquire_execution_lease(streams[1].stream_id)
    policy = default_harness_routing_policy()
    runtime.routing_policy = HarnessRoutingPolicy(
        policy.policy_id,
        "99.0.0",
        policy.roles,
        policy.skills,
        policy.phase_routes,
    )
    observed_at_ns = max(
        event.occurred_at_ns
        for stream_id in (
            session_stream_id(session),
            *(descriptor.stream_id for descriptor in streams),
        )
        for event in runtime.store.read_stream(stream_id)
    ) + 1
    try:
        with pytest.raises(RoutingPolicyRebindBlocked, match=streams[1].stream_id):
            runtime.rebind_session_routing_policy(
                session,
                expected_previous_policy_sha256=previous_policy_sha256,
                command_id="contended-routing-rebind",
                observed_at_ns=observed_at_ns,
            )
        released_first = runtime.store.acquire_execution_lease(streams[0].stream_id)
        released_first.close()
    finally:
        held.close()

    rebound = runtime.rebind_session_routing_policy(
        session,
        expected_previous_policy_sha256=previous_policy_sha256,
        command_id="uncontended-routing-rebind",
        observed_at_ns=observed_at_ns,
    )
    assert rebound["status"] == "rebound"
    held_after_rebind = runtime.store.acquire_execution_lease(streams[0].stream_id)
    try:
        replay = runtime.rebind_session_routing_policy(
            session,
            expected_previous_policy_sha256=previous_policy_sha256,
            command_id="uncontended-routing-rebind",
            observed_at_ns=observed_at_ns,
        )
    finally:
        held_after_rebind.close()
    assert replay["replayed"] is True


@pytest.mark.parametrize("action", ["pause", "steer", "cancel"])
def test_policy_rebind_fences_inactive_control_after_operation_probe(tmp_path: Path, monkeypatch, action):
    runtime, worker, reviewer = _runtime(tmp_path, [])
    session = _session()
    runtime._ensure_session(session)
    operation_id = "inactive-operation"
    operation = runtime._operation_identity(session, operation_id)
    # Exact restart window: durable running operation, no executor/model start.
    runtime._initialize_operation(session, operation, request_id="before-dispatch",
        objective="Inspect", inspection_paths=("src",), repository_root=tmp_path, start=True)
    stream = operation_stream_id(session, operation_id)
    original_events = runtime.store.read_stream(stream)
    previous = runtime.routing_policy.policy_sha256
    policy = runtime.routing_policy
    runtime.routing_policy = HarnessRoutingPolicy(policy.policy_id, "99.0.0", policy.roles, policy.skills, policy.phase_routes)
    observed_at_ns = max(event.occurred_at_ns for stream_id in (session_stream_id(session), stream)
                         for event in runtime.store.read_stream(stream_id)) + 1
    def control():
        if action == "pause":
            return runtime.pause_operation(session, operation_id=operation_id, pause_id="control-pause")
        if action == "steer":
            return runtime.steer_operation(session, operation_id=operation_id, steer_id="control-steer", instruction="Inspect carefully")
        return runtime.cancel_operation(session, operation_id=operation_id, cancellation_id="control-cancel")
    append = runtime.store.append_command
    intercepted = []
    def interleaved_append(**kwargs):
        if kwargs["command"].get("command_name") == "session.routing-policy.rebind":
            # Rebind has released its operation probe and read all blockers.
            # Attempt the formerly-racing control immediately before policy commit.
            intercepted.append(True)
            with pytest.raises(ModelHarnessRuntimeError, match="session routing policy"):
                control()
            assert runtime.store.read_stream(stream) == original_events
        return append(**kwargs)
    monkeypatch.setattr(runtime.store, "append_command", interleaved_append)
    rebound = runtime.rebind_session_routing_policy(session,
        expected_previous_policy_sha256=previous, command_id="fenced-rebind", observed_at_ns=observed_at_ns)
    assert rebound["status"] == "rebound" and intercepted == [True]
    assert runtime.store.read_stream(stream) == original_events
    result = control()  # Both leases were released; explicit retry can now commit.
    assert result["status"] == {"pause": "paused", "steer": "accepted", "cancel": "cancelled"}[action]
    assert worker.requests == [] and reviewer.requests == []


def test_policy_rebind_probes_operation_streams_without_holding_every_lease(
    tmp_path: Path,
):
    runtime, _, _ = _runtime(tmp_path, ["first result"])
    session = _session()
    runtime.chat(session, request_id="chat-complete", prompt="hello")
    previous_policy_sha256 = runtime.routing_policy.policy_sha256
    for index in range(8):
        operation_id = f"historical-operation-{index}"
        runtime.store.append_command(
            command_id=f"seed-historical-operation-{index}",
            command={"command_name": "test.seed-historical-operation"},
            stream_id=operation_stream_id(session, operation_id),
            stream_kind="operation",
            session=session,
            operation_id=operation_id,
            correlation_id=f"historical-operation-{index}",
            events=(
                {
                    "event_type": "operation.cancelled",
                    "payload": {"operation_id": operation_id},
                },
            ),
        )
    policy = default_harness_routing_policy()
    runtime.routing_policy = HarnessRoutingPolicy(
        policy.policy_id,
        "99.0.0",
        policy.roles,
        policy.skills,
        policy.phase_routes,
    )
    open_leases: list[object] = []
    original = runtime.store.acquire_execution_lease

    def tracking_acquire(stream_id: str):
        lease = original(stream_id)
        open_leases.append(lease)
        close = lease.close

        def tracked_close() -> None:
            if lease in open_leases:
                open_leases.remove(lease)
            close()

        lease.close = tracked_close
        assert len(open_leases) <= 2
        return lease

    runtime.store.acquire_execution_lease = tracking_acquire
    streams = runtime.store.enumerate_streams(stream_kind="operation", session=session)
    observed_at_ns = max(
        event.occurred_at_ns
        for stream_id in (
            session_stream_id(session),
            *(descriptor.stream_id for descriptor in streams),
        )
        for event in runtime.store.read_stream(stream_id)
    ) + 1
    rebound = runtime.rebind_session_routing_policy(
        session,
        expected_previous_policy_sha256=previous_policy_sha256,
        command_id="bounded-operation-lease-rebind",
        observed_at_ns=observed_at_ns,
    )
    assert rebound["status"] == "rebound"
    assert open_leases == []
    for descriptor in streams:
        held = original(descriptor.stream_id)
        held.close()


def test_concurrent_chat_and_operation_keep_distinct_role_and_skill_bindings(
    tmp_path: Path,
):
    worker = ConcurrentRoleExecutor()
    reviewer = FakeExecutor(
        "reviewer.test",
        "reviewer-model",
        [_review_output('verified', 'approved')],
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
    )
    repository = _repository(tmp_path)
    outcomes: dict[str, object] = {}

    def chat_target() -> None:
        try:
            outcomes["chat"] = runtime.chat(
                _session("concurrent-chat"),
                request_id="concurrent-chat-request",
                prompt="hello concurrently",
            )
        except BaseException as exc:
            outcomes["chat_error"] = exc

    def operation_target() -> None:
        try:
            outcomes["operation"] = runtime.analyze_repository(
                _session("concurrent-operation"),
                operation_id="concurrent-operation",
                request_id="concurrent-operation-request",
                objective="Analyze concurrently",
                repository_root=repository,
                inspection_paths=("sample.txt",),
                start=True,
            )
        except BaseException as exc:
            outcomes["operation_error"] = exc

    chat_thread = threading.Thread(target=chat_target)
    operation_thread = threading.Thread(target=operation_target)
    chat_thread.start()
    operation_thread.start()
    chat_thread.join(10)
    operation_thread.join(10)

    assert not chat_thread.is_alive()
    assert not operation_thread.is_alive()
    assert "chat_error" not in outcomes
    assert "operation_error" not in outcomes
    assert len(worker.requests) == 2
    request_texts = [
        "\n".join(message.content for message in request.messages)
        for request in worker.requests
    ]
    assert any("role_id: orchestrator.primary" in text for text in request_texts)
    assert any(
        "role_id: worker.repository-analysis" in text
        and "skill_id: repository.inspect" in text
        for text in request_texts
    )
    orchestrator_text = next(
        text for text in request_texts if "role_id: orchestrator.primary" in text
    )
    assert "skill_id: repository.inspect" not in orchestrator_text


def test_rejected_review_blocks_operation_completion(tmp_path: Path):
    runtime, _, _ = _runtime(
        tmp_path,
        ["Unconvincing analysis"],
        [_review_output('insufficient evidence', 'rejected')],
    )
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("evidence", encoding="utf-8")

    outcome = runtime.analyze_repository(
        _session(),
        operation_id="operation-1",
        request_id="request-1",
        objective="Analyze the sample",
        repository_root=repository,
        inspection_paths=("sample.txt",),
        start=True,
    )

    assert outcome.status == "review_required"
    events = runtime.store.read_stream(operation_stream_id(_session(), "operation-1"))
    assert not any(event.event_type == "operation.completed" for event in events)


def test_restart_replays_a_completed_operation_without_model_execution(tmp_path: Path):
    runtime, _, _ = _runtime(tmp_path, ["Complete analysis"])
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("evidence", encoding="utf-8")
    first = runtime.analyze_repository(
        _session(),
        operation_id="operation-1",
        request_id="request-1",
        objective="Analyze the sample",
        repository_root=repository,
        inspection_paths=("sample.txt",),
        start=True,
    )
    restarted, worker, reviewer = _runtime(tmp_path, [])

    replay = restarted.analyze_repository(
        _session(),
        operation_id="operation-1",
        request_id="request-1",
        objective="Analyze the sample",
        repository_root=repository,
        inspection_paths=("sample.txt",),
    )

    assert first.status == replay.status == "completed"
    assert replay.replayed is True
    assert replay.artifact == first.artifact
    assert worker.requests == []
    assert reviewer.requests == []

    with pytest.raises(ModelHarnessRuntimeError, match="repository scope"):
        restarted.analyze_repository(
            _session(),
            operation_id="operation-1",
            request_id="different-request",
            objective="Analyze the sample",
            repository_root=repository,
            inspection_paths=("sample.txt",),
        )


def test_restart_refuses_to_replay_indeterminate_worker_attempt(tmp_path: Path):
    runtime, _, _ = _runtime(tmp_path, [RuntimeError("simulated process death")])
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("evidence", encoding="utf-8")
    arguments = {
        "operation_id": "operation-1",
        "request_id": "request-1",
        "objective": "Analyze the sample",
        "repository_root": repository,
        "inspection_paths": ("sample.txt",),
    }

    with pytest.raises(RuntimeError, match="process death"):
        runtime.analyze_repository(_session(), start=True, **arguments)

    restarted, worker, _ = _runtime(tmp_path, [])
    with pytest.raises(IndeterminateModelAttempt, match="worker"):
        restarted.analyze_repository(_session(), **arguments)
    assert worker.requests == []


def test_restart_refuses_to_replay_indeterminate_reviewer_attempt(tmp_path: Path):
    runtime, _, _ = _runtime(
        tmp_path,
        ["Complete analysis"],
        [RuntimeError("simulated reviewer death")],
    )
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("evidence", encoding="utf-8")
    arguments = {
        "operation_id": "operation-1",
        "request_id": "request-1",
        "objective": "Analyze the sample",
        "repository_root": repository,
        "inspection_paths": ("sample.txt",),
    }

    with pytest.raises(RuntimeError, match="reviewer death"):
        runtime.analyze_repository(_session(), start=True, **arguments)

    restarted, worker, reviewer = _runtime(tmp_path, [])
    with pytest.raises(IndeterminateModelAttempt, match="reviewer"):
        restarted.analyze_repository(_session(), **arguments)
    assert worker.requests == []
    assert reviewer.requests == []


def test_chat_failure_log_error_cannot_block_a_terminal_receipt(tmp_path, monkeypatch):
    runtime, worker, _ = _runtime(tmp_path, [OSError('original provider failure'), 'recovered'])

    def failed_log(**arguments):
        raise OSError('diagnostic storage unavailable')

    monkeypatch.setattr(runtime.debug_log, 'exception', failed_log)
    with pytest.raises(OSError, match='original provider failure'):
        runtime.chat(_session(), request_id='failed-log', prompt='hello')
    events = runtime.store.read_correlation(session_stream_id(_session()), 'failed-log')
    assert any(e.event_type == 'model.execution.failed' and
               e.payload['error_type'] == 'OSError' for e in events)
    assert any(e.event_type == 'chat.turn.failed' for e in events)
    assert runtime.chat(_session(), request_id='after-failed-log', prompt='hello').status == 'completed'
    assert len(worker.requests) == 2


def test_chat_failure_log_survives_a_failed_terminal_commit(tmp_path, monkeypatch):
    import sqlite3

    runtime, worker, _ = _runtime(tmp_path, ['recovered'])
    projector = runtime.context_projector
    append = runtime.store.append_command

    def failed_projection(events):
        raise OSError('original context read failed')

    def failed_terminal_commit(**arguments):
        if arguments['command']['command_name'] == 'chat.fail':
            raise sqlite3.OperationalError('database is locked')
        return append(**arguments)

    monkeypatch.setattr(runtime, 'context_projector', failed_projection)
    monkeypatch.setattr(runtime.store, 'append_command', failed_terminal_commit)
    with pytest.raises(sqlite3.OperationalError, match='database is locked'):
        runtime.chat(_session(), request_id='failed-commit', prompt='hello')
    records = runtime.debug_log.tail(event_type='harness.chat.model.failed',
                                     correlation={'request_id': 'failed-commit'})
    assert len(records) == 1
    assert records[0]['details']['exception']['type'] == 'OSError'
    assert records[0]['details']['exception']['message'] == 'original context read failed'
    assert worker.requests == []
    assert not any(event.event_type == 'model.execution.failed' for event in
                   runtime.store.read_correlation(session_stream_id(_session()), 'failed-commit'))
    with pytest.raises(IndeterminateModelAttempt):
        runtime.chat(_session(), request_id='failed-commit', prompt='hello')
    monkeypatch.setattr(runtime.store, 'append_command', append)
    monkeypatch.setattr(runtime, 'context_projector', projector)
    assert runtime.cancel_chat_turn(_session(), request_id='failed-commit')['status'] == 'cancelled'
    assert runtime.chat(_session(), request_id='new-request', prompt='hello').status == 'completed'
    assert len(worker.requests) == 1


def test_debug_log_has_correlated_start_and_completion_without_secrets(tmp_path: Path):
    runtime, _, _ = _runtime(tmp_path, ["hello"])
    runtime.chat(_session(), request_id="chat-1", prompt="hello")

    records = [
        json.loads(line)
        for path in (tmp_path / "logs").glob("*.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    chat_records = [
        record
        for record in records
        if record["event_type"].startswith("harness.chat.model.")
    ]
    assert [record["outcome"] for record in chat_records] == ["started", "succeeded"]
    assert all(
        record["correlation"]["request_id"] == "chat-1" for record in chat_records
    )
    assert "api_key" not in json.dumps(records).lower()


def test_pause_interrupts_provider_and_resume_continues_with_a_new_attempt(
    tmp_path: Path,
):
    runtime, worker, _ = _controlled_runtime(tmp_path)
    arguments = _operation_arguments(_repository(tmp_path))
    thread, result = _run_in_thread(runtime, arguments)
    assert worker.started.wait(5)

    response = runtime.pause_operation(
        _session(), operation_id="operation-1", pause_id="pause-1"
    )
    thread.join(5)

    assert response == {"status": "pause_requested", "active": True}
    assert isinstance(result.get("error"), HarnessOperationPaused)
    resumed = runtime.analyze_repository(_session(), **arguments)
    assert resumed.status == "completed"
    assert len(worker.requests) == 2


def test_cancel_interrupts_provider_and_rejects_late_or_resumed_work(tmp_path: Path):
    runtime, worker, _ = _controlled_runtime(tmp_path)
    arguments = _operation_arguments(_repository(tmp_path))
    thread, result = _run_in_thread(runtime, arguments)
    assert worker.started.wait(5)

    # Active cancellation must bypass the session fence even while another
    # session user owns it; the executor already retains its operation lease.
    with runtime.store.acquire_execution_lease(session_stream_id(_session())):
        response = runtime.cancel_operation(
            _session(), operation_id="operation-1", cancellation_id="cancel-1"
        )
    thread.join(5)

    assert response == {"status": "cancel_requested", "active": True}
    assert isinstance(result.get("error"), HarnessOperationCancelled)
    with pytest.raises(HarnessOperationCancelled, match="durably cancelled"):
        runtime.analyze_repository(_session(), **arguments)
    assert len(worker.requests) == 1


def test_steer_interrupts_and_reprojects_context_before_completion(tmp_path: Path):
    runtime, worker, _ = _controlled_runtime(tmp_path, "Steered analysis")
    arguments = _operation_arguments(_repository(tmp_path))
    thread, result = _run_in_thread(runtime, arguments)
    assert worker.started.wait(5)

    response = runtime.steer_operation(
        _session(),
        operation_id="operation-1",
        steer_id="steer-1",
        instruction="Focus on the evidence file.",
    )
    thread.join(5)

    assert response == {
        "status": "accepted",
        "steer_id": "steer-1",
        "interrupted_active_model": True,
    }
    assert "error" not in result
    assert result["outcome"].status == "completed"
    assert len(worker.requests) == 2
    projected = [message.content for message in worker.requests[1].messages]
    assert any("Focus on the evidence file." in message for message in projected)


def test_pause_during_independent_review_is_durable_and_resumable(tmp_path: Path):
    worker = FakeExecutor(
        "worker.test", "worker-model", ["Complete analysis"], port=18001
    )
    reviewer = InterruptOnceExecutor(
        _review_output('verified after resume', 'approved'),
        provider_id="reviewer.test",
        model="reviewer-model",
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
    )
    arguments = _operation_arguments(_repository(tmp_path))
    thread, result = _run_in_thread(runtime, arguments)
    assert reviewer.started.wait(5)

    response = runtime.pause_operation(
        _session(), operation_id="operation-1", pause_id="pause-review-1"
    )
    thread.join(5)

    assert response == {"status": "pause_requested", "active": True}
    assert isinstance(result.get("error"), HarnessOperationPaused)
    resumed = runtime.analyze_repository(_session(), **arguments)
    assert resumed.status == "completed"
    assert len(worker.requests) == 1
    assert len(reviewer.requests) == 2


def test_runtime_shutdown_cancels_all_active_work_and_rejects_new_calls(tmp_path: Path):
    runtime, worker, _ = _controlled_runtime(tmp_path)
    arguments = _operation_arguments(_repository(tmp_path))
    thread, result = _run_in_thread(runtime, arguments)
    assert worker.started.wait(5)

    assert runtime.stop_active() == 1
    thread.join(5)

    assert isinstance(result.get("error"), HarnessOperationCancelled)
    with pytest.raises(ModelHarnessUnavailable, match="shutting down"):
        runtime.chat(_session("new-session"), request_id="chat-new", prompt="hello")


def test_a_chat_send_waits_briefly_for_its_session_and_a_long_holder_is_named(tmp_path, monkeypatch):
    import threading
    import time
    from agent_rocko import model_harness_runtime as runtime_module
    from agent_rocko.harness_event_store import session_stream_id
    runtime, worker, _ = _runtime(tmp_path, ["hello back"])
    stream = session_stream_id(_session())
    held = runtime.store.acquire_execution_lease(stream)
    threading.Timer(0.5, held.close).start()
    started = time.monotonic()
    runtime.chat(_session(), request_id="chat-wait", prompt="hello")
    assert 0.4 <= time.monotonic() - started < 10 and len(worker.requests) == 1
    monkeypatch.setattr(runtime_module, "CHAT_LEASE_WAIT_SECONDS", 0.3)
    with runtime.store.acquire_execution_lease(stream):
        with pytest.raises(ModelHarnessRuntimeError, match=r"active model executor \(held by pid \d+, thread \w"):
            runtime.chat(_session(), request_id="chat-refused", prompt="hello again")
    assert len(worker.requests) == 1


def test_cross_runtime_execution_lease_prevents_duplicate_provider_dispatch(
    tmp_path: Path,
):
    first, worker, _ = _controlled_runtime(tmp_path)
    arguments = _operation_arguments(_repository(tmp_path))
    thread, result = _run_in_thread(first, arguments)
    assert worker.started.wait(5)
    second, second_worker, _ = _runtime(tmp_path, ["must not execute"])

    with pytest.raises(ModelHarnessRuntimeError, match="active model executor"):
        second.analyze_repository(_session(), start=True, **arguments)
    assert second_worker.requests == []

    first.cancel_operation(
        _session(), operation_id="operation-1", cancellation_id="cancel-lease-test"
    )
    thread.join(5)
    assert isinstance(result.get("error"), HarnessOperationCancelled)


def test_rejected_review_can_be_steered_and_reexecuted_from_durable_state(
    tmp_path: Path,
):
    runtime, worker, reviewer = _runtime(
        tmp_path,
        ["Weak analysis", "Improved evidence-bound analysis"],
        [
            _review_output('needs evidence', 'rejected'),
            _review_output('now verified', 'approved'),
        ],
    )
    arguments = _operation_arguments(_repository(tmp_path))
    first = runtime.analyze_repository(_session(), start=True, **arguments)
    assert first.status == "review_required"

    steering = runtime.steer_operation(
        _session(),
        operation_id="operation-1",
        steer_id="steer-after-review",
        instruction="Address the review and bind the conclusion to the evidence.",
    )
    completed = runtime.analyze_repository(_session(), **arguments)

    assert steering["interrupted_active_model"] is False
    assert completed.status == "completed"
    assert completed.result.content == "Improved evidence-bound analysis"
    assert len(worker.requests) == 2
    assert len(reviewer.requests) == 2


def test_every_context_refusal_has_a_named_reason():
    from pathlib import Path
    import re
    from agent_rocko import mediated_model_tools, model_harness_runtime
    source = Path(mediated_model_tools.__file__).read_text(encoding="utf-8")
    table = Path(model_harness_runtime.__file__).read_text(encoding="utf-8")
    messages = re.findall(r"""ModelProviderError\(\s*["']context_budget_exhausted["'],\s*["']([^"']+)["']""", source)
    assert messages
    assert [message for message in messages if f'"{message}"' not in table] == []


class _SecretCause(Exception):
    """A cause whose words hold a path and a secret-looking text the row must never carry."""


@pytest.mark.parametrize("cause", ["kept", "withheld", "check_fails"])
def test_a_wrapped_failure_names_its_cause_type_on_the_failed_row_and_never_its_text(tmp_path, monkeypatch, cause):
    """Source344a: a provider stand-in raises a real exception inside a mediated chat turn; the fabric's wrapper
    (orchestrator_fabric.py, "mediated chat model/tool execution failed") wraps it, and model.execution.failed says
    the wrapped class name: whole when it passes the safe-name rule, withheld (named) when it does not. If the check
    itself fails, the row and the failure are written exactly as before. Never the exception's text."""
    from agent_rocko import model_harness_runtime
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric

    raised = {"kept": _SecretCause, "check_fails": _SecretCause,
              "withheld": type("Cause with spaces and \u00e9", (Exception,), {})}[cause]
    if cause == "check_fails":
        def broken(_value):
            raise RuntimeError("the name check broke")
        monkeypatch.setattr(model_harness_runtime, "_safe_name", broken)

    class Raising(_ToolExecutor):
        def execute(self, *_args, **_kwargs):
            raise raised("/home/person/.codex/auth.json sk-not-a-real-key")

    fabric, broker, _calls = _mediated_chat_fabric(tmp_path, Raising(()), refresh_source=False)
    with pytest.raises(ModelHarnessRuntimeError, match="mediated chat model/tool execution failed") as failed:
        fabric.chat(capsule_id="rocko", request_id="wrapped-cause", prompt="Read health.")
    assert type(failed.value) is ModelHarnessRuntimeError and type(failed.value.__cause__) is raised
    stream = session_stream_id(fabric._chat_capsule("rocko").session)
    rows = [event.payload for event in fabric.event_store.read_stream(stream)
            if event.event_type == "model.execution.failed"]
    plain = {"error_type": "ModelHarnessRuntimeError", "error_code": "runtime_error"}
    assert rows == [{**plain, **{"kept": {"cause_type": "_SecretCause"}, "withheld": {"withheld": ["cause_type"]},
                                 "check_fails": {}}[cause]}]
    assert "auth.json" not in json.dumps(rows) and "sk-not" not in json.dumps(rows)
    assert fabric.transcript(capsule_id="rocko")["turns"][-1]["failure"] == plain
    assert broker.snapshot()["active_count"] == 0
    # No cause, or not the harness's own wrapper: no fact at all.
    assert model_harness_runtime._cause_fact(ModelHarnessRuntimeError("no cause")) == {}
    assert model_harness_runtime._cause_fact(ValueError("not ours")) == {}
