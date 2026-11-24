"""A chat turn the broker cannot seat yet waits for a release instead of failing."""
from dataclasses import replace
import threading
import time

import pytest

from agent_rocko import admission_wait
from agent_rocko.admission_wait import admit_when_free
from agent_rocko.global_resource_broker import GlobalResourceBroker, only_provider_short
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelExecutionCancelled, ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_route_selection import select_model_route
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor
from .test_model_harness_runtime import FakeExecutor, _session
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric

EMPTY = ResourceVector(0, 0, 0, 0, 0, {})


def _occupy(fabric, broker, worker):
    request = fabric.harness.runtime.resource_governor.resource_request(worker,
        ModelRequest('occupy', (ModelMessage('user', 'fixture'),), max_output_tokens=16),
        phase='chat', operation_id='occupied', workload_id='occupied', submitted_at_ns=time.time_ns())
    return broker.admit(replace(request, requested=broker.budget.total), now_ns=time.time_ns()).receipt


def _free(broker, held):
    broker.release(lease_id=held.lease_id, fencing_token=held.fencing_token,
        owner_instance_id=held.request.owner_instance_id, operation_id=held.request.operation_id,
        now_ns=time.time_ns(), reason='test_complete')


def _run(call):
    box = {}
    def run():
        try:
            box['result'] = call()
        except BaseException as error:
            box['error'] = error
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


def _until(condition):
    deadline = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


class _Watch:
    def __init__(self):
        self.statuses = []
        self.waiting = threading.Event()

    def __call__(self, event):
        if event.activity and event.activity['activity_id'] == 'resource-admission':
            self.statuses.append(event.activity['status'])
            if event.activity['status'] == 'waiting':
                self.waiting.set()


def test_mediated_chat_waits_and_a_release_seats_it_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(admission_wait, '_RETRY_SECONDS', 600)  # Only the release can wake it.
    worker = _ToolExecutor([('Ready after capacity became available.', ())])
    fabric, broker, effects = _mediated_chat_fabric(tmp_path, worker)
    held = _occupy(fabric, broker, worker)
    watch = _Watch()
    thread, box = _run(lambda: fabric.chat(capsule_id='rocko', request_id='queued-chat',
                                           prompt='Read system health.', on_stream_event=watch))
    assert watch.waiting.wait(30), box
    runtime = fabric.harness.runtime
    _until(lambda: runtime.route_activity(worker.route)['queued_invocation_count'] == 1)
    assert runtime.route_activity(worker.route)['active_invocation_count'] == 0  # A waiter is not running.
    time.sleep(0.4)
    assert thread.is_alive() and worker.requests == [] and broker.snapshot()['active_count'] == 1
    _free(broker, held)
    thread.join(30)
    assert not thread.is_alive() and 'error' not in box, box
    assert len(worker.requests) == 1 and watch.statuses == ['waiting', 'completed'] and effects == []
    assert broker.snapshot()['active_count'] == 0


def test_stop_ends_a_chat_wait_and_nothing_ran(tmp_path):
    worker = _ToolExecutor([('Must not run.', ())])
    fabric, broker, effects = _mediated_chat_fabric(tmp_path, worker)
    held = _occupy(fabric, broker, worker)
    stop, watch = threading.Event(), _Watch()
    thread, box = _run(lambda: fabric.chat(capsule_id='rocko', request_id='stopped-chat',
        prompt='Read system health.', cancellation=stop, on_stream_event=watch))
    assert watch.waiting.wait(30), box
    started = time.monotonic()
    stop.set()
    thread.join(30)
    assert not thread.is_alive() and time.monotonic() - started < 5
    assert isinstance(box.get('error'), ModelExecutionCancelled), box
    assert worker.requests == [] and effects == [] and watch.statuses == ['waiting', 'cancelled']
    assert broker.snapshot()['active_count'] == 1
    operation_id, _, _ = fabric._chat_tool_operation_ids('rocko', 'stopped-chat')
    pending, = fabric._operation_authority(operation_id).snapshot().workloads
    assert pending.state == 'pending' and pending.lease_id is None
    _free(broker, held)


def _lead(tmp_path, outputs):
    total = ResourceVector(1000, 0, 8, 0, 0, {}, provider_slots_by_provider={'lead': 1})
    chat = ResourceVector(100, 0, 1, 0, 0, {}, provider_slots_by_provider={'lead': 1})
    broker = GlobalResourceBroker(tmp_path / 'resources.sqlite3', ResourceBudget(total, chat, EMPTY))
    governor = HarnessResourceGovernor(broker, owner_instance_id='test',
        phase_resources={'chat': chat, 'worker': chat, 'reviewer': chat})
    lead = FakeExecutor('lead', 'lead-model', outputs, port=18001)
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path / 'events.sqlite3'), lead,
                                  artifact_root=tmp_path / 'artifacts', resource_governor=governor)
    return broker, governor, lead, runtime


def test_chat_without_mediation_waits_at_the_second_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(admission_wait, '_RETRY_SECONDS', 600)
    broker, governor, lead, runtime = _lead(tmp_path, ['answered'])
    parent = governor.resource_request(lead, ModelRequest('occupy', (ModelMessage('user', 'fixture'),)),
        phase='chat', operation_id='occupied', workload_id='occupied')
    held = broker.admit(parent, now_ns=parent.submitted_at_ns).receipt
    watch = _Watch()
    thread, box = _run(lambda: runtime.chat(_session(), request_id='gate-two', prompt='hello', on_stream_event=watch))
    assert watch.waiting.wait(30), box
    assert thread.is_alive() and lead.requests == []
    _until(lambda: runtime.route_activity(lead.route)['queued_invocation_count'] == 1)
    row = next(row for row in HarnessBootstrap(runtime, tmp_path).fixed_route_statuses()
               if row['route_ref'] == 'model-route:worker')  # The real status of a route with a waiter.
    assert row['active_invocation_count'] == 0 and row['queued_invocation_count'] == 1 and row['queueing_enabled']
    released_ns = time.time_ns()
    _free(broker, held)
    thread.join(30)
    assert not thread.is_alive() and 'error' not in box, box
    assert len(lead.requests) == 1 and watch.statuses == ['waiting', 'completed']
    admitted = [row for row in broker.events(limit=50) if row['event_type'] == 'admitted'][-1]
    assert admitted['occurred_at_ns'] >= released_ns  # The lease starts after the wait, not before it.


def _fixed_inventory(row):
    ref = row['route_ref']
    return ({'candidate_route_refs': [ref], 'role': 'worker', 'minimum_context_tokens': 1024, 'privacy': 'local_only'},
            [dict(route_ref=ref, provider_id='lead', model='lead-model', privacy='local', supported_roles=['worker'],
                  context_tokens=65536)], [{**row, 'request_context_tokens': 16384}])


def test_a_full_fixed_route_is_a_line_on_its_real_status_and_more_calls_than_declared_break_nothing(tmp_path):
    _, _, lead, runtime = _lead(tmp_path, [])
    bootstrap = HarnessBootstrap(runtime, tmp_path)
    for _ in range(2):  # Declared capacity is 1. Only the broker limits a fixed route.
        runtime._begin_route_activity(lead.route)
    row = next(row for row in bootstrap.fixed_route_statuses() if row['route_ref'] == 'model-route:worker')
    assert row['available_capacity'] == 0 and row['active_invocation_count'] == 2 and row['queueing_enabled'] is True
    criteria, routes, statuses = _fixed_inventory(row)
    chosen = select_model_route(criteria, routes=routes, statuses=statuses)
    assert chosen['selected_route_ref'] == 'model-route:worker' and chosen['selected_waits_in_line'] is True


def test_a_budget_full_route_is_treated_like_a_full_one():
    route = dict(route_ref='r', provider_id='lead', model='m', privacy='local', supported_roles=['worker'],
                 context_tokens=65536)
    status = dict(route_ref='r', published=True, available_capacity=1, active_health=None, request_context_tokens=16384,
                  capacity=1, active_invocation_count=0, queued_invocation_count=2, queueing_enabled=True,
                  status_kind='fixed_harness', state='ready', capacity_state='available',
                  resource_admission={'state': 'blocked', 'effective_available_capacity': 0})
    criteria = {'candidate_route_refs': ['r'], 'role': 'worker', 'minimum_context_tokens': 1024, 'privacy': 'local_only'}
    import agent_rocko.model_route_selection as selection
    original = selection._model_route_statuses
    selection._model_route_statuses = lambda rows: {'r': {'effective_available_capacity': 0}}
    try:
        chosen = select_model_route(criteria, routes=[route], statuses=[status])
        refused = select_model_route(criteria, routes=[route], statuses=[{**status, 'queueing_enabled': False}])
    finally:
        selection._model_route_statuses = original
    assert chosen['selected_waits_in_line'] is True and chosen['candidates'][0]['queued_invocation_count'] == 2
    assert refused['candidates'][0]['reasons'] == ['resource_admission_busy']


def test_a_waiting_chat_goes_before_a_batch_call_for_the_same_provider_only(tmp_path):
    total = ResourceVector(1000, 0, 8, 0, 0, {}, provider_slots_by_provider={'lead': 2, 'other': 1})
    chat = ResourceVector(100, 0, 1, 0, 0, {}, provider_slots_by_provider={'lead': 1})
    worker = ResourceVector(50, 0, 1, 0, 0, {}, provider_slots_by_provider={'lead': 1})
    spare = ResourceVector(50, 0, 1, 0, 0, {}, provider_slots_by_provider={'other': 1})
    broker = GlobalResourceBroker(tmp_path / 'resources.sqlite3', ResourceBudget(total, chat, EMPTY))
    governor = HarnessResourceGovernor(broker, owner_instance_id='test',
        phase_resources={'chat': chat, 'worker': worker, 'reviewer': spare})
    lead = FakeExecutor('lead', 'lead-model', [], port=18001)
    second = FakeExecutor('other', 'other-model', [], port=18002)
    def request(name, phase, executor=lead):
        return governor.resource_request(executor, ModelRequest(name, (ModelMessage('user', 'x'),)),
            phase=phase, operation_id=name, workload_id=name)
    waiting_chat = request('chat', 'chat')
    with broker.interactive_waiter(waiting_chat) as hold:
        hold(True)
        same = request('same-provider', 'worker')
        other = request('other-provider', 'reviewer', second)
        refused = broker.admit(same, now_ns=same.submitted_at_ns)
        assert not refused.admitted and refused.reason.startswith('interactive_first')
        assert broker.admit(other, now_ns=other.submitted_at_ns).admitted
        assert broker.admit(waiting_chat, now_ns=waiting_chat.submitted_at_ns).admitted
    after = replace(request('same-after', 'worker'))
    assert broker.admit(after, now_ns=after.submitted_at_ns).admitted


def _seats(tmp_path, provider_slots):
    """A real broker with room for two chats and a worker, so seats and provider slots can run out separately."""
    total = ResourceVector(250, 0, 16, 0, 0, {}, provider_slots_by_provider={'lead': provider_slots})
    chat = ResourceVector(100, 0, 1, 0, 0, {}, provider_slots_by_provider={'lead': 1})
    worker = ResourceVector(50, 0, 1, 0, 0, {}, provider_slots_by_provider={'lead': 1})
    reserve = ResourceVector(200, 0, 2, 0, 0, {}, provider_slots_by_provider={'lead': 1})
    broker = GlobalResourceBroker(tmp_path / 'resources.sqlite3', ResourceBudget(total, reserve, EMPTY))
    governor = HarnessResourceGovernor(broker, owner_instance_id='test',
        phase_resources={'chat': chat, 'worker': worker, 'reviewer': worker})
    lead = FakeExecutor('lead', 'lead-model', [], port=18001)
    def request(name, phase):
        return governor.resource_request(lead, ModelRequest(name, (ModelMessage('user', 'x'),)),
            phase=phase, operation_id=name, workload_id=name)
    return broker, request


def _seat(broker, request):
    admitted = broker.admit(request, now_ns=request.submitted_at_ns)
    assert admitted.admitted, admitted.reason
    return admitted.receipt


def _waiting_chat(broker, chat, stop):
    watch = _Watch()
    thread, box = _run(lambda: admit_when_free(broker, chat, lambda now_ns: broker.admit(chat, now_ns=now_ns),
        denial=lambda result: None if result.admitted else result.reason, now_ns=chat.submitted_at_ns,
        clock_ns=time.time_ns, cancellation=stop, on_stream_event=watch))
    assert watch.waiting.wait(30)
    return thread, box


def test_a_chat_short_on_a_seat_and_its_provider_leaves_freed_slots_to_workers(tmp_path):
    broker, request = _seats(tmp_path, 3)
    _seat(broker, request('chat-a', 'chat')), _seat(broker, request('chat-b', 'chat'))
    held = _seat(broker, request('worker-a', 'worker'))
    chat = request('chat-c', 'chat')
    refused = broker.admit(chat, now_ns=chat.submitted_at_ns).reason
    assert 'cpu_millicores requested=' in refused and 'provider requested=' in refused
    assert not only_provider_short(refused)
    stop = threading.Event()
    thread, box = _waiting_chat(broker, chat, stop)
    worker = request('worker-b', 'worker')
    assert not broker.admit(worker, now_ns=worker.submitted_at_ns).reason.startswith('interactive_first')
    _free(broker, held)
    _seat(broker, worker)  # The chat still has no seat, so holding this slot for it would help nobody.
    stop.set()
    thread.join(30)
    assert isinstance(box['error'], ModelExecutionCancelled)


def test_a_chat_short_only_on_its_provider_goes_first_on_the_brokers_real_refusal_text(tmp_path):
    broker, request = _seats(tmp_path, 2)
    _seat(broker, request('chat-a', 'chat'))
    held = _seat(broker, request('worker-a', 'worker'))
    chat = request('chat-b', 'chat')
    assert only_provider_short(broker.admit(chat, now_ns=chat.submitted_at_ns).reason)
    thread, box = _waiting_chat(broker, chat, threading.Event())
    worker = request('worker-b', 'worker')
    _until(lambda: broker._yields_to_interactive(worker))
    assert broker.admit(worker, now_ns=worker.submitted_at_ns).reason.startswith('interactive_first')
    _free(broker, held)
    thread.join(30)
    assert box['result'].admitted and not broker._yields_to_interactive(worker)


def test_the_hold_follows_every_refusal_and_ends_with_the_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(admission_wait, '_RETRY_SECONDS', 0)
    broker, request = _seats(tmp_path, 2)
    chat, worker = request('chat', 'chat'), request('worker', 'worker')
    broker.can_ever_admit = lambda request: True
    provider = 'provider requested=1 available=0'
    answers = iter(['insufficient_resources: ' + provider,
                    'insufficient_resources: cpu_millicores requested=100 available=0; ' + provider,
                    'insufficient_resources: ' + provider, None])
    held = []

    def attempt(now_ns):
        held.append(broker._yields_to_interactive(worker))
        return next(answers)
    admit_when_free(broker, chat, attempt, denial=lambda result: result, now_ns=1, clock_ns=time.time_ns,
                    cancellation=threading.Event())
    assert held == [False, True, False, True] and not broker._yields_to_interactive(worker)


def test_a_wait_only_for_host_capacity_holds_nothing_back(tmp_path, monkeypatch):
    monkeypatch.setattr(admission_wait, '_RETRY_SECONDS', 0)
    broker, request = _seats(tmp_path, 2)
    chat, worker = request('chat', 'chat'), request('worker', 'worker')
    broker.can_ever_admit = lambda request: True
    answers, held = iter(['insufficient_resources: cpu_millicores requested=1 available=0', 'more', None]), []

    def attempt(now_ns):
        held.append(broker._yields_to_interactive(worker))
        return next(answers)
    denial = {'more': 'insufficient_resources: cpu_millicores requested=1 available=0'}
    admit_when_free(broker, chat, attempt, denial=lambda result: denial.get(result, result), now_ns=1,
                    clock_ns=time.time_ns, cancellation=threading.Event())
    assert held == [False, False, False]


def test_the_phase_clock_stops_during_a_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(admission_wait, '_RETRY_SECONDS', 0)
    broker = _broker(tmp_path)
    broker.can_ever_admit = lambda request: True
    class Budget:
        held = resumed = 0
        def is_set(self):
            return False
        def hold_clock(self):
            type(self).held += 1
            def resume():
                type(self).resumed += 1
            return resume
    answers = iter(['insufficient_resources: cpu', 'insufficient_resources: cpu', 'admitted'])
    admit_when_free(broker, None, lambda at_ns: next(answers),
                    denial=lambda result: None if result == 'admitted' else result, now_ns=1,
                    clock_ns=time.time_ns, cancellation=Budget())
    assert Budget.held == Budget.resumed == 1


def _broker(tmp_path, *, total_cpu=1000, reserve_cpu=100):
    total = ResourceVector(total_cpu, 0, 8, 0, 0, {})
    return GlobalResourceBroker(tmp_path / 'resources.sqlite3',
        ResourceBudget(total, ResourceVector(reserve_cpu, 0, 8, 0, 0, {}), EMPTY))


def test_never_fits_uses_the_real_class_limit_not_the_host_total(tmp_path):
    floor, kept = ResourceVector(100, 0, 7, 0, 0, {}), ResourceVector(100, 0, 1, 0, 0, {})
    broker = GlobalResourceBroker(tmp_path / 'resources.sqlite3',
        ResourceBudget(ResourceVector(1000, 0, 8, 0, 0, {}), floor, kept))
    governor = HarnessResourceGovernor(broker, owner_instance_id='test', phase_resources={
        'chat': ResourceVector(950, 0, 1, 0, 0, {}), 'worker': ResourceVector(50, 0, 1, 0, 0, {}),
        'reviewer': ResourceVector(50, 0, 1, 0, 0, {})})
    lead = FakeExecutor('lead', 'lead-model', [], port=18001)
    request = governor.resource_request(lead, ModelRequest('big', (ModelMessage('user', 'x'),)),
        phase='chat', operation_id='big', workload_id='big')
    # 950 is under the host's 1000 but over the 900 a chat can reach, since recovery keeps 100.
    assert not broker.can_ever_admit(request)
    stop = threading.Event()
    attempts = []
    def attempt(at_ns):
        attempts.append(at_ns)
        return broker.admit(request, now_ns=at_ns)
    outcome = admit_when_free(broker, request, attempt, denial=lambda r: None if r.admitted else r.reason,
        now_ns=request.submitted_at_ns, clock_ns=time.time_ns, cancellation=stop)
    assert not outcome.admitted and outcome.reason.startswith('insufficient_resources') and len(attempts) == 1


@pytest.mark.parametrize('reason', ['provider_quota_exhausted', 'exclusive_workspace_busy', ''])
def test_only_a_capacity_refusal_waits(tmp_path, reason):
    broker = _broker(tmp_path)
    attempts = []
    def attempt(at_ns):
        attempts.append(at_ns)
        return 'refused'
    assert admit_when_free(broker, None, attempt, denial=lambda result: reason, now_ns=1,
                           clock_ns=time.time_ns, cancellation=threading.Event()) == 'refused'
    assert attempts == [1]


def test_no_way_to_stop_means_no_wait(tmp_path):
    broker = _broker(tmp_path)
    broker.can_ever_admit = lambda request: True
    assert admit_when_free(broker, None, lambda at_ns: 'refused', denial=lambda result: 'insufficient_resources: cpu',
                           now_ns=1, clock_ns=time.time_ns, cancellation=None) == 'refused'


def test_a_release_during_the_refused_attempt_is_not_lost(tmp_path, monkeypatch):
    monkeypatch.setattr(admission_wait, '_RETRY_SECONDS', 600)
    broker = _broker(tmp_path)
    broker.can_ever_admit = lambda request: True
    answers = iter(['refused', 'admitted'])
    def attempt(at_ns):
        answer = next(answers)
        if answer == 'refused':  # Freed after the broker said no, before the waiter sleeps.
            with broker._released:
                broker._release_count += 1
                broker._released.notify_all()
        return answer
    started = time.monotonic()
    assert admit_when_free(broker, None, attempt,
        denial=lambda result: None if result == 'admitted' else 'insufficient_resources: cpu',
        now_ns=1, clock_ns=time.time_ns, cancellation=threading.Event()) == 'admitted'
    assert time.monotonic() - started < 5


def test_a_different_refusal_after_waiting_ends_the_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(admission_wait, '_RETRY_SECONDS', 0)
    broker = _broker(tmp_path)
    broker.can_ever_admit = lambda request: True
    answers = iter(['insufficient_resources: cpu', 'quota', 'never reached'])
    seen = []
    assert admit_when_free(broker, None, lambda at_ns: next(answers), denial=lambda result: result, now_ns=1,
        clock_ns=time.time_ns, cancellation=threading.Event(),
        on_stream_event=lambda event: seen.append(event.activity['status'])) == 'quota'
    assert seen == ['waiting', 'failed']


def test_a_deadline_during_the_wait_is_not_reported_as_a_user_stop(tmp_path):
    broker = _broker(tmp_path)
    broker.can_ever_admit = lambda request: True
    class Deadline:
        reason = 'workflow_deadline'
        def is_set(self):
            return True
    with pytest.raises(ModelProviderError) as caught:
        admit_when_free(broker, None, lambda at_ns: 'refused', denial=lambda result: 'insufficient_resources: cpu',
                        now_ns=1, clock_ns=time.time_ns, cancellation=Deadline())
    assert caught.value.code == 'workflow_timeout'
