from __future__ import annotations

from dataclasses import replace
from itertools import count
import time

import pytest

from agent_rocko.durable_operation_graph import (
    DurableOperationGraphAuthority,
    DurableOperationGraphConflict,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    MAX_PROVIDER_QUOTA_WINDOW_NS,
    GlobalProviderQuotaLimit,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_fabric import (
    HarnessNotificationDeferred,
    OrchestratorFabric,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor

from .test_orchestrator_fabric import ROOT, _Executor, _EvidenceReviewerExecutor


PROVIDER = 'resource.test'
TOKENS = 100_000
COST = 200_000
SLOTS = 4
# Start the incrementing fixture clock at the supported quota window midpoint.
WINDOW = MAX_PROVIDER_QUOTA_WINDOW_NS
LEASE = 600_000_000_000


class _NeverExecute(_Executor):
    def __init__(self):
        super().__init__(PROVIDER, 'resource-model', 'unused', 18001)
        self.route = replace(self.route, privacy='remote_allowed')

    def execute(self, request, **kwargs):
        self.requests.append(request)
        raise AssertionError('resource preparation must not dispatch a provider')


def _vector(cpu=100, slots=1):
    return ResourceVector(
        cpu, 10_000_000, 1, 0, 0, {},
        provider_slots_by_provider={PROVIDER: slots},
    )


def _request(size=5, request_id='chat-resource'):
    return ModelRequest(
        request_id, (ModelMessage('user', 'x' * size),),
        max_output_tokens=16, stream=False,
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    real_now_ns = time.time_ns()
    clock_start_ns = (real_now_ns // WINDOW) * WINDOW + WINDOW // 2
    clock_ticks = count(clock_start_ns, 1_000)

    def clock_ns():
        now_ns = next(clock_ticks)
        assert now_ns < clock_start_ns + min(WINDOW // 4, LEASE // 2)
        return now_ns

    monkeypatch.setattr(time, 'time_ns', clock_ns)
    state = tmp_path / 'state'
    capacity = ResourceVector(
        10_000, 1_000_000_000, 100, 0, 0, {},
        provider_slots_by_provider={PROVIDER: SLOTS},
    )
    budget = ResourceBudget(
        capacity, capacity, ResourceVector(0, 0, 0, 0, 0, {}),
    )
    limits = {
        PROVIDER: GlobalProviderQuotaLimit(
            GLOBAL_RESOURCE_SCHEMA_VERSION, PROVIDER, WINDOW, TOKENS, COST,
        ),
    }
    broker = GlobalResourceBroker(
        state / 'resources.sqlite3', budget, provider_quota_limits=limits,
    )
    provider = _NeverExecute()
    governor = HarnessResourceGovernor(
        broker, owner_instance_id='fixture-owner',
        phase_resources={phase: _vector() for phase in ('chat', 'worker', 'reviewer')},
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
    yield fabric, broker, governor, provider, state, budget, limits
    assert provider.requests == []


def _authority(env, request=None):
    fabric = env[0]
    request = _request() if request is None else request
    operation_id, _, _ = fabric._chat_tool_operation_ids('rocko', request.request_id)
    return fabric._operation_authority(operation_id)


def _call(env, request, *, retry=True, additional=0):
    fabric, _, _, provider, *_ = env
    return fabric._chat_resource_workload(
        fabric._chat_capsule('rocko'), 'chat-resource', provider,
        request=request, allow_pending_retry=retry,
        additional_input_bytes=additional,
    )


def _events(authority):
    return tuple(authority.event_store.read_stream(authority.stream_id))


def _projection(env, request):
    fabric, _, governor, provider, *_ = env
    operation_id, workload_id, _ = fabric._chat_tool_operation_ids(
        'rocko', request.request_id,
    )
    return governor.resource_request(
        provider, request, phase='chat', operation_id=operation_id,
        workload_id=workload_id, owner_instance_id='rocko',
        submitted_at_ns=time.time_ns(),
    )


def _hold(env, kind):
    request = replace(
        _projection(env, _request()),
        request_id='resource/chat/blocker', operation_id='blocker-operation',
        workload_id='blocker-workload',
        requested=_vector(slots=SLOTS if kind == 'slots' else 1),
        provider_token_budget_by_provider={PROVIDER: TOKENS if kind == 'tokens' else 1},
        provider_cost_microunits_budget_by_provider={PROVIDER: COST if kind == 'cost' else 1},
    )
    admitted = env[1].admit(request, now_ns=time.time_ns())
    assert admitted.admitted and admitted.receipt is not None
    return admitted.receipt


def _release(broker, receipt):
    broker.settle_provider_quota(
        receipt, provider_id=PROVIDER, actual_tokens=0,
        actual_cost_microunits=0, now_ns=time.time_ns(),
    )
    return broker.release(
        lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id,
        now_ns=time.time_ns(), reason='test_complete',
    )


def _pending(snapshot):
    workload, = snapshot.workloads
    assert workload.state == 'pending'
    assert workload.attempt == 0
    assert workload.lease_id is None
    assert workload.fencing_token is None
    assert workload.failure_reason is None
    assert workload.acceptance_results == ()


def _deferred(env, request, **kwargs):
    with pytest.raises(HarnessNotificationDeferred, match='resource_capacity'):
        _call(env, request, **kwargs)


@pytest.mark.parametrize('pressure', ['tokens', 'cost', 'slots'])
def test_pressure_reprojection_reopen_and_single_admission(env, pressure):
    fabric, broker, _, _, state, budget, limits = env
    held = _hold(env, pressure)
    _deferred(env, _request())
    authority = _authority(env)
    before = authority.snapshot()
    _pending(before)
    # Creation is the only operation event; denial has no admission journal.
    assert [event.event_type for event in _events(authority)] == ['operation_graph.created']
    assert broker.snapshot()['active_count'] == 1
    events = _events(authority)
    _deferred(env, _request())
    assert _events(authority) == events

    larger = _request(4096)
    _deferred(env, larger)
    after = authority.snapshot()
    _pending(after)
    old = before.graph.items[0].request
    new = after.graph.items[0].request
    assert new.provider_token_budget_by_provider == {PROVIDER: 4096 + 16 + 80}
    assert new.provider_cost_microunits_budget_by_provider == {PROVIDER: 2 * (4096 + 16 + 80)}
    assert replace(
        new,
        provider_token_budget_by_provider=old.provider_token_budget_by_provider,
        provider_cost_microunits_budget_by_provider=old.provider_cost_microunits_budget_by_provider,
    ) == old
    assert after.created_at_ns == before.created_at_ns
    assert after.graph.graph_id == before.graph.graph_id
    assert after.graph.revision == before.graph.revision + 1
    assert after.revision == before.revision + 1
    assert len(_events(authority)) == len(events) + 1
    assert broker.snapshot()['active_count'] == 1
    events = _events(authority)
    _deferred(env, larger)
    assert _events(authority) == events

    _release(broker, held)
    _, workload, lease = _call(env, larger)
    assert workload.state == 'running' and workload.attempt == 1
    assert lease.receipt.request == new
    assert broker.snapshot()['active_count'] == 1
    admitted = authority.snapshot()
    events = _events(authority)
    counters = broker.snapshot()
    _, again, borrowed = _call(env, larger)
    assert again == workload
    assert borrowed.receipt == lease.receipt
    assert _events(authority) == events
    for key in ('active_count', 'revision', 'provider_quota_reservation_count'):
        assert broker.snapshot()[key] == counters[key]

    reopened = GlobalResourceBroker(
        state / 'resources.sqlite3', budget, provider_quota_limits=limits,
    )
    recovered = DurableOperationGraphAuthority(
        fabric.event_store, fabric.artifact_store,
        session=fabric._chat_capsule('rocko').session,
        operation_id=admitted.operation_id, resource_broker=reopened,
        agent_graph=fabric.agent_graph,
    )
    assert recovered.snapshot().graph.as_dict() == admitted.graph.as_dict()
    assert recovered.snapshot().workloads == admitted.workloads
    assert reopened.lease_view(lease.receipt.lease_id).receipt == lease.receipt
    _release(reopened, lease.receipt)
    assert broker.snapshot()['active_count'] == 0


def test_pending_phase_vector_is_reprojected(env):
    held = _hold(env, 'slots')
    _deferred(env, _request())
    authority = _authority(env)
    before = authority.snapshot()
    env[2].phase_resources['chat'] = _vector(cpu=200, slots=2)
    _deferred(env, _request())
    after = authority.snapshot()
    old = before.graph.items[0].request
    new = after.graph.items[0].request
    assert new.requested == _vector(cpu=200, slots=2)
    assert replace(new, requested=old.requested) == old
    assert after.graph.revision == before.graph.revision + 1
    _release(env[1], held)
    _, _, lease = _call(env, _request())
    assert lease.receipt.request == new
    _release(env[1], lease.receipt)


@pytest.mark.parametrize('change', ['context', 'output', 'additional', 'resources', 'route'])
def test_existing_lease_rejects_changed_authorization_without_cleanup(env, change):
    authority, workload, lease = _call(env, _request())
    events = _events(authority)
    counters = env[1].snapshot()
    request, additional = _request(), 0
    if change == 'context':
        request = _request(4096)
    elif change == 'output':
        request = replace(request, max_output_tokens=32)
    elif change == 'additional':
        additional = 100
    elif change == 'resources':
        env[2].phase_resources['chat'] = _vector(cpu=200)
    else:
        env[3].route = replace(env[3].route, provider_id='different.provider')
    with pytest.raises(RuntimeError) as error:
        _call(env, request, additional=additional)
    assert not isinstance(error.value, HarnessNotificationDeferred)
    assert _events(authority) == events
    assert authority.snapshot().workloads == (workload,)
    assert env[1].lease_view(lease.receipt.lease_id) == lease
    assert env[1].snapshot()['revision'] == counters['revision']
    _release(env[1], lease.receipt)


@pytest.mark.parametrize('additional', [0, 8192], ids=['plain', 'schema-bytes'])
def test_additional_input_reservation_and_idempotent_borrow(env, additional):
    request = ModelRequest(
        'chat-resource', (ModelMessage('user', '\u00e9'),), max_output_tokens=16,
    )
    authority, workload, lease = _call(env, request, additional=additional)
    ceiling = 2 + 16 + 80 + additional
    assert lease.receipt.request.provider_token_budget_by_provider == {PROVIDER: ceiling}
    assert lease.receipt.request.provider_cost_microunits_budget_by_provider == {PROVIDER: ceiling * 2}
    events = _events(authority)
    _, repeated, borrowed = _call(env, request, additional=additional)
    assert repeated == workload and borrowed.receipt == lease.receipt
    assert _events(authority) == events
    assert env[1].snapshot()['active_count'] == 1
    _release(env[1], lease.receipt)
    assert env[1].snapshot()['active_count'] == 0


@pytest.mark.parametrize(
    'kwargs,error',
    [({'retry': 1}, TypeError), ({'retry': None}, TypeError),
     ({'additional': True}, ValueError), ({'additional': -1}, ValueError),
     ({'additional': 1.0}, ValueError)],
    ids=['retry-int', 'retry-none', 'bytes-bool', 'bytes-negative', 'bytes-float'],
)
def test_typed_arguments_reject_before_creation(env, kwargs, error):
    with pytest.raises(error):
        _call(env, _request(), **kwargs)
    assert _authority(env).snapshot() is None
    assert env[1].snapshot()['active_count'] == 0


@pytest.mark.parametrize('model_request', [None, 'invalid', _request(request_id='wrong')],
                         ids=['missing', 'type', 'identity'])
def test_prepared_request_required_for_new_work(env, model_request):
    with pytest.raises(KeyError if model_request is None else ValueError):
        _call(env, model_request)
    assert _authority(env).snapshot() is None
    assert env[1].snapshot()['active_count'] == 0


def test_pending_requires_current_request_and_legacy_remains_nonresumable(env):
    held = _hold(env, 'slots')
    with pytest.raises(RuntimeError) as error:
        _call(env, _request(), retry=False)
    assert not isinstance(error.value, HarnessNotificationDeferred)
    authority = _authority(env)
    _pending(authority.snapshot())
    events = _events(authority)
    with pytest.raises(ValueError, match='prepared request'):
        _call(env, None)
    assert _events(authority) == events
    _release(env[1], held)
    with pytest.raises(RuntimeError, match='not resumable'):
        _call(env, _request(), retry=False)
    assert _events(authority) == events
    assert env[1].snapshot()['active_count'] == 0
    _, _, lease = _call(env, _request())
    _release(env[1], lease.receipt)


def test_legacy_fresh_admission_and_retained_borrow(env):
    authority, workload, lease = _call(env, _request(), retry=False)
    events = _events(authority)
    _, repeated, borrowed = _call(env, None, retry=False)
    assert repeated == workload and borrowed.receipt == lease.receipt
    assert _events(authority) == events
    _release(env[1], lease.receipt)


def test_released_chat_lease_requires_fresh_review_without_readmitting(env):
    authority, _, lease = _call(env, _request(), retry=False)
    _release(env[1], lease.receipt)
    events = _events(authority)
    with pytest.raises(RuntimeError, match='start it again for a fresh review'):
        _call(env, None, retry=False)
    assert _events(authority) == events
    assert env[1].snapshot()['active_count'] == 0


def test_chat_lease_identity_mismatch_is_distinct_from_inactive(env, monkeypatch):
    authority, _, lease = _call(env, _request(), retry=False)
    events = _events(authority)
    original = env[1].lease_view
    monkeypatch.setattr(env[1], 'lease_view', lambda lease_id: replace(
        original(lease_id), receipt=replace(lease.receipt, fencing_token=lease.receipt.fencing_token + 1)))
    with pytest.raises(RuntimeError, match='resource identity does not match'):
        _call(env, None, retry=False)
    assert _events(authority) == events
    _release(env[1], lease.receipt)


def _create_graph(env, kind):
    fabric = env[0]
    request = _projection(env, _request())
    operation_id, _, graph_id = fabric._chat_tool_operation_ids('rocko', 'chat-resource')
    owner = 'rocko'
    if kind == 'graph':
        graph_id = 'wrong-graph'
    elif kind == 'capsule':
        owner = 'wrong-owner'
    elif kind in ('request', 'operation', 'workload', 'request-owner'):
        field = {'request': 'request_id', 'operation': 'operation_id',
                 'workload': 'workload_id', 'request-owner': 'owner_instance_id'}[kind]
        request = replace(request, **{field: 'wrong-identity'})
    node = GlobalScheduledWork(
        request, (), request.lease_duration_ns,
        ('unexpected-check',) if kind == 'checks' else (),
    )
    if kind == 'duration':
        node = replace(node, estimated_duration_ns=request.lease_duration_ns - 1)
    items = (node,)
    if kind in ('multiple', 'dependencies'):
        other = replace(request, request_id='resource/chat/other', workload_id='other')
        if kind == 'dependencies':
            node = replace(node, dependency_workload_ids=('other',))
        items = (node, GlobalScheduledWork(other, (), other.lease_duration_ns, ()))
    graph = GlobalWorkGraph(GLOBAL_WORK_GRAPH_SCHEMA_VERSION, graph_id, 1, items)
    # Disable only capsule-directory validation when preparing persisted wrong-owner
    # evidence. Graph validation, event storage and subsequent Fabric reads are real.
    authority = DurableOperationGraphAuthority(
        fabric.event_store, fabric.artifact_store,
        session=fabric._chat_capsule('rocko').session,
        operation_id=operation_id, resource_broker=env[1],
    )
    authority.create(graph, owner_capsule_id=owner, created_at_ns=time.time_ns(),
                     command_id='fixture-create')
    return authority


def test_wrong_operation_is_rejected_during_graph_creation(env):
    authority = _authority(env)
    events = _events(authority)
    revision = env[1].snapshot()['revision']
    with pytest.raises(DurableOperationGraphConflict):
        _create_graph(env, 'operation')
    assert authority.snapshot() is None
    assert _events(authority) == events
    assert env[1].snapshot()['revision'] == revision
    assert env[1].snapshot()['active_count'] == 0
    assert env[3].requests == []


@pytest.mark.parametrize('kind', [
    'graph', 'capsule', 'request', 'workload', 'request-owner',
    'multiple', 'dependencies', 'checks', 'duration',
])
def test_persisted_invalid_chat_graph_is_not_capacity_deferral(env, kind):
    authority = _create_graph(env, kind)
    events = _events(authority)
    with pytest.raises(RuntimeError) as error:
        _call(env, _request())
    assert not isinstance(error.value, HarnessNotificationDeferred)
    assert _events(authority) == events
    assert env[1].snapshot()['active_count'] == 0


@pytest.mark.parametrize('kind', ['operation', 'workload'])
def test_terminal_pending_graph_is_never_admitted(env, kind):
    authority = _create_graph(env, 'valid')
    snapshot = authority.snapshot()
    if kind == 'operation':
        authority.change_status(
            'cancelled', expected_operation_revision=snapshot.revision,
            observed_at_ns=time.time_ns(), command_id='fixture-cancel',
        )
    else:
        authority.transition_workload(
            snapshot.workloads[0].workload_id, 'cancelled',
            expected_operation_revision=snapshot.revision,
            expected_workload_attempt=0, observed_at_ns=time.time_ns(),
            command_id='fixture-cancel',
        )
    events = _events(authority)
    with pytest.raises(RuntimeError) as error:
        _call(env, _request())
    assert not isinstance(error.value, HarnessNotificationDeferred)
    assert _events(authority) == events
    assert env[1].snapshot()['active_count'] == 0


@pytest.mark.parametrize('committed', [False, True], ids=['before-commit', 'after-commit'])
def test_running_transition_failure_releases_only_new_exact_lease(env, monkeypatch, committed):
    held = _hold(env, 'unrelated')
    original = DurableOperationGraphAuthority.transition_workload

    class TransitionFailure(RuntimeError):
        pass

    def fail(self, *args, **kwargs):
        if committed:
            original(self, *args, **kwargs)
        raise TransitionFailure('injected running transition failure')

    with monkeypatch.context() as patch:
        patch.setattr(DurableOperationGraphAuthority, 'transition_workload', fail)
        with pytest.raises(TransitionFailure):
            _call(env, _request())
    authority = _authority(env)
    snapshot = authority.snapshot()
    workload, = snapshot.workloads
    assert workload.state == ('running' if committed else 'admitted')
    assert workload.attempt == 1
    assert workload.lease_id is not None and workload.fencing_token is not None
    released = env[1].lease_view(workload.lease_id)
    assert released.status == 'released'
    assert released.terminal_reason == 'mediated_chat_setup_failed'
    assert released.receipt.fencing_token == workload.fencing_token
    assert released.receipt.request == snapshot.graph.items[0].request
    assert released.receipt.request.operation_id == snapshot.operation_id
    assert released.receipt.request.owner_instance_id == 'rocko'
    assert env[1].lease_view(held.lease_id).status == 'active'
    assert env[1].snapshot()['active_count'] == 1
    events = _events(authority)
    revision = env[1].snapshot()['revision']
    with pytest.raises(RuntimeError) as error:
        _call(env, _request())
    assert not isinstance(error.value, HarnessNotificationDeferred)
    assert _events(authority) == events
    assert env[1].snapshot()['revision'] == revision
    _release(env[1], held)


@pytest.mark.parametrize('state', ['failed', 'completed'])
def test_admitted_terminal_workload_never_retries_or_releases_owner_lease(env, state):
    authority, workload, lease = _call(env, _request())
    path = ('verifying', 'reviewing', 'completed') if state == 'completed' else ('failed',)
    for next_state in path:
        snapshot = authority.snapshot()
        authority.transition_workload(
            workload.workload_id, next_state,
            expected_operation_revision=snapshot.revision,
            expected_workload_attempt=1, observed_at_ns=time.time_ns(),
            command_id='fixture-' + next_state,
            failure_reason='fixture failure' if next_state == 'failed' else None,
        )
    events = _events(authority)
    revision = env[1].snapshot()['revision']
    with pytest.raises(RuntimeError) as error:
        _call(env, _request())
    assert not isinstance(error.value, HarnessNotificationDeferred)
    assert _events(authority) == events
    assert env[1].snapshot()['revision'] == revision
    assert env[1].lease_view(lease.receipt.lease_id) == lease
    _release(env[1], lease.receipt)
