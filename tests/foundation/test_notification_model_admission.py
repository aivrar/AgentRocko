from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from threading import Event
from types import SimpleNamespace
import time

import pytest

from agent_rocko.global_resource_broker import (
    GlobalResourceBroker,
    GlobalResourceLeaseRejected,
)
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    MAX_PROVIDER_QUOTA_WINDOW_NS,
    GlobalProviderQuotaLimit,
)
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelUsage
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_fabric import (
    ModelExecutionCancelled,
    ModelHarnessRuntimeError,
    OrchestratorFabric,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor

from .test_orchestrator_fabric import ROOT, _Executor, _EvidenceReviewerExecutor


PROVIDER = 'resource.test'
WINDOW = MAX_PROVIDER_QUOTA_WINDOW_NS
LEASE = 600_000_000_000


class _Clock:
    def __init__(self):
        self.start = (time.time_ns() // WINDOW) * WINDOW + WINDOW // 2
        self.now = self.start

    def __call__(self):
        self.now += 1_000
        assert self.now < self.start + WINDOW // 4
        return self.now

    def advance_to(self, value):
        assert value >= self.now
        self.now = value


class _Provider(_Executor):
    def __init__(self):
        super().__init__(PROVIDER, 'resource-model', 'ok', 18001)
        self.route = replace(self.route, privacy='remote_allowed')
        self.error = None
        self.observe = None
        self.used = False

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        result = super().execute(
            request, cancellation=cancellation, on_stream_event=on_stream_event,
        )
        if self.observe is not None:
            self.observe(cancellation, on_stream_event)
        if self.error is not None:
            raise self.error
        return replace(
            result,
            usage=ModelUsage(prompt_tokens=5, completion_tokens=2, total_tokens=7),
        ) if self.used else result


def _vector(cpu=100, slots=1):
    return ResourceVector(
        cpu, 10_000_000, 1, 0, 0, {},
        provider_slots_by_provider={PROVIDER: slots},
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(time, 'time_ns', clock)
    state = tmp_path / 'state'
    capacity = ResourceVector(
        10_000, 1_000_000_000, 100, 0, 0, {},
        provider_slots_by_provider={PROVIDER: 4},
    )
    budget = ResourceBudget(
        capacity, capacity, ResourceVector(0, 0, 0, 0, 0, {}),
    )
    broker = GlobalResourceBroker(
        state / 'resources.sqlite3', budget,
        provider_quota_limits={PROVIDER: GlobalProviderQuotaLimit(
            GLOBAL_RESOURCE_SCHEMA_VERSION, PROVIDER, WINDOW, 100_000, 200_000,
        )},
    )
    provider = _Provider()
    governor = HarnessResourceGovernor(
        broker, owner_instance_id='fixture-owner',
        phase_resources={p: _vector() for p in ('chat', 'worker', 'reviewer')},
        lease_duration_ns=LEASE,
        provider_cost_microunits_per_token={PROVIDER: 2},
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(state / 'harness' / 'events.sqlite3'), provider,
        reviewer=_EvidenceReviewerExecutor(),
        artifact_root=state / 'harness' / 'artifacts',
        resource_governor=governor,
    )
    fabric = OrchestratorFabric(
        state_root=state, source_root=ROOT, build_id='build-one',
        instance_id='instance-one', resource_broker=broker,
        harness=HarnessBootstrap(runtime, ROOT, broker),
        operation_log=OperationDebugLog(tmp_path / 'logs'),
    )
    capsule = fabric._chat_capsule('rocko')
    binding = runtime.routing_policy.bind(
        'chat', provider.route, core_system_prompt=runtime.system_prompt,
    )
    yield SimpleNamespace(
        fabric=fabric, broker=broker, governor=governor, provider=provider,
        capsule=capsule, binding=binding, clock=clock,
    )
    runtime.stop_active()
    snapshot = broker.snapshot()
    assert snapshot['active_count'] == 0
    assert snapshot['cleanup_required_count'] == 0
    assert snapshot['active_activity_count'] == 0
    assert snapshot['active_process_count'] == 0


def _request(request_id='notification'):
    return ModelRequest(
        request_id, (ModelMessage('user', 'hello'),),
        max_output_tokens=16, stream=False,
    )


def _context(env, request, *, cancellation=None, resuming=False, request_id=None):
    return env.fabric._notification_model_admission(
        env.capsule, request.request_id if request_id is None else request_id,
        env.provider, request, env.binding,
        cancellation=cancellation, resuming=resuming, mediated=False,
    )


def _authority(env, request):
    operation_id, _, _ = env.fabric._chat_tool_operation_ids(
        env.capsule.capsule_id, request.request_id,
    )
    return env.fabric._operation_authority(operation_id)


def _terminal(env, request, status):
    snapshot = _authority(env, request).snapshot()
    assert snapshot.status == status
    assert len(snapshot.workloads) == 1
    workload = snapshot.workloads[0]
    assert workload.state == status
    assert env.broker.lease_view(workload.lease_id).status == 'released'
    assert env.broker.snapshot()['active_activity_count'] == 0
    return snapshot


def _admit(env, request):
    return env.fabric._chat_resource_workload(
        env.capsule, request.request_id, env.provider, request=request,
        allow_pending_retry=True,
    )


def _release_args(receipt):
    return dict(
        lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id, reason='fixture-cleanup',
    )


def _finish(env, authority, workload):
    env.fabric._finish_chat_resource_operation(
        authority, workload_id=workload.workload_id,
        lease_id=workload.lease_id, fencing_token=workload.fencing_token,
        succeeded=False, failure_reason='fixture-cleanup',
    )


def test_plain_borrows_one_admitted_lease_and_settles_usage(env, monkeypatch):
    request = _request()
    borrowed = []
    settlements = []
    execute_borrowed = env.governor.execute_borrowed
    settle = env.broker.settle_provider_quota

    def observe_borrowed(executor, actual, **kwargs):
        borrowed.append(kwargs['receipt'])
        return execute_borrowed(executor, actual, **kwargs)

    def observe_settlement(receipt, **kwargs):
        result = settle(receipt, **kwargs)
        settlements.append((receipt, kwargs))
        return result

    monkeypatch.setattr(env.governor, 'execute_borrowed', observe_borrowed)
    monkeypatch.setattr(env.broker, 'settle_provider_quota', observe_settlement)
    env.provider.used = True
    stream_callback = lambda event: None

    with _context(env, request) as execute:
        graph = _authority(env, request).snapshot()
        assert graph.status == 'active'
        assert graph.workloads[0].state == 'running'
        receipt = env.broker.lease_view(graph.workloads[0].lease_id).receipt
        before = env.broker.snapshot()
        assert before['active_count'] == 1
        assert before['provider_quota_reservation_count'] == 1
        assert env.provider.requests == []
        binding_before = env.binding.as_dict()
        with pytest.raises(FrozenInstanceError):
            env.binding.phase = 'worker'

        def observe(signal, callback):
            current = env.broker.snapshot()
            assert current['active_count'] == 1
            assert current['active_activity_count'] == 1
            assert current['next_fencing_token'] == before['next_fencing_token']
            assert callback is stream_callback
            assert not signal.is_set()

        env.provider.observe = observe
        result = execute(request, env.binding, on_stream_event=stream_callback)
        assert result.content == 'ok'
        assert env.binding.as_dict() == binding_before
        assert borrowed == [receipt]
        assert len(settlements) == 1
        settled_receipt, values = settlements[0]
        assert settled_receipt == receipt
        assert values['provider_id'] == PROVIDER
        assert values['actual_tokens'] == 7
        assert values['actual_cost_microunits'] == 14
        assert env.broker.lease_view(receipt.lease_id).status == 'active'
        assert env.broker.snapshot()['active_activity_count'] == 0
    assert env.provider.requests == [request]
    _terminal(env, request, 'completed')


@pytest.mark.parametrize('kind', ['provider', 'cancel', 'body', 'swallow'])
def test_errors_fail_graph_and_release(env, kind):
    request = _request()
    error = ModelExecutionCancelled() if kind == 'cancel' else RuntimeError('test-error')
    if kind != 'body':
        env.provider.error = error
    with pytest.raises(type(error)) as caught:
        with _context(env, request) as execute:
            if kind == 'swallow':
                with pytest.raises(RuntimeError) as inner:
                    execute(request, env.binding)
                assert inner.value is error
            else:
                execute(request, env.binding)
                if kind == 'body':
                    raise error
    assert caught.value is error
    assert env.provider.requests == [request]
    snapshot = _terminal(env, request, 'failed')
    assert snapshot.workloads[0].failure_reason == type(error).__name__


def test_exit_without_dispatch_fails(env):
    request = _request()
    with pytest.raises(ModelHarnessRuntimeError, match='without a model result'):
        with _context(env, request):
            pass
    assert env.provider.requests == []
    _terminal(env, request, 'failed')


def test_swallowed_double_dispatch_still_fails(env):
    request = _request()
    with pytest.raises(ModelHarnessRuntimeError, match='only one dispatch'):
        with _context(env, request) as execute:
            execute(request, env.binding)
            with pytest.raises(ModelHarnessRuntimeError, match='only one dispatch'):
                execute(request, env.binding)
    assert env.provider.requests == [request]
    _terminal(env, request, 'failed')


@pytest.mark.parametrize('kind', ['request', 'binding'])
def test_prepared_input_mismatch_is_sticky(env, kind):
    request = _request()
    actual = replace(request, max_output_tokens=15) if kind == 'request' else request
    binding = replace(env.binding, phase='worker') if kind == 'binding' else env.binding
    with pytest.raises(ModelHarnessRuntimeError, match='only one dispatch'):
        with _context(env, request) as execute:
            with pytest.raises(ModelHarnessRuntimeError, match='prepared input'):
                execute(actual, binding)
            with pytest.raises(ModelHarnessRuntimeError, match='only one dispatch'):
                execute(request, env.binding)
    assert env.provider.requests == []
    _terminal(env, request, 'failed')


@pytest.mark.parametrize('kind', ['cancel', 'resume', 'identity'])
def test_preentry_rejection_creates_no_graph(env, kind):
    request = _request()
    signal = Event()
    signal.set()
    kwargs = {}
    error = ModelHarnessRuntimeError
    if kind == 'cancel':
        kwargs['cancellation'] = signal
        error = ModelExecutionCancelled
    elif kind == 'resume':
        kwargs['resuming'] = True
    else:
        kwargs['request_id'] = 'different'
        error = ValueError
    with pytest.raises(error):
        with _context(env, request, **kwargs):
            pytest.fail('invalid admission entered')
    assert _authority(env, request).snapshot() is None
    if kind == 'identity':
        assert _authority(env, _request('different')).snapshot() is None
    assert env.broker.snapshot()['active_count'] == 0
    assert env.provider.requests == []


@pytest.mark.parametrize('kind', ['original', 'callback', 'after'])
def test_cancellation_cleans_up_exact_admission(env, kind):
    request = _request()
    signal = Event()
    if kind == 'after':
        env.provider.observe = lambda cancellation, callback: signal.set()
    with pytest.raises(ModelExecutionCancelled):
        with _context(env, request, cancellation=signal if kind != 'callback' else None) as execute:
            assert env.broker.snapshot()['active_count'] == 1
            if kind != 'after':
                signal.set()
            execute(request, env.binding, cancellation=signal if kind == 'callback' else None)
    assert env.provider.requests == ([request] if kind == 'after' else [])
    _terminal(env, request, 'failed')


@pytest.mark.parametrize('kind', ['running', 'completed', 'failed'])
def test_nonresuming_cannot_restart_existing_work(env, kind):
    request = _request()
    if kind == 'running':
        authority, workload, _ = _admit(env, request)
    elif kind == 'completed':
        with _context(env, request) as execute:
            execute(request, env.binding)
    else:
        with pytest.raises(ModelHarnessRuntimeError):
            with _context(env, request):
                pass
    before = _authority(env, request).snapshot()
    broker_before = env.broker.snapshot()
    calls = list(env.provider.requests)
    try:
        with pytest.raises(ModelHarnessRuntimeError, match='cannot restart'):
            with _context(env, request):
                pytest.fail('existing work restarted')
        assert _authority(env, request).snapshot() == before
        assert env.broker.snapshot() == broker_before
        assert env.provider.requests == calls
    finally:
        if kind == 'running':
            _finish(env, authority, workload)


@pytest.mark.parametrize('terminal', [False, True], ids=['active', 'released'])
@pytest.mark.parametrize('field', ['lease_id', 'fencing_token', 'owner_instance_id', 'operation_id'])
def test_release_checks_exact_ownership_even_when_terminal(env, terminal, field):
    authority, workload, lease = _admit(env, _request('first'))
    other_authority, other_workload, other = _admit(env, _request('second'))
    args = _release_args(lease.receipt)
    try:
        if terminal:
            env.fabric._release_chat_tool_lease(**args)
            env.fabric._release_chat_tool_lease(**_release_args(other.receipt))
        wrong = dict(args)
        wrong[field] = {
            'lease_id': other.receipt.lease_id,
            'fencing_token': lease.receipt.fencing_token + 1,
            'owner_instance_id': 'wrong-owner',
            'operation_id': 'wrong-operation',
        }[field]
        before = env.broker.snapshot()
        with pytest.raises(ModelHarnessRuntimeError, match='ownership mismatch'):
            env.fabric._release_chat_tool_lease(**wrong)
        assert env.broker.snapshot() == before
        env.fabric._release_chat_tool_lease(**args)
        env.fabric._release_chat_tool_lease(**args)
        assert env.broker.lease_view(lease.receipt.lease_id).status == 'released'
    finally:
        _finish(env, authority, workload)
        _finish(env, other_authority, other_workload)


@pytest.mark.parametrize('kind', ['active', 'expired', 'transition'])
def test_bound_activity_requires_real_cleanup(env, kind):
    authority, workload, lease = _admit(env, _request())
    receipt = lease.receipt
    args = _release_args(receipt)
    env.broker.bind_activity(
        receipt, activity_kind='provider_request',
        activity_id='logical-qa-activity', now_ns=env.clock(),
    )
    try:
        if kind == 'active':
            with pytest.raises(GlobalResourceLeaseRejected):
                env.fabric._release_chat_tool_lease(**args)
            assert env.broker.lease_view(receipt.lease_id).status == 'active'
        else:
            env.clock.advance_to(receipt.expires_at_ns + 1)
            if kind == 'expired':
                released = env.broker.release(**args, now_ns=env.clock())
                assert released.status == 'cleanup_required'
            else:
                # lease_view deliberately does not perform expiry recovery.
                assert env.broker.lease_view(receipt.lease_id).status == 'active'
            with pytest.raises(ModelHarnessRuntimeError, match='cleanup is incomplete'):
                env.fabric._release_chat_tool_lease(**args)
            current = env.broker.lease_view(receipt.lease_id)
            assert current.receipt.broker_revision >= receipt.broker_revision
            assert replace(
                current.receipt, broker_revision=receipt.broker_revision,
            ) == receipt
            assert current.status == 'cleanup_required'
            assert env.broker.snapshot()['cleanup_required_count'] == 1
        assert env.broker.snapshot()['active_activity_count'] == 1
        assert env.broker.snapshot()['active_count'] == 1
    finally:
        # Confirm only the logical activity created by this test, with its fence.
        env.broker.confirm_activity_stopped(
            lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            operation_id=receipt.request.operation_id,
            activity_kind='provider_request', activity_id='logical-qa-activity',
            now_ns=env.clock(), reason='fixture-activity-stopped',
        )
        _finish(env, authority, workload)
    current = env.broker.lease_view(receipt.lease_id)
    assert current.receipt.broker_revision >= receipt.broker_revision
    assert replace(
        current.receipt, broker_revision=receipt.broker_revision,
    ) == receipt
    assert current.status in {'released', 'expired', 'revoked'}
    assert env.broker.snapshot()['active_activity_count'] == 0
    assert env.broker.snapshot()['cleanup_required_count'] == 0
    assert env.broker.snapshot()['active_count'] == 0


def test_plain_notification_admits_and_settles_one_larger_retry(env, monkeypatch):
    request = _request()
    env.provider.context_tokens = 8192
    env.provider.model_output_tokens = 128
    env.provider.used = True
    execute_provider = env.provider.execute
    settle = env.broker.settle_provider_quota
    settled = []

    def count_settlements(receipt, **values):
        settled.append((receipt, values['actual_tokens']))
        return settle(receipt, **values)

    def answer(exchange, **kwargs):
        result = execute_provider(exchange, **kwargs)
        if len(env.provider.requests) == 1:
            return replace(result, content='', finish_reason='length', reasoning_tokens=2)
        return result

    monkeypatch.setattr(env.broker, 'settle_provider_quota', count_settlements)
    monkeypatch.setattr(env.provider, 'execute', answer)
    with _context(env, request) as execute:
        result = execute(request, env.binding)
    assert result.content == 'ok' and result.request_id == request.request_id
    assert [r.max_output_tokens for r in env.provider.requests] == [16, 128]
    assert [tokens for _, tokens in settled] == [7, 7]
    first, second = (receipt for receipt, _ in settled)
    assert first.lease_id != second.lease_id
    assert first.request.owner_instance_id == second.request.owner_instance_id == env.capsule.capsule_id
    assert first.request.workload_id == second.request.workload_id
    _terminal(env, request, 'completed')
