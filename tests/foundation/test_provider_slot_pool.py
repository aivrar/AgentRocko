"""Provider admission, restore, assessment, and real SQLite contention cases."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_authority import ResourceAuthorityState, assess, release, reserve
from agent_rocko.resource_contracts import (
    AdmissionClass,
    ReservationRecord,
    ResourceBudget,
    ResourceObservation,
)
from agent_rocko.resource_lease_authority import ResourceLeaseAuthorityState
from agent_rocko.self_build_tests.test_provider_slot_pool import (
    joint_budget as _joint_budget,
    native_budget as _native_budget,
    request as _request,
    vector as _vector,
)


def _admit(state, request_id, admission_class, resources):
    decision, next_state = reserve(state, _request(request_id, admission_class, resources))
    assert decision.admitted, decision.reason
    return next_state


def _denied(state, request_id, admission_class, resources, code='insufficient_resources'):
    decision, next_state = reserve(state, _request(request_id, admission_class, resources))
    assert not decision.admitted
    assert json.loads(decision.reason)['code'] == code
    assert next_state.as_dict() == state.as_dict()


def _assessment(state, observed=None):
    return assess(
        ResourceObservation(
            observation_id='provider-pool-observation',
            observation_time='2020-01-01T00:00:00Z',
            sequence_number=1,
            caller_provenance='unit-test',
            resources_observed=_vector() if observed is None else observed,
        ),
        state.budget,
        state,
        ResourceLeaseAuthorityState(),
    )


def _provider_headroom(assessment, key, provider='grok'):
    return assessment.per_dimension_usage[key].provider_slots_by_provider.get(provider, 0)


@pytest.mark.parametrize('first,second', [('interactive', 'batch'), ('batch', 'interactive')])
def test_grok_exclusion_and_release(first, second):
    state = _admit(
        ResourceAuthorityState(_native_budget()), 'first', first, _vector(providers={'grok': 1})
    )
    _denied(state, 'blocked', second, _vector(providers={'grok': 1}))
    decision, state = release(state, 'first', ResourceLeaseAuthorityState())
    assert decision.admitted
    assert not state.reservations
    state = _admit(state, 'second', second, _vector(providers={'grok': 1}))
    assert set(state.reservations) == {'second'}


def test_batch_cannot_spend_interactive_codex_floor():
    state = ResourceAuthorityState(_native_budget())
    _denied(state, 'too-many', 'batch', _vector(providers={'codex': 2}))
    state = _admit(state, 'batch', 'batch', _vector(providers={'codex': 1}))
    _denied(state, 'extra', 'batch', _vector(providers={'codex': 1}))
    _admit(state, 'chat', 'interactive', _vector(providers={'codex': 1}))


def test_unknown_provider_is_rejected_by_authority():
    _denied(
        ResourceAuthorityState(_native_budget()),
        'unknown', 'interactive', _vector(providers={'unknown-remote': 1}),
        code='unknown_provider_slot',
    )


@pytest.mark.parametrize('occupied,protected', [('interactive', 'recovery'), ('recovery', 'interactive')])
def test_joint_floors_admission_and_assessment(occupied, protected):
    state = _admit(
        ResourceAuthorityState(_joint_budget()), 'occupied', occupied, _vector(providers={'grok': 4})
    )
    state = _admit(state, 'batch', 'batch', _vector(providers={'grok': 4}))
    _denied(state, 'extra', occupied, _vector(providers={'grok': 4}))
    assessment = _assessment(state)
    assert _provider_headroom(assessment, 'headroom') == 4
    assert _provider_headroom(assessment, f'{occupied}_usable_headroom') == 0
    assert _provider_headroom(assessment, 'batch_usable_headroom') == 0
    assert _provider_headroom(assessment, f'{protected}_usable_headroom') == 4
    _admit(state, 'protected', protected, _vector(providers={'grok': 4}))


def _restored_payload(budget, allocations):
    payload = ResourceAuthorityState(budget).as_dict()
    payload['reservations'] = {
        record_id: ReservationRecord(
            record_id=record_id,
            request_id=record_id,
            admission_class=AdmissionClass(admission_class),
            reserved=_vector(providers={'grok': amount}),
        ).as_dict()
        for record_id, admission_class, amount in allocations
    }
    return payload


@pytest.mark.parametrize('occupied', ['interactive', 'recovery'])
def test_restore_rejects_joint_floor_violation(occupied):
    payload = _restored_payload(
        _joint_budget(), [('occupied', occupied, 8), ('batch', 'batch', 4)]
    )
    with pytest.raises(ValueError, match='protected provider capacity'):
        ResourceAuthorityState.from_dict(payload)


def test_restore_rejects_global_provider_overcommit():
    payload = _restored_payload(
        _native_budget(), [('interactive', 'interactive', 1), ('batch', 'batch', 1)]
    )
    with pytest.raises(ValueError, match='total budget'):
        ResourceAuthorityState.from_dict(payload)


def test_valid_old_partition_state_roundtrips():
    state = ResourceAuthorityState(_native_budget())
    state = _admit(state, 'interactive', 'interactive', _vector(providers={'codex': 1}))
    state = _admit(state, 'batch', 'batch', _vector(providers={'codex': 1, 'grok': 1}))
    payload = state.as_dict()
    restored = ResourceAuthorityState.from_dict(payload)
    assert restored.as_dict() == payload
    assert restored.to_json() == state.to_json()


def test_idle_and_observed_provider_headroom():
    state = ResourceAuthorityState(_native_budget())
    idle = _assessment(state)
    for key in ('headroom', 'interactive_usable_headroom', 'batch_usable_headroom'):
        assert _provider_headroom(idle, key) == 1
    for observed_slots in (1, 2):
        observed = _assessment(state, _vector(providers={'grok': observed_slots}))
        for key in (
            'headroom', 'interactive_usable_headroom',
            'batch_usable_headroom', 'recovery_usable_headroom',
        ):
            assert _provider_headroom(observed, key) == 0
        assert not state.reservations
    _admit(state, 'ledger-only', 'interactive', _vector(providers={'grok': 1}))


@pytest.mark.parametrize('occupied', ['interactive', 'batch', 'recovery'])
def test_occupied_provider_has_no_class_headroom(occupied):
    state = _admit(
        ResourceAuthorityState(_native_budget()), 'occupied', occupied, _vector(providers={'grok': 1})
    )
    assessment = _assessment(state)
    for key in (
        'headroom', 'interactive_usable_headroom',
        'batch_usable_headroom', 'recovery_usable_headroom',
    ):
        assert _provider_headroom(assessment, key) == 0


_HOST_FIELDS = (
    'cpu_millicores', 'ram_bytes', 'process_slots',
    'io_read_bytes_per_second', 'io_write_bytes_per_second',
    'network_receive_bytes_per_second', 'network_send_bytes_per_second',
)


def _host_vector(amount, providers=None):
    return _vector(
        providers=providers,
        vram_bytes_by_device={'gpu': amount},
        **{field: amount for field in _HOST_FIELDS},
    )


def _host_budget():
    return ResourceBudget(
        total=_host_vector(100, {'codex': 2, 'grok': 1}),
        interactive_reserve=_host_vector(20, {'codex': 1}),
        recovery_reserve=_host_vector(10),
    )


@pytest.mark.parametrize('field', _HOST_FIELDS + ('vram_bytes_by_device',))
@pytest.mark.parametrize('admission_class,limit', [('interactive', 20), ('recovery', 10), ('batch', 70)])
def test_host_capacity_stops_each_class_at_its_ceiling(field, admission_class, limit):
    state = ResourceAuthorityState(_host_budget())
    if admission_class == 'interactive' and field != 'vram_bytes_by_device':
        limit = 90  # Chats may use what nobody holds, up to the recovery floor. Video memory stays partitioned.
    host = {field: {'gpu': limit} if field == 'vram_bytes_by_device' else limit}
    state = _admit(state, 'full', admission_class, _vector(**host))
    extra = {field: {'gpu': 1} if field == 'vram_bytes_by_device' else 1}
    _denied(state, 'extra', admission_class, _vector(**extra))


def test_assessment_preserves_all_host_figures():
    state = _admit(
        ResourceAuthorityState(_host_budget()), 'interactive', 'interactive', _host_vector(5)
    )
    assessment = _assessment(state, _host_vector(30, {'grok': 1}))
    expected = {
        'observed': 30,
        'committed_reserved': 5,
        'effective': 30,
        'headroom': 70,
        'batch_usable_headroom': 40,
        'interactive_reserve': 20,
        'interactive_usable_headroom': 15,
        'recovery_reserve': 10,
        'recovery_usable_headroom': 10,
    }
    assert set(assessment.per_dimension_usage) == set(expected)
    for key, amount in expected.items():
        actual = assessment.per_dimension_usage[key]
        for field in _HOST_FIELDS:
            assert getattr(actual, field) == amount, (key, field)
        assert dict(actual.vram_bytes_by_device) == {'gpu': amount}


def _global_request(request_id, admission_class, submitted_at_ns=100):
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=request_id,
        operation_id=f'operation-{request_id}',
        workload_id=f'workload-{request_id}',
        workload_kind='model',
        owner_instance_id=f'owner-{request_id}',
        admission_class=AdmissionClass(admission_class),
        requested=_vector(providers={'grok': 1}),
        submitted_at_ns=submitted_at_ns,
        lease_duration_ns=1000,
        priority=100,
        preemptible=True,
        exclusive_workspace_ids=(),
    )


def _release_receipt(broker, receipt, now_ns):
    broker.release(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id,
        now_ns=now_ns,
        reason='provider_pool_test_complete',
    )


def test_independent_sqlite_brokers_serialize_shared_provider(tmp_path):
    path = tmp_path / 'provider-pool.sqlite3'
    budget = _native_budget()
    brokers = [GlobalResourceBroker(path, budget), GlobalResourceBroker(path, budget)]
    budget_hash = brokers[0].snapshot()['budget_sha256']
    barrier = Barrier(2)
    requests = [_global_request('interactive', 'interactive'), _global_request('batch', 'batch')]

    def attempt(index):
        barrier.wait(timeout=10)
        return brokers[index].admit(requests[index], now_ns=100)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(attempt, index) for index in range(2)]
        outcomes = [future.result(timeout=20) for future in futures]

    assert sum(outcome.admitted for outcome in outcomes) == 1
    assert sum(outcome.receipt is not None for outcome in outcomes) == 1
    winner = next(index for index, outcome in enumerate(outcomes) if outcome.admitted)
    loser = 1 - winner
    assert outcomes[loser].receipt is None
    assert outcomes[loser].reason is not None
    for broker in brokers:
        assert broker.snapshot()['active_count'] == 1
        assert broker.snapshot()['budget_sha256'] == budget_hash

    _release_receipt(brokers[winner], outcomes[winner].receipt, 110)
    reopened = GlobalResourceBroker(path, budget)
    snapshot = reopened.snapshot()
    for key in ('active_count', 'cleanup_required_count', 'active_process_count', 'active_activity_count'):
        assert snapshot[key] == 0
    assert snapshot['budget_sha256'] == budget_hash

    other_class = requests[loser].admission_class.name
    next_outcome = reopened.admit(_global_request('after-release', other_class, 110), now_ns=110)
    assert next_outcome.admitted
    assert next_outcome.receipt is not None
    _release_receipt(reopened, next_outcome.receipt, 120)
    final = GlobalResourceBroker(path, budget).snapshot()
    for key in ('active_count', 'cleanup_required_count', 'active_process_count', 'active_activity_count'):
        assert final[key] == 0
    assert final['budget_sha256'] == budget_hash
