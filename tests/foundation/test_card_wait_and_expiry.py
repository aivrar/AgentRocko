"""cardfix1, the server half. (a2) A resumed turn that pauses again ends its stream with the paused outcome, for the
second and third card of one turn, through the real chat handler. The saved pause names its tool and action.
(b) An expired pause leaves one ops row of its own (tool and action, expired, nothing ran) and the saved turn says
which approval expired."""
import time

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric

REQUEST = 'three-cards'
PROMPT = 'Save the three values.'


def _three_card_fabric(tmp_path):
    worker = _ToolExecutor((
        ('Discover exact schema.', (ModelToolCall('schema', 'tool_schema', {'tool_id': 'application.fixture.write'}),)),
        ('', (ModelToolCall('one', 'application_fixture_write', {'payload': {'value': 7}}),)),
        ('', (ModelToolCall('two', 'application_fixture_write', {'payload': {'value': 8}}),)),
        ('', (ModelToolCall('three', 'application_fixture_write', {'payload': {'value': 9}}),)),
        ('All three saved.', ())))
    return _mediated_chat_fabric(tmp_path, worker)


def _stream_send(registry, events):
    context = ApplicationServiceContext(REQUEST, ApplicationPrincipal.internal('user', ('orchestrators:chat',)))
    return registry.stream('orchestrators.chat', context, {
        'action': 'send', 'capsule_id': 'rocko', 'request_id': REQUEST, 'prompt': PROMPT, 'stream': True},
        lambda event: events.append(event) or True)


def _approve(fabric, outcome):
    pending = outcome['pause']['details']['tool']['pending']
    fabric.chat_tool_control(capsule_id='rocko', request_id=REQUEST, action='approve',
        invocation_id=pending['invocation']['invocation_id'],
        expected_invocation_sha256=pending['invocation_sha256'],
        approval_id='approve-' + pending['invocation']['invocation_id'][-12:],
        approved_by='user', expires_at_ns=time.time_ns() + 60_000_000_000)


def test_each_resumed_pause_ends_its_stream_with_the_paused_outcome_and_names_its_tool(tmp_path):
    fabric, broker, calls = _three_card_fabric(tmp_path)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    pauses = []
    for card in range(3):
        events = []
        result = _stream_send(registry, events)
        assert result.status == 200, result.error_message
        outcome = result.result
        # The stream ends at the pause: the outcome is the paused one and its last event says so.
        assert outcome['status'] == 'waiting_approval'
        assert events[-1].data['activity']['status'] == 'waiting'
        assert events[-1].data['activity']['label'] == 'Approval needed'
        # No handler owns the request any more, so the page's activity read no longer lists it.
        assert fabric.chat_activity(capsule_id='rocko')['active_requests'] == []
        turn = fabric.transcript(capsule_id='rocko')['turns'][-1]
        assert turn['status'] == 'waiting_approval'
        assert turn['pause']['pause_id'] == outcome['pause']['pause_id']
        assert turn['pause']['tool_id'] == 'application.fixture.write'
        assert set(turn['pause']) <= {'pause_id', 'reason', 'tool_id', 'action'}
        pauses.append(outcome['pause']['pause_id'])
        assert len(calls) == card
        _approve(fabric, outcome)
    assert len(set(pauses)) == 3
    events = []
    final = _stream_send(registry, events)
    assert final.status == 200 and final.result['status'] == 'completed'
    assert len(calls) == 3 and broker.snapshot()['active_count'] == 0


def test_an_expired_pause_leaves_one_ops_row_and_the_turn_says_which_approval_expired(tmp_path, monkeypatch):
    fabric, broker, calls = _three_card_fabric(tmp_path)
    rows = []
    emit = fabric._emit
    monkeypatch.setattr(fabric, '_emit', lambda **row: (rows.append(row), emit(**row))[1])
    harness_log = fabric.harness.runtime.debug_log
    harness_emit = harness_log.emit
    monkeypatch.setattr(harness_log, 'emit', lambda **row: (rows.append(row), harness_emit(**row))[1])
    first = fabric.chat(capsule_id='rocko', request_id=REQUEST, prompt=PROMPT)
    _approve(fabric, first)
    second = fabric.chat(capsule_id='rocko', request_id=REQUEST, prompt=PROMPT)
    assert second['status'] == 'waiting_approval' and len(calls) == 1
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', REQUEST)
    graph = fabric._operation_authority(operation)
    budget = graph.event_store.read_stream_events_by_type(graph.stream_id, 'mediated_model_turn.budget_started')[0]
    monkeypatch.setattr(time, 'time_ns', lambda: budget.payload['deadline_ns'] + 1)
    rows.clear()
    fabric.chat_activity(capsule_id='rocko')
    expired = [row for row in rows if row['event_type'] == 'orchestrator.chat.approval_expired']
    assert len(expired) == 1
    assert expired[0]['details'] == {'capsule_id': 'rocko', 'request_id': REQUEST,
                                     'tool_id': 'application.fixture.write', 'approval_given': False, 'ran': False}
    assert expired[0]['outcome'] == 'expired'
    harness_rows = [row for row in rows if row['event_type'] == 'harness.chat.approval-expired']
    assert len(harness_rows) == 1 and harness_rows[0]['correlation']['request_id'] == REQUEST
    assert not any(row['event_type'] == 'harness.chat.external-cancelled' for row in rows)
    turn = fabric.transcript(capsule_id='rocko')['turns'][-1]
    assert turn['status'] == 'failed' and turn['failure']['error_code'] == 'task_timeout'
    assert turn['failure']['expired_approval'] == {'tool_id': 'application.fixture.write'}
    assert len(calls) == 1 and broker.snapshot()['active_count'] == 0
    # A second read writes nothing more.
    rows.clear()
    fabric.chat_activity(capsule_id='rocko')
    assert not [row for row in rows if 'expired' in row['event_type']]


def test_an_approval_given_then_the_turn_timing_out_shows_the_ordinary_failure(tmp_path, monkeypatch):
    """Codex 2: the approval was answered, so the turn is not "an approval that expired; nothing ran"."""
    fabric, broker, calls = _three_card_fabric(tmp_path)
    rows = []
    emit = fabric._emit
    monkeypatch.setattr(fabric, '_emit', lambda **row: (rows.append(row), emit(**row))[1])
    first = fabric.chat(capsule_id='rocko', request_id=REQUEST, prompt=PROMPT)
    _approve(fabric, first)
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', REQUEST)
    graph = fabric._operation_authority(operation)
    budget = graph.event_store.read_stream_events_by_type(graph.stream_id, 'mediated_model_turn.budget_started')[0]
    monkeypatch.setattr(time, 'time_ns', lambda: budget.payload['deadline_ns'] + 1)
    try:  # The resume comes too late: the turn's time has run out.
        fabric.chat(capsule_id='rocko', request_id=REQUEST, prompt=PROMPT)
    except Exception:
        pass
    fabric.chat_activity(capsule_id='rocko')
    turn = fabric.transcript(capsule_id='rocko')['turns'][-1]
    assert turn['status'] == 'failed' and turn['failure']['error_code'] == 'task_timeout'
    assert 'expired_approval' not in turn['failure']
    expired = [row for row in rows if row['event_type'] == 'orchestrator.chat.approval_expired']
    assert len(expired) == 1 and expired[0]['details']['approval_given'] is True
    assert expired[0]['details']['ran'] is False
    assert not calls and broker.snapshot()['active_count'] == 0


def test_a_plain_task_timeout_is_not_called_an_expired_approval():
    from types import SimpleNamespace
    from agent_rocko.orchestrator_fabric import OrchestratorFabric

    def event(sequence, event_type, payload=None):
        return SimpleNamespace(sequence=sequence, event_type=event_type, payload=payload or {},
                               correlation_id='r', stream_id='s', occurred_at_ns=sequence)
    pause = {'pause_id': 'p', 'reason': 'exact_tool_approval_required',
             'details': {'tool': {'pending': {'invocation': {'tool_id': 'application.fixture.write',
                                                             'arguments': {'action': 'write', 'path': '/secret'}}}}}}
    timeout = {'error_code': 'task_timeout', 'error_type': 'ModelProviderError'}
    base = [event(1, 'chat.user.message', {'content': 'x'}), event(2, 'model.execution.started'),
            event(3, 'model.execution.paused', pause)]
    expired = OrchestratorFabric._chat_turn(base + [event(4, 'model.execution.failed', timeout)])
    assert expired['failure']['expired_approval'] == {'tool_id': 'application.fixture.write', 'action': 'write'}
    resumed = OrchestratorFabric._chat_turn(base + [event(4, 'model.execution.started'),
                                                    event(5, 'model.execution.failed', timeout)])
    assert 'expired_approval' not in resumed['failure']


import pytest  # noqa: E402


@pytest.mark.parametrize('record,ran', [
    ({'mediated_tool.approval_required'}, False),
    ({'mediated_tool.approval_required', 'mediated_tool.approved', 'mediated_tool.succeeded'}, True),
    ({'mediated_tool.approval_required', 'mediated_tool.approved', 'mediated_tool.failed'}, True),
    ({'mediated_tool.approval_required', 'mediated_tool.indeterminate'}, None),
    (None, None)])
def test_the_expiry_row_says_ran_only_from_the_tool_record_with_that_record_stood_in(tmp_path, monkeypatch, record, ran):
    fabric, broker, calls = _three_card_fabric(tmp_path)
    rows = []
    emit = fabric._emit
    monkeypatch.setattr(fabric, '_emit', lambda **row: (rows.append(row), emit(**row))[1])
    fabric.chat(capsule_id='rocko', request_id=REQUEST, prompt=PROMPT)
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', REQUEST)
    graph = fabric._operation_authority(operation)
    budget = graph.event_store.read_stream_events_by_type(graph.stream_id, 'mediated_model_turn.budget_started')[0]
    monkeypatch.setattr(fabric, '_pause_record', lambda *args: record)
    monkeypatch.setattr(time, 'time_ns', lambda: budget.payload['deadline_ns'] + 1)
    fabric.chat_activity(capsule_id='rocko')
    (row,) = [row for row in rows if row['event_type'] == 'orchestrator.chat.approval_expired']
    assert row['details'].get('ran') is ran and ('ran' in row['details']) is (ran is not None)
    assert row['details']['approval_given'] is (record != {'mediated_tool.approval_required'})
