"""Chats keep a guaranteed floor and may use any room nobody is holding. Batch keeps its ceiling and recovery stays hard."""
import pytest

from agent_rocko.resource_authority import ResourceAuthorityState, reserve
from agent_rocko.resource_contracts import ResourceBudget
from agent_rocko.admission_wait import _curable
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_authority import _assert_state_valid
from .test_global_resource_broker import _request as broker_request, _vector as broker_vector
from .test_resource_authority import _request, _vector


def budget():
    return ResourceBudget(total=_vector(cpu_millicores=100, ram_bytes=100, process_slots=100),
        interactive_reserve=_vector(cpu_millicores=20, ram_bytes=20, process_slots=2),
        recovery_reserve=_vector(cpu_millicores=10, ram_bytes=10, process_slots=1))


def take(state, name, kind, cpu):
    decision, after = reserve(state, _request(name, kind, _vector(cpu_millicores=cpu)))
    return decision.admitted, after if decision.admitted else state


def fill(state, kind, cpu, count, prefix='w'):
    for index in range(count):
        admitted, state = take(state, f'{prefix}-{index}', kind, cpu)
        assert admitted
    return state


def test_chats_may_use_everything_but_recovery():
    state = fill(ResourceAuthorityState(budget=budget()), 'interactive', 10, 9)
    assert take(state, 'tenth', 'interactive', 1)[0] is False
    assert take(state, 'recovery', 'recovery', 10)[0] is True


def test_batch_ceiling_is_unchanged_while_chats_stay_inside_their_floor():
    state = fill(ResourceAuthorityState(budget=budget()), 'interactive', 10, 2)
    assert take(state, 'batch-over', 'batch', 71)[0] is False
    assert take(state, 'batch-full', 'batch', 70)[0] is True


def test_batch_gives_way_to_chats_past_their_floor():
    state = fill(ResourceAuthorityState(budget=budget()), 'interactive', 10, 5)
    assert take(state, 'batch-over', 'batch', 41)[0] is False
    assert take(state, 'batch-fits', 'batch', 40)[0] is True


def test_chats_keep_their_floor_when_batch_is_full():
    state = fill(ResourceAuthorityState(budget=budget()), 'batch', 70, 1)
    state = fill(state, 'interactive', 10, 2, 'c')
    assert take(state, 'third', 'interactive', 1)[0] is False


def test_running_batch_is_never_touched():
    state = fill(ResourceAuthorityState(budget=budget()), 'batch', 60, 1)
    state = fill(state, 'interactive', 10, 3, 'c')
    assert take(state, 'fourth', 'interactive', 1)[0] is False
    assert 'w-0' in state.reservations


def test_recovery_does_not_borrow():
    assert take(ResourceAuthorityState(budget=budget()), 'recovery', 'recovery', 11)[0] is False


def test_video_memory_stays_partitioned():
    limits = ResourceBudget(total=_vector(cpu_millicores=100, vram_bytes_by_device={'gpu': 100}),
        interactive_reserve=_vector(cpu_millicores=20, vram_bytes_by_device={'gpu': 10}),
        recovery_reserve=_vector(cpu_millicores=10, vram_bytes_by_device={'gpu': 10}))
    state = ResourceAuthorityState(budget=limits)
    for amount, admitted in ((11, False), (10, True)):
        decision, _ = reserve(state, _request(f'gpu-{amount}', 'interactive', _vector(vram_bytes_by_device={'gpu': amount})))
        assert decision.admitted is admitted


def test_a_state_that_breaks_the_shared_floors_is_refused():
    state = fill(ResourceAuthorityState(budget=budget()), 'interactive', 10, 5)
    _assert_state_valid(state)
    admitted, after = take(state, 'batch-fits', 'batch', 40)
    assert admitted
    _assert_state_valid(after)
    broken = fill(ResourceAuthorityState(budget=budget()), 'batch', 70, 1)
    interactive = fill(ResourceAuthorityState(budget=budget()), 'interactive', 10, 3, 'c')
    with pytest.raises(ValueError, match='protected host capacity'):
        ResourceAuthorityState(budget=budget(), reservations={**broken.reservations, **interactive.reservations})


def broker(tmp_path, guard):
    from .test_global_resource_broker import _budget
    return GlobalResourceBroker(tmp_path / 'broker.sqlite3', _budget(), pressure_guard=guard)


def chat(name):
    return broker_request(name, admission_class='interactive', resources=broker_vector(cpu=100, ram=1_000, processes=1), owner=name)


def test_a_chat_inside_its_floor_never_takes_the_pressure_check(tmp_path):
    seen = []
    host = broker(tmp_path, lambda request: seen.append(request.request_id))
    assert host.admit(chat('one'), now_ns=100).admitted and host.admit(chat('two'), now_ns=100).admitted
    assert seen == []


def test_a_chat_past_its_floor_takes_it_and_keeps_its_class(tmp_path):
    seen = []
    def guard(request):
        seen.append(request.admission_class.name)
        return 'host_pressure_cpu: busy'
    host = broker(tmp_path, guard)
    assert host.admit(chat('one'), now_ns=100).admitted and host.admit(chat('two'), now_ns=100).admitted
    refused = host.admit(chat('three'), now_ns=100)
    assert not refused.admitted and refused.reason.startswith('host_pressure_cpu')
    assert seen == ['batch']
    host.pressure_guard = lambda _request: None
    admitted = host.admit(chat('three'), now_ns=100)
    assert admitted.admitted and admitted.receipt.request.admission_class.name == 'interactive'


@pytest.mark.parametrize('unread', ['host_pressure_unknown: observation=windows_prepare_timeout', 'host_pressure_sampling: busy'])
def test_a_failed_read_does_not_stop_a_chat_or_free_batch(tmp_path, unread):
    host = broker(tmp_path, lambda _request: unread)
    assert host.admit(chat('one'), now_ns=100).admitted and host.admit(chat('two'), now_ns=100).admitted
    assert host.admit(chat('three'), now_ns=100).admitted
    work = broker_request('batch', admission_class='batch', resources=broker_vector(cpu=100, ram=1_000, processes=1))
    assert not host.admit(work, now_ns=100).admitted


def test_recovery_never_takes_the_pressure_check(tmp_path):
    seen = []
    host = broker(tmp_path, lambda request: seen.append(request.request_id))
    resources = broker_vector(cpu=100, ram=1_000, processes=1)
    assert host.admit(broker_request('recovery', admission_class='recovery', resources=resources), now_ns=100).admitted
    assert seen == []


def test_worker_sizing_counts_chats_past_their_floor(tmp_path):
    host = broker(tmp_path, None)
    before = host.batch_room()
    for name in ('one', 'two', 'three'):
        assert host.admit(chat(name), now_ns=100).admitted
    cpu, ram = host.batch_room()
    assert (before[0] - cpu, before[1] - ram) == (100, 1_000)


def test_a_chat_stays_in_line_under_pressure():
    class Host:
        def can_ever_admit(self, _request):
            return True
    assert _curable(Host(), None, 'host_pressure_ram: low') is True
    assert _curable(Host(), None, 'insufficient_resources: cpu') is True
    assert _curable(Host(), None, 'unknown_provider_slot') is False
