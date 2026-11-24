from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from threading import Event
import time

import pytest

from agent_rocko.model_harness_runtime import (
    HarnessChatExecutionPaused,
    IndeterminateModelAttempt,
    ModelHarnessRuntimeError,
)
from agent_rocko.model_provider import ModelToolCall
from agent_rocko.orchestrator_fabric import ModelExecutionCancelled
from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice

from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
from .test_workflow_notification_runtime import (
    NotificationHost,
    _completion,
    session_stream_id,
)


class _Host(NotificationHost):
    # Reuse the isolated canonical-source validator, with the real capsule session.
    def __init__(self, fabric, worker):
        self.fabric = fabric
        self.runtime = fabric.harness.runtime
        self.worker = worker
        self.capsule = fabric._chat_capsule('rocko')
        self.session = self.capsule.session
        self.stream_id = session_stream_id(self.session)
        self.source = _completion(self.runtime.store, self.session)
        self.notice = WorkflowCompletionNotice.from_event(
            self.source, owner_capsule_id='rocko', workflow_id='workflow-test',
        )
        self.validations = []
        self.entries = []
        self.exits = []
        self.dispatches = []
        self.receipts = []
        self.inside = False
        self.on_enter = None
        self.pause_error = None

    def native(self, request, binding, *, cancellation=None, resuming=False):
        return self.fabric._notification_model_admission(
            self.capsule, self.notice.request_id, self.worker, request, binding,
            cancellation=cancellation, resuming=resuming, mediated=True,
        )

    @contextmanager
    def admission(self, request, binding, *, cancellation, resuming):
        self.assert_held()
        entry = (request, binding, cancellation, resuming)
        self.entries.append(entry)
        with self.native(
            request, binding, cancellation=cancellation, resuming=resuming,
        ) as execute:
            self.inside = True
            try:
                graph = self.authority().snapshot()
                receipt = self.fabric.resource_broker.lease_view(
                    graph.workloads[0].lease_id,
                ).receipt
                self.receipts.append(receipt)
                assert self.fabric.resource_broker.snapshot()['active_count'] == 1
                assert request.request_id == self.notice.request_id
                assert request.stream is True
                expected = self.runtime.routing_policy.bind(
                    'chat', self.worker.route,
                    core_system_prompt=self.runtime.system_prompt + '\n\n'
                    + self.fabric._capsule_system_context(self.capsule),
                )
                assert binding == expected
                if self.on_enter is not None:
                    self.on_enter()

                def dispatch(actual, actual_binding, **kwargs):
                    assert actual is request
                    assert actual_binding == binding
                    self.assert_held()
                    assert self.types().count('model.execution.started') == 1
                    assert self.types().count('model.execution.routing-bound') == 1
                    assert self.state().status == 'awaiting_reply'
                    self.dispatches.append(actual)
                    try:
                        return execute(actual, actual_binding, **kwargs)
                    except HarnessChatExecutionPaused:
                        if self.pause_error is not None:
                            raise self.pause_error
                        raise

                yield dispatch
            finally:
                self.inside = False
                self.exits.append(entry)

    def call(self, **kwargs):
        return super().call(
            system_context=self.fabric._capsule_system_context(self.capsule),
            executor=self.worker, **kwargs,
        )

    def authority(self):
        operation_id, _, _ = self.fabric._chat_tool_operation_ids(
            self.capsule.capsule_id, self.notice.request_id,
        )
        return self.fabric._operation_authority(operation_id)

    def canonical(self):
        notices = [e for e in self.prior() if e.event_type == 'chat.notification.message']
        assert len(notices) == 1
        assert notices[0].payload['content'] == self.notice.content
        assert 'chat.user.message' not in self.types()
        assert self.validations
        assert all(pair == (self.session, self.notice) for pair in self.validations)


def _same_identity(current, admitted):
    assert current.broker_revision >= admitted.broker_revision
    assert replace(current, broker_revision=admitted.broker_revision) == admitted


def _clear(broker):
    snapshot = broker.snapshot()
    for field in (
        'active_count', 'cleanup_required_count', 'active_activity_count',
        'active_process_count', 'provider_quota_reservation_count',
    ):
        assert snapshot[field] == 0


def _terminal(host, broker, status):
    graph = host.authority().snapshot()
    assert graph.status == status
    assert len(graph.workloads) == 1
    assert graph.workloads[0].state == status
    lease = broker.lease_view(graph.workloads[0].lease_id)
    assert lease.status in {'released', 'expired', 'revoked'}
    if host.receipts:
        _same_identity(lease.receipt, host.receipts[0])
    _clear(broker)
    host.assert_released()


@pytest.fixture
def make_host(tmp_path):
    created = []

    def make(effect=False):
        tool = 'application_fixture_write' if effect else 'application_system_health'
        payload = {'value': 7} if effect else {'detail': 'summary'}
        worker = _ToolExecutor((
            ('Inspecting the completion.', (
                ModelToolCall('call-notice', tool, {'payload': payload}),
            )),
            ('Completion handled.', ()),
        ))
        fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
        host = _Host(fabric, worker)
        created.append((host, broker))
        return host, broker, calls

    yield make
    for host, broker in created:
        host.runtime.stop_active()
        _clear(broker)


def _approve(host, pending):
    return host.fabric.chat_tool_control(
        capsule_id=host.capsule.capsule_id, request_id=host.notice.request_id,
        action='approve',
        invocation_id=pending['invocation']['invocation_id'],
        expected_invocation_sha256=pending['invocation_sha256'],
        approval_id='approval-notice', approved_by='fixture-user',
        expires_at_ns=time.time_ns() + 30_000_000_000,
    )


def test_read_tool_completes_with_one_lease_and_canonical_notice(make_host, monkeypatch):
    host, broker, calls = make_host()
    original = host.worker.execute
    fences = []

    def execute(request, **kwargs):
        snapshot = broker.snapshot()
        assert snapshot['active_count'] == 1
        fences.append(snapshot['next_fencing_token'])
        graph = host.authority().snapshot()
        assert graph.workloads[0].lease_id == host.receipts[0].lease_id
        return original(request, **kwargs)

    monkeypatch.setattr(host.worker, 'execute', execute)
    outcome = host.call()
    assert outcome.status == 'completed'
    assert outcome.result.content.startswith('Completion handled.')
    assert not outcome.replayed
    assert calls == [{'principal_id': 'capsule/rocko', 'payload': {'detail': 'summary'}}]
    assert len(host.worker.requests) == 2
    assert len(fences) == 2 and fences[0] == fences[1]
    assert len(host.entries) == len(host.exits) == 1
    assert host.entries[0][3] is False
    host.canonical()
    assert host.types().count('model.execution.started') == 1
    assert host.types().count('model.execution.completed') == 1
    _terminal(host, broker, 'completed')


def test_effect_pause_exact_approval_resume_and_completed_replay(make_host):
    host, broker, calls = make_host(effect=True)
    with pytest.raises(HarnessChatExecutionPaused) as caught:
        host.call()
    pause = caught.value
    assert pause.reason == 'exact_tool_approval_required'
    pending = pause.details['tool']['pending']
    assert pending['invocation']['tool_id'] == 'application.fixture.write'
    assert calls == []
    assert len(host.worker.requests) == 1
    assert host.types().count('model.execution.paused') == 1
    graph = host.authority().snapshot()
    assert graph.status == 'active'
    assert graph.workloads[0].state in {'running', 'verifying'}
    held = broker.lease_view(graph.workloads[0].lease_id)
    assert held.status == 'active'
    _same_identity(held.receipt, host.receipts[0])
    assert broker.snapshot()['active_count'] == 1
    host.assert_released()
    inspected = host.fabric.chat_tool_control(
        capsule_id='rocko', request_id=host.notice.request_id, action='pending',
    )
    assert len(inspected['pending']) == 1
    assert inspected['pending'][0]['invocation_sha256'] == pending['invocation_sha256']
    assert _approve(host, pending)['resume_required'] is True
    completed = host.call()
    assert completed.status == 'completed'
    assert completed.result.content.startswith('Completion handled.')
    assert [entry[3] for entry in host.entries] == [False, True]
    assert host.entries[0][1] == host.entries[1][1]
    _same_identity(host.receipts[1], host.receipts[0])
    assert calls == [{'principal_id': 'capsule/rocko', 'payload': {'value': 7}}]
    assert len(host.worker.requests) == 2
    host.canonical()
    assert host.types().count('model.execution.started') == 1
    _terminal(host, broker, 'completed')
    before = (list(host.worker.requests), list(calls), list(host.entries), host.prior())
    replay = host.call()
    assert replay.replayed is True
    assert replay.result == completed.result
    assert (host.worker.requests, calls, host.entries, host.prior()) == before
    _terminal(host, broker, 'completed')


def test_start_append_failure_fails_admitted_graph_without_dispatch(make_host, monkeypatch):
    host, broker, calls = make_host()
    original = host.runtime._append

    def append(**kwargs):
        if kwargs['command_name'] == 'chat.notification.start':
            assert broker.snapshot()['active_count'] == 1
            raise OSError('injected start append failure')
        return original(**kwargs)

    monkeypatch.setattr(host.runtime, '_append', append)
    with pytest.raises(OSError, match='injected start append failure'):
        host.call()
    assert not host.worker.requests and not calls and not host.dispatches
    assert host.types() == ['chat.notification.message', 'turn.context.stored']  # Source244: stored once.
    assert host.state().status == 'active'
    assert len(host.entries) == len(host.exits) == 1
    _terminal(host, broker, 'failed')


@pytest.mark.parametrize('when', ['before', 'admitted', 'provider'])
def test_cancellation_never_dispatches_requested_effect(make_host, monkeypatch, when):
    host, broker, calls = make_host(effect=True)
    signal = Event()
    if when == 'before':
        signal.set()
    elif when == 'admitted':
        host.on_enter = signal.set
    else:
        original = host.worker.execute

        def execute(request, **kwargs):
            result = original(request, **kwargs)
            signal.set()
            return result

        monkeypatch.setattr(host.worker, 'execute', execute)
    with pytest.raises(ModelExecutionCancelled):
        host.call(cancellation=signal)
    assert calls == []
    assert len(host.worker.requests) == int(when == 'provider')
    if when == 'before':
        assert host.authority().snapshot() is None
        assert not host.entries
        _clear(broker)
        host.assert_released()
    else:
        _terminal(host, broker, 'failed')
    if when == 'provider':
        assert 'model.execution.cancelled' in host.types()
        with pytest.raises(ModelHarnessRuntimeError, match='terminal failure'):
            host.call()
        assert len(host.worker.requests) == 1
        assert calls == []


def test_composition_setup_failure_terminalizes_owned_graph(make_host, monkeypatch):
    host, broker, calls = make_host()
    import agent_rocko.orchestrator_fabric as fabric_module

    error = RuntimeError('injected composition failure')
    receipts = []

    def fail(*args, **kwargs):
        graph = host.authority().snapshot()
        assert graph.status == 'active'
        assert graph.workloads[0].state == 'running'
        assert broker.snapshot()['active_count'] == 1
        receipts.append(broker.lease_view(graph.workloads[0].lease_id).receipt)
        raise error

    monkeypatch.setattr(fabric_module, 'compose_mediated_harness_operation', fail)
    with pytest.raises(RuntimeError, match='injected composition failure') as caught:
        host.call()
    assert caught.value is error
    assert not host.worker.requests and not calls
    assert len(receipts) == 1
    final = broker.lease_view(receipts[0].lease_id)
    _same_identity(final.receipt, receipts[0])
    _terminal(host, broker, 'failed')


def test_resume_rejects_missing_and_terminal_graph_without_admission(make_host):
    host, broker, calls = make_host()
    original_admission = host.admission

    @contextmanager
    def require_existing(request, binding, *, cancellation, resuming):
        with host.native(request, binding, cancellation=cancellation, resuming=True) as execute:
            yield execute

    host.admission = require_existing
    with pytest.raises(ModelHarnessRuntimeError, match='existing owned approval work'):
        host.call()
    assert host.authority().snapshot() is None
    assert not host.worker.requests and not calls
    _clear(broker)
    host.admission = original_admission
    host.call()
    request, binding, _, _ = host.entries[0]
    before = broker.snapshot()
    graph = host.authority().snapshot()
    with pytest.raises(ModelHarnessRuntimeError, match='existing owned approval work'):
        with host.native(request, binding, resuming=True):
            pytest.fail('terminal work resumed')
    assert broker.snapshot() == before
    assert host.authority().snapshot() == graph
    assert len(host.worker.requests) == 2 and len(calls) == 1
    _terminal(host, broker, 'completed')


def test_pause_append_failure_cleans_up_and_refuses_indeterminate_replay(make_host, monkeypatch):
    host, broker, calls = make_host(effect=True)
    original = host.runtime._append
    error = OSError('injected pause append failure')
    pause_appends = []

    def append(**kwargs):
        if kwargs['command_name'].startswith('chat.pause.'):
            assert len(host.worker.requests) == 1
            assert len(host.dispatches) == 1
            assert calls == []
            assert host.types().count('model.execution.started') == 1
            assert host.types().count('model.execution.routing-bound') == 1
            assert host.state().status == 'awaiting_reply'
            assert broker.snapshot()['active_count'] == 1
            pause_appends.append(kwargs['command_name'])
            raise error
        return original(**kwargs)

    monkeypatch.setattr(host.runtime, '_append', append)
    with pytest.raises(OSError, match='injected pause append failure') as caught:
        host.call()
    assert caught.value is error
    assert len(pause_appends) == 1
    assert len(host.worker.requests) == len(host.dispatches) == 1
    assert len(host.entries) == len(host.exits) == 1
    assert calls == []
    host.canonical()
    assert host.types().count('model.execution.started') == 1
    assert host.types().count('model.execution.routing-bound') == 1
    assert not any(event_type in host.types() for event_type in (
        'model.execution.paused', 'model.execution.completed',
        'model.execution.failed', 'model.execution.cancelled',
    ))
    assert host.state().status == 'awaiting_reply'
    _terminal(host, broker, 'failed')

    before = (
        list(host.worker.requests), list(host.dispatches), list(host.entries),
        host.prior(), host.authority().snapshot(), broker.snapshot(),
    )
    with pytest.raises(IndeterminateModelAttempt):
        host.call()
    assert (
        host.worker.requests, host.dispatches, host.entries,
        host.prior(), host.authority().snapshot(), broker.snapshot(),
    ) == before
    assert calls == []
    assert len(pause_appends) == 1
    assert host.state().status == 'awaiting_reply'
    _terminal(host, broker, 'failed')


def test_caller_terminal_error_replacing_pause_releases_owned_work(make_host):
    host, broker, calls = make_host(effect=True)
    error = RuntimeError('caller rejected paused turn')
    host.pause_error = error
    with pytest.raises(RuntimeError, match='caller rejected paused turn') as caught:
        host.call()
    assert caught.value is error
    assert calls == [] and len(host.worker.requests) == 1
    assert 'model.execution.failed' in host.types()
    _terminal(host, broker, 'failed')
    with pytest.raises(ModelHarnessRuntimeError, match='terminal failure'):
        host.call()
    assert calls == [] and len(host.worker.requests) == 1
