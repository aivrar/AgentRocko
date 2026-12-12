"""Real-store notification ordering and recovery; no fabric resource validation."""

from contextlib import contextmanager
from threading import Event

import pytest

from agent_rocko.context_checkpoint import CheckpointAwareContextProjector
from agent_rocko.harness_context import WORKFLOW_NOTIFICATION_PREFIX
from agent_rocko.conversation_authority import ConversationAuthorityState
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessExecutionLeaseUnavailable,
    operation_stream_id,
    session_stream_id,
)
from agent_rocko.model_harness_runtime import (
    HarnessChatExecutionPaused,
    HarnessNotificationDeferred,
    IndeterminateModelAttempt,
    ModelHarnessRuntimeError,
)
from agent_rocko.model_provider import ModelExecutionCancelled
from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice

from .test_model_harness_runtime import FakeExecutor, _runtime, _session


def _completion(store, session, operation_id="workflow-operation"):
    return store.append_command(
        command_id="completion-source-" + operation_id,
        command={"action": "completion-fixture", "operation_id": operation_id},
        stream_id=operation_stream_id(session, operation_id),
        stream_kind="operation",
        session=session,
        operation_id=operation_id,
        correlation_id=operation_id,
        events=(HarnessEventSpec("workflow.completion", {
            "schema_version": 1,
            "workflow_id": "workflow-test",
            "owner_capsule_id": "rocko",
            "status": "accepted",
            "reason": "Completed with clear resources.",
            "current_operation_id": operation_id,
            "round_count": 1,
        }),),
    )[0]


class NotificationHost:
    def __init__(self, runtime, worker):
        self.runtime = runtime
        self.worker = worker
        self.session = _session()
        self.stream_id = session_stream_id(self.session)
        self.source = _completion(runtime.store, self.session)
        self.notice = WorkflowCompletionNotice.from_event(
            self.source, owner_capsule_id="rocko", workflow_id="workflow-test",
        )
        self.validations = []
        self.entries = []
        self.exits = []
        self.dispatches = []
        self.deferral = False
        self.on_enter = None
        self.inside = False

    def history(self):
        return self.runtime.store.read_stream(self.stream_id)

    def prior(self):
        return self.runtime.store.read_correlation(self.stream_id, self.notice.request_id)

    def types(self):
        return [event.event_type for event in self.prior()]

    def state(self):
        return self.runtime._conversation_state(self.history(), self.session)

    def assert_held(self):
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            lease = self.runtime.store.acquire_execution_lease(self.stream_id)
            lease.close()

    def assert_released(self):
        lease = self.runtime.store.acquire_execution_lease(self.stream_id)
        lease.close()
        assert not self.inside

    def validate(self, session, notice):
        self.assert_held()
        self.validations.append((session, notice))
        canonical = self.runtime.store.read_stream(self.source.stream_id)
        assert len(canonical) == 1
        assert canonical[0].as_dict() == self.source.as_dict()
        expected = WorkflowCompletionNotice.from_event(
            canonical[0], owner_capsule_id="rocko", workflow_id="workflow-test",
        )
        if session != self.session or notice != expected:
            raise ValueError("fixture completion origin or session mismatch")
        # This checks this fixture's canonical origin, not future workflow ownership.

    @contextmanager
    def admission(self, request, binding, *, cancellation, resuming):
        self.assert_held()
        assert cancellation is not None
        assert request.request_id == self.notice.request_id
        assert request.stream is True
        prior = self.prior()
        pending = [e for e in prior if e.event_type == "chat.notification.message"]
        assert len(pending) == 1
        assert pending[0].payload["content"] == self.notice.content
        assert pending[0].payload["conversation_state"]["status"] == "active"
        assert not any(e.event_type == "chat.user.message" for e in prior)
        assert self.types().count("model.execution.started") == int(resuming)
        assert self.types().count("model.execution.routing-bound") == int(resuming)
        assert self.state().status == ("awaiting_reply" if resuming else "active")
        entry = (request, binding, cancellation, resuming)
        self.entries.append(entry)
        self.inside = True
        try:
            if self.deferral:
                raise HarnessNotificationDeferred("resource_capacity")
            if self.on_enter is not None:
                self.on_enter()

            def execute(actual_request, actual_binding, *, cancellation=None,
                        on_stream_event=None):
                assert self.inside
                self.assert_held()
                assert actual_request is request
                assert actual_binding == binding
                assert cancellation is not None
                assert self.state().status == "awaiting_reply"
                assert self.types().count("model.execution.started") == 1
                assert self.types().count("model.execution.routing-bound") == 1
                self.dispatches.append(actual_request)
                return self.worker.execute(
                    actual_request, cancellation=cancellation,
                    on_stream_event=on_stream_event,
                )

            yield execute
        finally:
            self.inside = False
            self.exits.append(entry)

    def call(self, **kwargs):
        arguments = dict(
            notice=self.notice, validate_notice=self.validate,
            model_admission=self.admission,
        )
        arguments.update(kwargs)
        return self.runtime.notify(self.session, **arguments)

    def append_fixture(self, event_type, payload, correlation="state-fixture"):
        return self.runtime.store.append_command(
            command_id="fixture-" + correlation,
            command={"fixture": correlation},
            stream_id=self.stream_id,
            stream_kind="session",
            session=self.session,
            operation_id=None,
            correlation_id=correlation,
            events=(HarnessEventSpec(event_type, payload),),
        )

    def defer(self):
        self.deferral = True
        try:
            with pytest.raises(HarnessNotificationDeferred) as caught:
                self.call()
            assert caught.value.reason == "resource_capacity"
        finally:
            self.deferral = False
        assert self.types() == ["chat.notification.message"]
        assert self.state().status == "active"
        self.assert_released()


@pytest.fixture
def host(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ["Notification acknowledged."])
    assert type(runtime.context_projector) is CheckpointAwareContextProjector
    value = NotificationHost(runtime, worker)
    yield value
    value.assert_released()
    runtime.stop_active()


def test_notification_uses_configured_chat_output_budget(host):
    host.runtime.chat_max_output_tokens = 4096
    host.worker.context_tokens = 16384
    outcome = host.call()
    assert outcome.status == "completed"
    assert host.worker.requests[0].max_output_tokens == 4096


def test_complete_atomic_start_exact_input_and_replay(host):
    streamed = []
    outcome = host.call(on_stream_event=streamed.append)
    assert outcome.status == "completed"
    assert not outcome.replayed
    assert len(streamed) == 1
    assert host.types() == [
        "chat.notification.message", "model.execution.started",
        "model.execution.routing-bound", "model.execution.completed",
        "chat.assistant.message",
    ]
    assert len(host.entries) == len(host.exits) == len(host.dispatches) == 1
    assert len(host.worker.requests) == 1
    request, binding, cancellation, resuming = host.entries[0]
    assert not resuming
    assert not cancellation.is_set()
    expected = host.runtime._routed_prompt(
        "chat", host.worker, outcome.context.messages,
    )
    assert request.messages == expected.messages
    assert binding == expected.binding
    data_messages = [m for m in request.messages if host.notice.content in m.content]
    assert len(data_messages) == 1
    assert data_messages[0].content == WORKFLOW_NOTIFICATION_PREFIX + host.notice.content
    assert data_messages[0].role == "user"
    pending, started, routed, completed, assistant = host.prior()
    assert pending.payload["system_context_sha256"] is None
    assert started.payload["conversation_state"]["status"] == "awaiting_reply"
    assert started.payload["routing_binding"] == binding.as_dict()
    assert routed.payload["routing_receipt"] == expected.receipt()
    assert completed.payload["result"] == outcome.result.as_dict()
    assert assistant.payload["conversation_state"]["status"] == "active"
    assert host.state().status == "active"
    assert len({e.event_id for e in host.prior()}) == 5
    assert len({e.event_hash for e in host.prior()}) == 5

    # Replaying the exact start command must recover both canonical events together.
    before = host.history()
    recovered = host.runtime._append(
        command_name="chat.notification.start",
        command={
            "request_id": host.notice.request_id,
            "message_sha256": expected.message_sha256,
        },
        stream_id=host.stream_id,
        stream_kind="session",
        session=host.session,
        operation_id=None,
        correlation_id=host.notice.request_id,
        events=tuple(HarnessEventSpec(e.event_type, e.payload) for e in (started, routed)),
    )
    assert [e.as_dict() for e in recovered] == [started.as_dict(), routed.as_dict()]
    assert host.history() == before
    replay = host.call()
    assert replay.replayed
    assert replay.result == outcome.result
    assert replay.context.as_dict() == {
        'messages': [], 'selected_event_ids': [], 'projected_bytes': 0,
        'source_heads': {host.stream_id: assistant.event_hash}, 'loss_receipt': None,
    }
    assert len(host.validations) == 2
    assert len(host.entries) == len(host.exits) == len(host.worker.requests) == 1
    assert host.history() == before
    host.assert_released()


@pytest.mark.parametrize("field,value", [
    ("notice", None), ("notice", object()),
    ("validate_notice", None), ("validate_notice", 1),
    ("model_admission", None), ("model_admission", 1),
])
def test_required_inputs_rejected_without_history(host, field, value):
    before = host.history()
    with pytest.raises(TypeError):
        host.call(**{field: value})
    assert host.history() == before
    assert not host.validations
    assert not host.entries
    assert not host.worker.requests
    host.assert_released()


@pytest.mark.parametrize(
    "system_context", ["", 1, "x" * (32 * 1024 + 1)],
    ids=["empty", "non_text", "oversized"],
)
def test_invalid_system_context(host, system_context):
    with pytest.raises(ValueError):
        host.call(system_context=system_context)
    assert not host.history()
    assert not host.entries
    assert not host.worker.requests


def test_invalid_canonical_origin_preserves_history_and_releases_h1(host):
    foreign = _completion(host.runtime.store, host.session, "foreign-operation")
    notice = WorkflowCompletionNotice.from_event(
        foreign, owner_capsule_id="rocko", workflow_id="workflow-test",
    )
    before = host.history()
    with pytest.raises(ValueError, match="origin or session"):
        host.call(notice=notice)
    assert len(host.validations) == 1
    assert host.history() == before
    assert not host.entries
    assert not host.worker.requests
    host.assert_released()


# A notice that never started may use the current authority (`model_harness_runtime.py:3330-3333`), so only mixed input conflicts.
@pytest.mark.parametrize("conflict", ["mixed"])
def test_pending_identity_conflicts_before_admission(host, conflict):
    host.defer()
    kwargs = {}
    if conflict == "mixed":
        host.append_fixture(
            "chat.user.message", {"content": "Conflicting user input"},
            correlation=host.notice.request_id,
        )
    else:
        kwargs["system_context"] = "Changed authority"
    before = host.history()
    with pytest.raises(ModelHarnessRuntimeError, match="conflicts"):
        host.call(**kwargs)
    assert host.history() == before
    assert len(host.entries) == 1
    assert not host.worker.requests
    if conflict == "mixed":
        with pytest.raises(ModelHarnessRuntimeError, match="mixes"):
            host.runtime.cancel_chat_turn(host.session, request_id=host.notice.request_id)
        assert host.history() == before


def test_h1_busy_is_typed_without_validation_or_mutation(host):
    lease = host.runtime.store.acquire_execution_lease(host.stream_id)
    try:
        with pytest.raises(HarnessNotificationDeferred) as caught:
            host.call()
        assert caught.value.reason == "session_busy"
        assert not host.validations
        assert not host.history()
        assert not host.entries
        assert not host.worker.requests
    finally:
        lease.close()
    host.assert_released()


@pytest.mark.parametrize("status", ["awaiting_reply", "ended", "failed", "idle"])
def test_only_awaiting_conversation_is_retryable(host, status):
    host.runtime._ensure_session(host.session)
    state = host.state().to_dict()
    state["status"] = status
    state = ConversationAuthorityState.from_dict(state)
    host.append_fixture("chat.state.fixture", {"conversation_state": state.to_dict()})
    before = host.history()
    with pytest.raises(ModelHarnessRuntimeError) as caught:
        host.call()
    if status == "awaiting_reply":
        assert isinstance(caught.value, HarnessNotificationDeferred)
        assert caught.value.reason == "conversation_busy"
    else:
        assert not isinstance(caught.value, HarnessNotificationDeferred)
    assert host.history() == before
    assert not host.prior()
    assert not host.entries
    assert not host.worker.requests
    host.assert_released()


def test_capacity_retry_reprojects_real_intervening_user_without_duplicate_notice(host):
    host.defer()
    pending_id = host.prior()[0].event_id
    host.worker.outputs[:] = ["Steering acknowledged.", "Completion explained."]
    steering = "Please explain how the completed work affects my latest request."
    foreground = host.runtime.chat(host.session, request_id="foreground", prompt=steering)
    assert foreground.status == "completed"
    outcome = host.call()
    assert outcome.status == "completed"
    assert host.types().count("chat.notification.message") == 1
    assert host.prior()[0].event_id == pending_id
    assert len(host.entries) == len(host.exits) == 2
    assert len(host.dispatches) == 1
    assert len(host.worker.requests) == 2
    deferred_request = host.entries[0][0]
    retried_request = host.entries[1][0]
    assert deferred_request.request_id == retried_request.request_id == host.notice.request_id
    assert deferred_request.messages != retried_request.messages
    assert any(m.role == "user" and m.content == steering for m in retried_request.messages)
    assert sum(host.notice.content in m.content for m in retried_request.messages) == 1
    expected = host.runtime._routed_prompt("chat", host.worker, outcome.context.messages)
    assert retried_request.messages == expected.messages
    assert host.state().status == "active"
    host.assert_released()


@pytest.mark.parametrize("stage", ["before_accept", "pending", "projected", "admitted"])
def test_prestart_cancellation_has_no_model_lifecycle(host, monkeypatch, stage):
    signal = Event()
    if stage == "before_accept":
        signal.set()
    elif stage == "pending":
        original = host.runtime._append

        def append(**kwargs):
            result = original(**kwargs)
            if kwargs["command_name"] == "chat.notification.accept":
                signal.set()
            return result

        monkeypatch.setattr(host.runtime, "_append", append)
    elif stage == "projected":
        original = host.runtime._observe_context_projection

        def observe(*args, **kwargs):
            result = original(*args, **kwargs)
            if kwargs["phase"] == "chat":
                signal.set()
            return result

        monkeypatch.setattr(host.runtime, "_observe_context_projection", observe)
    else:
        host.on_enter = signal.set
    with pytest.raises(ModelExecutionCancelled):
        host.call(cancellation=signal)
    assert host.types() == ([] if stage == "before_accept" else ["chat.notification.message"])
    assert host.state().status == "active"
    assert len(host.entries) == len(host.exits) == int(stage == "admitted")
    assert not host.dispatches
    assert not host.worker.requests
    host.assert_released()


def test_poststart_cancellation_terminalizes_once(host):
    host.worker.outputs[:] = [ModelExecutionCancelled()]
    with pytest.raises(ModelExecutionCancelled):
        host.call()
    assert host.types().count("model.execution.cancelled") == 1
    assert host.types().count("chat.turn.cancelled") == 1
    assert host.state().status == "active"
    before = host.history()
    with pytest.raises(ModelHarnessRuntimeError, match="terminal failure"):
        host.call()
    assert host.history() == before
    assert len(host.entries) == len(host.exits) == len(host.worker.requests) == 1
    host.assert_released()


def test_start_append_failure_exits_admission_without_synthetic_terminal(host, monkeypatch):
    original = host.runtime._append

    def append(**kwargs):
        if kwargs["command_name"] == "chat.notification.start":
            raise OSError("injected start append failure")
        return original(**kwargs)

    monkeypatch.setattr(host.runtime, "_append", append)
    with pytest.raises(OSError, match="injected start append failure"):
        host.call()
    assert host.types() == ["chat.notification.message"]
    assert host.state().status == "active"
    assert len(host.entries) == len(host.exits) == 1
    assert not host.dispatches
    assert not host.worker.requests
    host.assert_released()


def test_notification_records_start_before_loading_and_does_not_replay_failed_load(host, monkeypatch):
    from agent_rocko.model_provider import ModelProviderError
    loads = []

    def failed_load(**kwargs):
        assert host.types().count('model.execution.started') == 1
        loads.append(True)
        raise ModelProviderError('route_unhealthy', 'model did not become ready')

    monkeypatch.setattr(host.worker, 'ensure_model_loaded', failed_load, raising=False)
    with pytest.raises(ModelProviderError, match='did not become ready'):
        host.call()
    assert host.types().index('model.execution.started') < host.types().index('model.execution.failed')
    assert not host.worker.requests and loads == [True]
    with pytest.raises(ModelHarnessRuntimeError, match='terminal failure'):
        host.call()
    assert loads == [True]


@pytest.mark.parametrize("fault", ["provider", "invalid_result"])
def test_execution_failure_is_durable_and_cannot_restart(host, monkeypatch, fault):
    if fault == "provider":
        host.worker.outputs[:] = [RuntimeError("injected provider failure")]
    else:
        def invalid(request, *, cancellation=None, on_stream_event=None):
            host.worker.requests.append(request)
            return object()

        monkeypatch.setattr(host.worker, "execute", invalid)
    with pytest.raises(Exception) as caught:
        host.call()
    assert not isinstance(caught.value, HarnessNotificationDeferred)
    if fault == "provider":
        assert str(caught.value) == "injected provider failure"
    failed = [e for e in host.prior() if e.event_type == "model.execution.failed"]
    assert len(failed) == 1
    assert failed[0].payload["error_type"] == type(caught.value).__name__
    assert host.types().count("chat.turn.failed") == 1
    assert "model.execution.completed" not in host.types()
    assert host.state().status == "active"
    before = host.history()
    with pytest.raises(ModelHarnessRuntimeError, match="terminal failure"):
        host.call()
    assert host.history() == before
    assert len(host.entries) == len(host.exits) == len(host.dispatches) == 1
    assert len(host.worker.requests) == 1
    host.assert_released()


def test_orphaned_started_notification_refuses_restart_and_can_be_cancelled(host, monkeypatch):
    def orphan(*args, **kwargs):
        raise IndeterminateModelAttempt("injected interruption after durable start")

    with monkeypatch.context() as patch:
        patch.setattr(host.runtime, "_run_chat_turn", orphan)
        with pytest.raises(IndeterminateModelAttempt):
            host.call()
    assert host.types() == [
        "chat.notification.message", "model.execution.started", "model.execution.routing-bound",
    ]
    assert host.state().status == "awaiting_reply"
    before = host.history()
    with pytest.raises(IndeterminateModelAttempt, match="no terminal receipt"):
        host.call()
    assert host.history() == before
    assert len(host.entries) == len(host.exits) == 1
    assert not host.worker.requests
    host.assert_released()
    result = host.runtime.cancel_chat_turn(host.session, request_id=host.notice.request_id)
    assert result == {"request_id": host.notice.request_id, "status": "cancelled", "changed": True}
    assert host.state().status == "active"


def _pause(host):
    host.worker.outputs[:] = [
        HarnessChatExecutionPaused("approval-1", "Approval required", {"approved": False}),
        "Approved completion reply.",
    ]
    with pytest.raises(HarnessChatExecutionPaused) as caught:
        host.call()
    assert caught.value.pause_id == "approval-1"
    assert host.types().count("model.execution.paused") == 1
    assert host.state().status == "awaiting_reply"
    assert len(host.entries) == len(host.exits) == 1
    host.assert_released()


def test_paused_exact_resume_preserves_start_routing_and_exits_host(host):
    _pause(host)
    original = tuple(e for e in host.prior() if e.event_type in {
        "model.execution.started", "model.execution.routing-bound",
    })
    outcome = host.call()
    assert outcome.status == "completed"
    assert [entry[3] for entry in host.entries] == [False, True]
    assert host.entries[0][0] == host.entries[1][0]
    assert host.entries[0][1] == host.entries[1][1]
    assert tuple(e for e in host.prior() if e.event_type in {
        "model.execution.started", "model.execution.routing-bound",
    }) == original
    assert len(host.entries) == len(host.exits) == len(host.dispatches) == 2
    assert len(host.worker.requests) == 2
    assert host.state().status == "active"
    host.assert_released()


@pytest.mark.parametrize("change", ["route", "context", "authority", "count"])
def test_paused_changed_input_refused_before_readmission(host, change):
    _pause(host)
    kwargs = {}
    if change == "route":
        kwargs["executor"] = FakeExecutor("worker.test", "changed-model", [], port=18001)
    elif change == "context":
        host.append_fixture(
            "chat.assistant.message", {"content": "Injected changed canonical context."},
            correlation="changed-context",
        )
    elif change == "count":
        from dataclasses import replace
        from agent_rocko.model_provider import ModelMessage

        projector = host.runtime.context_projector
        host.runtime.context_projector = lambda events: replace(
            projector(events), messages=(ModelMessage("user", "Extra history."),) * 848)
    else:
        kwargs["system_context"] = "Changed authority context"
    before = host.history()
    if change == "route":
        from agent_rocko.model_provider import ModelProviderError

        with pytest.raises(ModelProviderError, match="model settings changed"):
            host.call(**kwargs)
        assert len(host.entries) == len(host.exits) == len(host.worker.requests) == 1
        assert host.state().status == "active"
        assert not kwargs["executor"].requests
        host.assert_released()
        return
    error = ModelHarnessRuntimeError if change == "authority" else IndeterminateModelAttempt
    with pytest.raises(error, match="limit is 847 messages" if change == "count" else None):
        host.call(**kwargs)
    assert host.history() == before
    assert len(host.entries) == len(host.exits) == len(host.worker.requests) == 1
    assert host.state().status == "awaiting_reply"
    host.assert_released()


def test_cancel_paused_notification_and_terminal_idempotence(host):
    _pause(host)
    result = host.runtime.cancel_chat_turn(host.session, request_id=host.notice.request_id)
    assert result == {"request_id": host.notice.request_id, "status": "cancelled", "changed": True}
    assert host.state().status == "active"
    assert host.types().count("model.execution.cancelled") == 1
    assert host.types().count("chat.turn.cancelled") == 1
    before = host.history()
    assert host.runtime.cancel_chat_turn(host.session, request_id=host.notice.request_id) == {
        "request_id": host.notice.request_id, "status": "cancelled", "changed": False,
    }
    with pytest.raises(ModelHarnessRuntimeError, match="terminal failure"):
        host.call()
    assert host.history() == before
    assert len(host.entries) == len(host.exits) == len(host.worker.requests) == 1
    host.assert_released()


@pytest.mark.parametrize("notice_state", ["completed", "paused", "pending"])
def test_chat_rejects_notification_identity_before_replay_or_execution(host, notice_state):
    if notice_state == "completed":
        host.call()
    elif notice_state == "paused":
        _pause(host)
    else:
        host.defer()
    before = host.history()
    entries = list(host.entries)
    exits = list(host.exits)
    dispatches = list(host.dispatches)
    requests = list(host.worker.requests)
    validations = list(host.validations)

    def unexpected_execution(*args, **kwargs):
        pytest.fail("cross-kind chat reached model execution")

    with pytest.raises(ModelHarnessRuntimeError, match="notification identity"):
        host.runtime.chat(
            host.session,
            request_id=host.notice.request_id,
            prompt="A distinct real user prompt must not reuse notification identity.",
            model_execution=unexpected_execution,
        )
    assert host.history() == before
    assert "chat.user.message" not in host.types()
    assert host.entries == entries
    assert host.exits == exits
    assert host.dispatches == dispatches
    assert host.worker.requests == requests
    assert host.validations == validations
    host.assert_released()


def test_lowered_output_limit_closes_paused_notification(host):
    from agent_rocko.model_provider import ModelProviderError
    _pause(host)
    host.worker.model_output_tokens = 128
    with pytest.raises(ModelProviderError, match="send the request again"):
        host.call()
    assert host.types()[-2:] == ["model.execution.failed", "chat.turn.failed"]
    assert host.state().status == "active" and len(host.worker.requests) == 1
