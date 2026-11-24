"""Source309b (auditor item 1 part B): with "Rocko may start follow-up work by itself" switched off, a follow-up
call from a result turn makes nothing and becomes a suggestion. The chat shows it as a card; one press sends an
ordinary message from the person; only the turn that answers that press starts the saved call, once."""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from agent_rocko import task_execution_authorization as tea
from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                               build_application_service_registry)
from agent_rocko.follow_up_suggestions import (FAILED, MAX_PER_TURN, START_CHANGE, START_SUGGESTED_TOOL_ID, STARTED,
                                               SuggestionRefused, _plain, handle_start_suggested, summary)
from agent_rocko.harness_event_store import HarnessEventSpec, MAX_HARNESS_EVENT_PAYLOAD_BYTES, session_stream_id
from agent_rocko.harness_settings import FULL_AUTO_FOLLOW_UPS_ENV, STATUS_ENV
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_orchestrator_fabric import _ToolExecutor
from .test_start_change import ARGS, _Authority, _run
from .test_workflow_completion_delivery import _done

REASON = 'The review asked for a test of the empty-input case.'
CREATE = 'application.orchestrators.create_workflow'
PERSON = ApplicationPrincipal.internal('user', ('orchestrators:chat',))
FIRST = 'Have the team do the bounded assignments and review them.'


@pytest.fixture(autouse=True)
def _switched_off(monkeypatch):
    monkeypatch.setenv(FULL_AUTO_FOLLOW_UPS_ENV, '0')
    monkeypatch.delenv(STATUS_ENV, raising=False)
    monkeypatch.setattr(tea, '_follow_ups_last_read', None)


def _schema(tool_id, call_id):
    return ModelToolCall(call_id, 'tool_schema', {'tool_id': tool_id})


def _start(call_id, card=0):
    return ModelToolCall(call_id, 'application_orchestrators_start_suggested',
                         {'suggestion_id': f'filled-in{card}'})


def _told(request, text):
    return any(text in message.content for message in request.messages)


class _Chat:
    """The real chat, tools and delivery: the person's turn creates and runs a workflow, its result turn follows the
    script given, and later turns answer presses."""

    def __init__(self, tmp_path, result_turn, later=()):
        self.scenario = scenario = _Scenario(tmp_path, mode='approved')
        self.worker = worker = _ToolExecutor((
            ('Load the workflow creation schema.', (_schema(CREATE, 's1'),)),
            ('Preparing the team work.', (self.create(scenario.workflow_id, 'c1'),)),
            ('Load the dispatch schema.', (_schema('application.orchestrators.run_workflow', 's2'),)),
            ('Starting the team.', (ModelToolCall('r1', 'application_orchestrators_run_workflow', {
                'workflow_id': scenario.workflow_id, 'run_id': 'main-run'}),)),
            ('The team is working.', ()),
            ('Load the schema again.', (_schema(CREATE, 's3'),)),
            ('And the start schema.', (_schema(START_SUGGESTED_TOOL_ID, 's4'),)),
            *result_turn(self), *(later := later(self) if callable(later) else later)))
        self.later, self.hooks = len(later), {}
        self.runtime = BoundedWorkflowRuntime(scenario.controller)
        self.registry = build_application_service_registry(build_orchestrator_application_service_bindings(
            scenario.fabric, workflow_runtime=self.runtime))
        scenario.fabric.reconcile_capabilities(self.registry, refresh_source=False)
        self.suggestions = scenario.fabric.follow_up_suggestions
        answer = worker.execute

        def execute(request, **kwargs):
            content, calls = worker.responses[0]
            self.hooks.pop(content, lambda: None)()
            wanted = str(calls[0].arguments.get('suggestion_id')) if calls else ''
            if wanted.startswith('filled-in'):  # The id the host gave the lead, for the card numbered.
                worker.responses[0] = (content, (ModelToolCall(
                    calls[0].call_id, 'application_orchestrators_start_suggested',
                    {'suggestion_id': self.cards()[int(wanted[len('filled-in'):] or 0)]['suggestion_id']}),))
            return answer(request, **kwargs)
        worker.execute = execute
        from .test_recommendations_kept import answers_reminders  # Source312a: the lead never decides here.
        answers_reminders(worker)
        scenario.fabric.harness.runtime.worker = worker
        self.runtime.start()
        first = self.send(request_id='main-user-task', prompt=FIRST)
        assert first.status == 200, first.error_message
        assert _done(self.runtime, scenario.workflow_id)['state'] == 'delivered'
        assert len(worker.responses) == self.later, 'the result turn made its scripted calls'

    def create(self, workflow_id, call_id, **extra):
        return ModelToolCall(call_id, 'application_orchestrators_create_workflow', {
            'workflow_id': workflow_id, 'workloads': self.scenario.workloads, 'policy': {'max_workers': 2},
            'command_id': workflow_id + '-create', **extra})

    def send(self, principal=PERSON, **fields):
        return self.registry.invoke('orchestrators.chat', ApplicationServiceContext('request', principal), {
            'action': 'send', 'capsule_id': 'rocko', 'stream': False, **fields})

    def cards(self):
        turn = self.runtime.delivery.journal.delivery(self.scenario.workflow_id)
        return self.suggestions.rows(turn['request_id'])

    def press(self, row, principal=PERSON, **changed):
        return self.send(principal, **{'request_id': row['press_request_id'], 'prompt': row['press_prompt'],
                                       'follow_up_suggestion': row['suggestion_id'], **changed})

    def made(self, workflow_id='successor'):
        return self.scenario.controller._journal(workflow_id)._read()

    def close(self):
        _stop(self.runtime)
        _clear(self.scenario.broker)


def test_a_switched_off_follow_up_becomes_a_card_the_person_starts_once(tmp_path, monkeypatch):
    chat = _Chat(tmp_path, lambda chat: (
        # The result turn: the follow-up is suggested, and can't be started from here.
        ('Next piece.', (chat.create('successor', 'c2', reason='  ' + REASON + '\n'),)),
        ('Starting it myself.', (_start('x1'),)),
        ('I suggested a test for the empty-input case; press Start it if you want it.', ()),
    ), later=lambda chat: (
        # The turn that answers the press.
        ('Load the schema.', (_schema(START_SUGGESTED_TOOL_ID, 's5'),)),
        ('Load the create schema.', (_schema(CREATE, 's5b'),)),
        ('A piece of my own first.', (chat.create('other', 'c9', reason=REASON),)),
        ('Starting what you pressed.', (_start('x2'),)),
        ('And again.', (_start('x3'),)),
        ('Started.', ()),
    ))
    try:
        worker, journal = chat.worker, chat.runtime.delivery.journal
        # Nothing was made; the lead was told it is a suggestion; the card carries the cleaned reason and a summary.
        assert chat.made() is None
        assert _told(worker.requests[-2], 'Suggested; the person decides. Nothing was started.')
        assert _told(worker.requests[-1], 'runs only in the turn that answers the person')
        row, = chat.cards()
        assert (row['reason'], row['state'], row['mode']) == (REASON, 'open', None)
        assert row['summary'] == 'Workflow successor: 2 worker steps, 2 reviews.'
        assert row['press_prompt'] == 'Start this follow-up: ' + REASON and 'arguments' not in row
        turns = chat.scenario.fabric.transcript(capsule_id='rocko')['turns']
        assert turns[1]['follow_ups'] == [row] and 'follow_ups' not in turns[0]
        # The host's own record of the turn doesn't count the suggested workflow as created.
        assert 'successor' not in turns[1]['assistant']['content']
        # A press that doesn't match its card, a press that isn't the local person's, an expired root.
        assert chat.press(row, prompt='Start something else').status == 409
        remote = ApplicationPrincipal('user', 'http', ('orchestrators:chat',), True, True)
        assert chat.press(row, principal=remote).status != 200
        clock = journal.clock
        monkeypatch.setattr(journal, 'clock', lambda: clock() + 25 * 3600 * 10**9)
        expired = chat.press(row)
        assert expired.status == 409 and expired.error_code == 'orchestrators.chat.follow_up_expired'
        assert chat.cards()[0]['state'] == 'expired'
        monkeypatch.setattr(journal, 'clock', clock)
        assert chat.cards()[0]['state'] == 'open' and chat.made() is None
        # A message sent without the card can't take a press's request id shape, so it can't pose as an attempt.
        shaped = chat.send(request_id=row['press_request_id'][:-1] + '7', prompt=row['press_prompt'])
        assert shaped.status != 200 and 'belong to follow-up presses' in shaped.error_message
        assert len(worker.responses) == 6 and chat.made() is None
        # The press: an ordinary message from the person. Its turn starts the saved call, once.
        seen = []

        def while_the_turn_runs():
            fabric, key = chat.scenario.fabric, ('rocko', row['press_request_id'])
            seen.append(chat.cards()[0]['state'])
            # The same saved events after a restart mid-turn: nothing runs that request any more, and the harness
            # refuses to replay it, so the card is open again for a new attempt.
            with fabric._active_chat_lock:
                live = fabric._active_chat_cancellations.pop(key)
            seen.append((chat.cards()[0]['state'], chat.cards()[0]['press_request_id'][-2:]))
            with fabric._active_chat_lock:
                fabric._active_chat_cancellations[key] = live
        chat.hooks['Starting what you pressed.'] = while_the_turn_runs
        pressed = chat.press(row)
        assert pressed.status == 200, pressed.error_message
        assert worker.responses == [] and seen == ['pressed', ('open', '-2')]
        # A create of the lead's own in that turn, with the same reason, is the person's request: no label.
        assert 'follow_up' not in chat.made('other')['config']
        # And it is never taken for the suggestion's work, whatever it is called.
        value = chat.suggestions.read(row['suggestion_id'])
        assert chat.suggestions.made({**value, 'arguments': {'workflow_id': 'other'}}) is None
        marked = {'reason': REASON, 'suggestion_id': row['suggestion_id']}  # Written by the host as it started it.
        assert chat.made()['config']['follow_up'] == marked
        assert chat.scenario.controller.read('successor')['follow_up'] == marked  # The workflow's view.
        assert _told(worker.requests[-1], '"replayed":true') or _told(worker.requests[-1], '"replayed": true')
        assert chat.cards()[0]['state'] == 'started'
        turns = chat.scenario.fabric.transcript(capsule_id='rocko')['turns']
        assert turns[-1]['user']['content'] == 'Start this follow-up: ' + REASON
        # A second press starts nothing more.
        again = chat.press(row)
        assert again.status == 409 and again.error_code == 'orchestrators.chat.follow_up_started'
        # The records live beside the request's limits, never in the chat's own stream, where events become context.
        stream = session_stream_id(chat.scenario.fabric._chat_capsule('rocko').session)
        assert not [event for event in chat.scenario.fabric.event_store.read_stream(stream)
                    if event.event_type.startswith('chat.follow_up')]
        # A turn that has ended with no suggestion is read once, not on every transcript page.
        reads, events = [], chat.suggestions._events
        monkeypatch.setattr(chat.suggestions, '_events', lambda kind, identity: (reads.append(kind), events(
            kind, identity))[1])
        assert [chat.suggestions.rows('a-turn-with-none', ended=ended) for ended in (False, True, True)] == [[]] * 3
        assert reads == ['follow-ups', 'follow-ups']
        # Whatever the store does, the transcript loads; that turn just shows no card.
        monkeypatch.setattr(chat.suggestions, '_events', lambda *_: 1 / 0)
        turns = chat.scenario.fabric.transcript(capsule_id='rocko')['turns']
        assert len(turns) == 3 and not any('follow_ups' in turn for turn in turns)
    finally:
        chat.close()


def test_a_press_whose_turn_starts_nothing_gives_the_card_back_and_a_turn_holds_four_cards(tmp_path):
    chat = _Chat(tmp_path, lambda chat: (
        *((f'Piece {n}.', (chat.create(f'next-{n}', f'c{n + 1}', reason=f'Reason {n}.'),)) for n in range(1, 6)),
        ('Suggested four; the fifth is in this reply.', ()),
    ), later=(
        ('I will look at it later.', ()),  # The first press: its turn never calls the tool.
        ('Load the schema.', (_schema(START_SUGGESTED_TOOL_ID, 's5'),)),
        ('Starting what you pressed.', (_start('x2'),)),
        ('Started.', ()),
        ('Starting the second.', (_start('x3', card=1),)),  # Its workflow name was taken meanwhile.
        ('It could not start: the name is taken.', ()),
    ))
    try:
        rows = chat.cards()
        assert [row['reason'] for row in rows] == [f'Reason {n}.' for n in range(1, MAX_PER_TURN + 1)]
        assert _told(chat.worker.requests[-1], f'already suggested {MAX_PER_TURN} follow-ups')
        row = rows[0]
        assert chat.press(row).status == 200 and chat.made('next-1') is None
        back = chat.cards()[0]
        assert back['state'] == 'open' and back['press_request_id'] != row['press_request_id']
        stale = chat.press(row)  # The old attempt's id is spent.
        assert stale.status == 409 and chat.made('next-1') is None
        assert chat.press(back).status == 200 and chat.made('next-1') is not None
        assert [card['state'] for card in chat.cards()] == ['started', 'open', 'open', 'open']
        # A saved call that no longer fits is refused as it is, never rewritten: the card says why and can be
        # pressed again.
        by_hand = chat.registry.invoke('orchestrators.manage', ApplicationServiceContext('by-hand', (
            ApplicationPrincipal.internal('user', ('orchestrators:manage', 'orchestrators:read')))), {
                'action': 'create_workflow', 'workflow_id': 'next-2', 'owner_capsule_id': 'rocko',
                'workloads': chat.scenario.workloads, 'policy': {'max_workers': 1}, 'command_id': 'by-hand',
                'notify_owner': False})
        assert by_hand.status == 200, by_hand.error_message
        second = chat.cards()[1]
        assert chat.press(second).status == 200 and chat.worker.responses == []
        assert _told(chat.worker.requests[-1], "Can't start: ")
        after = chat.cards()[1]
        assert after['state'] == 'open' and after['detail'] and after['press_request_id'] != second['press_request_id']
    finally:
        chat.close()


def test_the_press_runs_in_the_mode_of_the_message_that_began_the_work_while_that_permission_stands(tmp_path,
                                                                                                    monkeypatch):
    """A Full auto request with a finished workflow and its result turn reserved (no model runs here): the card
    names the mode, the press's own message gets a new permission with that mode and limit, and a revoked first
    permission ends the card."""
    from .test_workflow_full_auto_context import GOAL, completed
    scenario, runtime, authority, notice = completed(tmp_path, monkeypatch)
    fabric = scenario.fabric
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        fabric, workflow_runtime=runtime))
    suggestions = fabric.follow_up_suggestions
    root_id = scenario.controller._journal(scenario.workflow_id).snapshot()['config']['completion_delivery']['root_id']
    monkeypatch.setattr(suggestions, 'turn', lambda *_: ('rocko', notice.request_id))
    saved = suggestions.suggest('operation', 'workload', root_id=root_id, tool_id=CREATE, reason=REASON, arguments={
        'workflow_id': 'successor', 'workloads': scenario.workloads, 'command_id': 'successor-create'})
    row, = suggestions.rows(notice.request_id)
    assert row['suggestion_id'] == saved['suggestion_id'] and row['mode'] == 'full_auto'
    press = {'action': 'send', 'capsule_id': 'rocko', 'stream': False, 'request_id': row['press_request_id'],
             'prompt': row['press_prompt'], 'follow_up_suggestion': row['suggestion_id']}

    def admitted_only(**kwargs):  # The chat admits the message and prepares its permissions; no model runs.
        session = fabric._chat_capsule(kwargs['capsule_id']).session
        with fabric.event_store.acquire_execution_lease(session_stream_id(session)) as lease:
            kwargs['prepare_task'](lease)
        raise RuntimeError('fixture stops before model dispatch')
    monkeypatch.setattr(fabric, 'chat', admitted_only)
    # A press may not bring options of its own: the server decides the mode.
    assert registry.invoke('orchestrators.chat', ApplicationServiceContext('request', PERSON), {
        **press, 'execution_policy': {'mode': 'full_auto', 'max_effects': 128}}).status != 200
    capsule = fabric._chat_capsule('rocko')
    assert authority._records(capsule, row['press_request_id']) == ()
    # Since the first message, the app restarted with every stop switched to run without asking.
    monkeypatch.setattr(tea, 'FULL_AUTO_SWITCHES_AT_START', frozenset(tea._ALL_SWITCHES))
    registry.invoke('orchestrators.chat', ApplicationServiceContext('request', PERSON), press)
    granted = authority._records(capsule, row['press_request_id'])
    first = authority._records(capsule, 'requirements-user')
    assert granted[0].payload['options'] == first[0].payload['options'] == {'mode': 'full_auto', 'max_effects': 3}
    assert granted[0].event_id != first[0].event_id  # A new permission, bound to the press's own message.
    # The first message recorded no switches, so the press gets none; one it did record and is still on is kept.
    assert first[0].payload.get('switches', []) == [] and granted[0].payload['switches'] == []
    kept = authority.grant(PERSON, capsule_id='rocko', request_id='another-press', prompt='Another.',
                           options={'mode': 'full_auto', 'max_effects': 3}, switches_within=['write_back'])
    assert authority._records(capsule, 'another-press')[0].payload['switches'] == ['write_back'], kept
    assert granted[0].payload['prompt_sha256'] != first[0].payload['prompt_sha256'] and GOAL != row['press_prompt']
    # The press was recorded, but its message never reached the chat (the fixture stopped it): there is no turn to
    # wait for, so the card is open again, for a new attempt.
    back = suggestions.rows(notice.request_id)[0]
    assert back['state'] == 'open' and back['press_request_id'] == row['press_request_id'][:-1] + '2'
    # A press whose turn is waiting for the person's approval is still that attempt's turn: it has left the live
    # table, but it can be resumed, so the card stays pressed. A saved end gives the card back.
    suggestions.reserve_press('rocko', row['suggestion_id'], request_id=back['press_request_id'],
                              prompt=back['press_prompt'])

    def saved(event_type):
        fabric.event_store.append_command(
            command_id='fixture-' + event_type, command={'event': event_type},
            stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
            operation_id=None, correlation_id=back['press_request_id'], events=(HarnessEventSpec(event_type, {}),))
        return suggestions.rows(notice.request_id)[0]
    assert saved('model.execution.started')['state'] == 'open'  # Started, and nothing is running it: cut off.
    assert saved('model.execution.paused')['state'] == 'pressed'
    assert saved('model.execution.completed')['press_request_id'] == row['press_request_id'][:-1] + '3'
    # A turn answers a press only when that attempt was really pressed with its request id. The id's shape alone
    # (another way in might choose its own request ids) is not enough.
    for shaped, answers in ((row['press_request_id'], True), (row['press_request_id'][:-1] + '9', False)):
        monkeypatch.setattr(suggestions, 'turn', lambda *_, shaped=shaped: ('rocko', shaped))
        assert (suggestions.answering('operation', 'workload') is not None) is answers
    monkeypatch.setattr(suggestions, 'turn', lambda *_: ('rocko', notice.request_id))
    # While one turn holds the suggestion's lock to start it, a second can't start or press it.
    with suggestions.lock(row['suggestion_id']):
        for second in (lambda: suggestions.lock(row['suggestion_id']).__enter__(),
                       lambda: suggestions.reserve_press('rocko', row['suggestion_id'],
                                                         request_id='any', prompt='any')):
            with pytest.raises(SuggestionRefused, match='being started right now'):
                second()
    # The first message allowed public research: the press's permission carries that, and nothing wider.
    policy = fabric.task_execution_authority.press_policy
    monkeypatch.setattr(fabric.task_execution_authority, 'press_policy',
                        lambda origin, root=None: {**policy(origin, root), 'allow_public_research': True})
    third = suggestions.rows(notice.request_id)[0]
    sent = registry.invoke('orchestrators.chat', ApplicationServiceContext('request', PERSON), {
        **press, 'request_id': third['press_request_id']})
    assert 'fixture stops' in str(sent.error_message), (sent.status, sent.error_code, sent.error_message, third)
    assert authority._records(capsule, third['press_request_id'])[0].payload['options'] == {
        'mode': 'full_auto', 'max_effects': 3, 'allow_public_research': True}
    assert policy(scenario.controller and runtime.delivery.journal.root(root_id)['origin'])[
        'allow_public_research'] is False
    monkeypatch.setattr(fabric.task_execution_authority, 'press_policy', policy)
    # The first message's permission is revoked: a press no longer goes through.
    authority.revoke(PERSON, capsule_id='rocko', request_id='requirements-user')
    refused = registry.invoke('orchestrators.chat', ApplicationServiceContext('request', PERSON), press)
    assert refused.status == 409 and refused.error_code == 'orchestrators.chat.follow_up_expired'
    assert 'revoked' in refused.error_message


def test_a_start_whose_record_was_lost_is_found_again_not_run_twice(tmp_path, monkeypatch):
    chat = _Chat(tmp_path, lambda chat: (
        ('Next piece.', (chat.create('successor', 'c2', reason=REASON),)),
        ('Suggested.', ()),
    ), later=(
        ('Load the schema.', (_schema(START_SUGGESTED_TOOL_ID, 's5'),)),
        ('Starting what you pressed.', (_start('x2'),)),  # The saved call runs; its record is lost in a crash.
        ('Something went wrong.', ()),
        ('Load the schema.', (_schema(START_SUGGESTED_TOOL_ID, 's6'),)),
        ('Starting what you pressed.', (_start('x3'),)),
        ('Started.', ()),
    ))
    try:
        record, lost = chat.suggestions.record, []

        def crash(suggestion_id, event_type, payload):
            if event_type == STARTED and not lost:
                # The work was made, then the call failed late (as a result too large to return does): the attempt
                # is marked refused although its workflow exists.
                lost.append(payload)
                record(suggestion_id, FAILED, {'attempt': payload['attempt'], 'why': 'the result was too large'})
                raise RuntimeError('the host stopped before the record was saved')
            return record(suggestion_id, event_type, payload)
        monkeypatch.setattr(chat.suggestions, 'record', crash)
        row, = chat.cards()
        assert chat.press(row).status == 200 and lost and chat.made() is not None
        made = chat.made()['revision']
        back, = chat.cards()
        assert back['state'] == 'open' and back['detail'] == 'the result was too large'
        assert chat.press(back).status == 200 and chat.worker.responses == []
        assert _told(chat.worker.requests[-1], '"reconciled":true') or _told(chat.worker.requests[-1],
                                                                             '"reconciled": true')
        assert chat.cards()[0]['state'] == 'started' and chat.made()['revision'] == made
        # A workflow of that name that didn't come from a press on this suggestion is never taken for its work.
        value = chat.suggestions.read(row['suggestion_id'])
        assert chat.suggestions.made(value) == 'successor'
        assert chat.suggestions.made({**value, 'arguments': {'workflow_id': chat.scenario.workflow_id}}) is None
        assert chat.suggestions.made({**value, 'suggestion_id': 'fu-' + '0' * 40}) is None
    finally:
        chat.close()


def test_a_permission_refusal_of_the_saved_call_is_recorded_and_shown():
    recorded, held = [], []

    class Runner:
        def suggestion(self, suggestion_id):
            return {'suggestion_id': suggestion_id, 'reason': REASON, 'state': 'open', 'answering_attempt': 2,
                    'tool_id': START_CHANGE, 'arguments': {'project': 'p'}}

        @contextmanager
        def suggestion_lock(self, suggestion_id):
            held.append(suggestion_id)
            try:
                yield
            finally:
                held.remove(suggestion_id)

        def suggestion_made(self, saved):
            return None

        def suggestion_result(self, suggestion_id, event_type, payload):
            recorded.append((event_type, payload))

        def run(self, name, tool_id, arguments):
            assert held == ['fu-1'], 'the saved call runs under the suggestion\'s own lock'
            raise PermissionError('Copying files in without asking is switched off in Settings.')
    with pytest.raises(SuggestionRefused, match="Can't start: Copying files in without asking is switched off"):
        handle_start_suggested(SimpleNamespace(start_change=Runner()), {'suggestion_id': 'fu-1'})
    assert [event for event, _ in recorded] == ['chat.follow_up.starting', FAILED]
    assert recorded[1][1] == {'attempt': 2, 'why': 'Copying files in without asking is switched off in Settings.'}


def test_start_suggested_is_offered_to_the_chat_owner_from_discovery_116_only():
    from .test_start_change import _registry
    assert START_SUGGESTED_TOOL_ID in _registry([], discovery=116)._entries
    assert START_SUGGESTED_TOOL_ID not in _registry([], discovery=115)._entries
    assert START_SUGGESTED_TOOL_ID not in _registry([], discovery=116, worker=True)._entries  # Never a worker's.
    schema = _registry([], discovery=116)._entries[START_SUGGESTED_TOOL_ID].definition.as_dict()['argument_schema']
    assert set(schema['properties']) == {'suggestion_id'} and schema['additionalProperties'] is False


class _Off(_Authority):
    """The Full auto stand-in in a result turn with the switch off, as the real check answers."""
    def __init__(self, suggestions):
        super().__init__()
        self.fabric = SimpleNamespace(follow_up_suggestions=suggestions)

    def preflight_start_change(self, invocation):
        off = tea.FollowUpsOff('switched off')
        off.follow_up_root_id = 'workflow-root-1'
        raise off


def test_a_switched_off_start_change_is_saved_whole_and_one_too_large_is_refused_plainly(tmp_path, monkeypatch):
    saved = []

    class Suggestions:
        def suggest(self, operation_id, workload_id, **fields):
            saved.append(fields)
            return {'status': 'suggested'}
    calls, arguments = [], {**ARGS, 'reason': REASON}
    _, _, outcome = _run(tmp_path / 'saved', calls, arguments=arguments, discovery=116, authority=_Off(Suggestions()))
    assert outcome.result['status'] == 'suggested' and calls == []
    assert [{**row, 'arguments': _plain(row['arguments'])} for row in saved] == [{
        'root_id': 'workflow-root-1', 'tool_id': START_CHANGE, 'arguments': _plain(arguments), 'reason': REASON}]
    assert summary(START_CHANGE, arguments).startswith('Project wordcount-fix-206 from E:\\scratch-repo: ')
    assert 'Steps: edit, test' in summary(START_CHANGE, arguments)
    # One that can't be saved as a single event: the plain switched-off refusal, and nothing is stored.
    chat = _Chat(tmp_path / 'large', lambda chat: (('Nothing more.', ()),))
    try:
        monkeypatch.setattr(chat.suggestions, 'turn', lambda *_: ('rocko', 'some-result-turn'))
        fields = {'root_id': 'workflow-root-1', 'tool_id': START_CHANGE, 'reason': REASON}
        large = {**arguments, 'instructions': 'x' * MAX_HARNESS_EVENT_PAYLOAD_BYTES}
        assert chat.suggestions.suggest('operation', 'workload', arguments=large, **fields) is None
        assert chat.suggestions.rows('some-result-turn') == []
        assert chat.suggestions.suggest('operation', 'workload', arguments=arguments,
                                        **{**fields, 'tool_id': 'application.workspaces.manage'}) is None
        assert chat.suggestions.suggest('operation', 'workload', arguments=arguments, **fields)['status'] == 'suggested'
    finally:
        chat.close()
