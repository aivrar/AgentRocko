"""Source311a (road lines 1 and 2). The brief of a request lives on its root record: the lead gives it as it starts
work and steers it in any words; every worker and reviewer reads it as their step starts; wrapping up starts no more
follow-up work. Time the machine slept is not charged to running work or to its request."""
from types import SimpleNamespace

import pytest

from agent_rocko import harness_settings, task_brief
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.harness_event_store import HarnessEventStore, HarnessExecutionLeaseUnavailable, session_stream_id
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow import catch_all_of
from agent_rocko.orchestration_workflow_runtime import SLEEP_GAP_SECONDS, BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.task_execution_authorization import _follow_up_card, admit_follow_up, grant_expiry
from agent_rocko.workflow_delivery_journal import (BRIEF_HISTORY, MAX_BRIEF_CHANGES, WorkflowContinuationLimits,
                                                   WorkflowDeliveryJournal)
from .test_follow_up_switch import CREATE, REASON, _successor
from .test_model_harness_runtime import _session
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _block_worker, _clear, _stop, _until
from .test_orchestrator_fabric import _ToolExecutor
from .test_workflow_delivery_journal import _enroll
from .test_workflow_task_requirements import create_from_user

HOUR = 3600 * 10**9
T0 = 10**18
CONTROL = 'application_orchestrators_control_workflow'
TIGHT = 'Keep it tight: only the parser. It is done when h/m/s parse and bad input raises ValueError.'
OPEN = 'Be open: take the good ideas and build toward the full tool.'
SAID = 'The brief for this request: '
WRAPPING = 'The request is wrapping up: take no new ideas'


@pytest.fixture(autouse=True)
def _nothing_read_yet(monkeypatch):
    monkeypatch.setattr(task_brief, '_last_stance', None)


def _journal(tmp_path, now):
    return WorkflowDeliveryJournal(HarnessEventStore(tmp_path / 'events.sqlite3'), _session(), clock=lambda: now[0],
                                   limits=WorkflowContinuationLimits())


def _told(request, text):
    return any(text in message.content for message in request.messages if isinstance(message.content, str))


def test_the_brief_lives_on_the_request_and_its_record_cannot_grow(tmp_path):
    now = [T0]
    journal = _journal(tmp_path, now)
    root_id = _enroll(journal)['completion_delivery']['root_id']
    assert 'brief' not in journal.root(root_id)
    journal.set_brief(root_id, text=TIGHT, by='capsule/rocko')
    events = len(journal._events('root', root_id))
    assert journal.set_brief(root_id, text=TIGHT, by='capsule/rocko')['brief']['changes'] == 1  # The same again.
    assert len(journal._events('root', root_id)) == events
    # Wrapping up alone keeps the words; new words alone keep the wrap-up.
    assert journal.set_brief(root_id, wrap_up=True, by='user/local')['brief'] | {'history': None} == {
        'text': TIGHT, 'wrap_up': True, 'changes': 2, 'history': None}
    brief = journal.set_brief(root_id, text=OPEN, by='capsule/rocko')['brief']
    assert (brief['text'], brief['wrap_up'], brief['changes']) == (OPEN, True, 3)
    assert [(row['by'], row['text'], row['wrap_up']) for row in brief['history']] == [
        ('capsule/rocko', TIGHT, False), ('user/local', None, True), ('capsule/rocko', OPEN, True)]
    for value in ({'text': ''}, {'text': 'x' * 2001}, {}, {'wrap_up': 'yes'}, {'text': 7}):
        with pytest.raises(ValueError):
            journal.set_brief(root_id, by='capsule/rocko', **value)
    # The changes are counted and the history shown keeps the last few; the rest of the root still reads whole.
    for number in range(3, MAX_BRIEF_CHANGES):
        now[0] += 1
        journal.set_brief(root_id, text=f'Brief number {number}.', by='capsule/rocko')
    with pytest.raises(ValueError, match='the most a request allows'):
        journal.set_brief(root_id, text='One too many.', by='capsule/rocko')
    root = journal.extend_root(root_id, workflow_id='work', kind='accepted')
    assert root['brief']['changes'] == MAX_BRIEF_CHANGES and len(root['brief']['history']) == BRIEF_HISTORY
    assert root['brief']['text'] == f'Brief number {MAX_BRIEF_CHANGES - 1}.' and root['extensions'] == 1
    # A clash with another writer of the root is tried again; one that stays is the caller's error.
    with journal.store.acquire_execution_lease(journal._stream('root', root_id)[1]):
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            task_brief.change(journal, root_id, wrap_up=True, by='user/local')
    assert task_brief.change(journal, root_id, wrap_up=True, by='user/local')['brief']['wrap_up'] is True


@pytest.mark.parametrize('principal, origin, allowed', [
    ('capsule/rocko', {'kind': 'user_message', 'capsule_id': 'rocko'}, True),
    ('user/local', {'kind': 'user_message', 'capsule_id': 'rocko'}, True),
    ('user/local', {'kind': 'manual_workflow'}, True),
    # A sub-orchestrator, a worker or a reviewer of the request is not its lead.
    ('capsule/sub-orchestrator', {'kind': 'user_message', 'capsule_id': 'rocko'}, False),
    ('capsule/rocko', {'kind': 'manual_workflow'}, False),
])
def test_only_the_lead_of_the_request_or_the_person_changes_its_brief(principal, origin, allowed):
    assert task_brief.may_change({'origin': origin}, principal) is allowed


@pytest.mark.parametrize('saved, text', [
    ({}, 'Take ideas that clearly improve what was asked; leave the rest as next steps.'),
    ({'idea_stance': 'open'}, 'Take good ideas readily and keep building toward the full thing.'),
    ({'idea_stance': 'strict'}, 'Only what was asked. Ideas go on the list of next steps.'),
])
def test_with_no_brief_the_persons_default_stands_in_and_a_brief_leads(tmp_path, monkeypatch, saved, text):
    class Store:
        def __init__(self, root):
            assert root == tmp_path

        def snapshot(self):
            return {'settings': saved}

    monkeypatch.setattr(harness_settings, 'HarnessSettingsStore', Store)
    fabric = SimpleNamespace(workspace_experiments=SimpleNamespace(database_path=tmp_path / 'a' / 'b.sqlite3'))
    assert task_brief.of_root(fabric, {}) == {'text': text, 'wrap_up': False, 'source': 'default'}
    assert task_brief.words(task_brief.of_root(fabric, {})).startswith(
        "The brief for this request (the person's default; no brief was given): " + text)
    assert task_brief.of_root(fabric, {'brief': {'text': TIGHT, 'wrap_up': True}}) == {
        'text': TIGHT, 'wrap_up': True, 'source': 'brief'}
    # A store that can't be read keeps the last value read.
    monkeypatch.setattr(Store, 'snapshot', lambda self: 1 / 0)
    assert task_brief.of_root(fabric, {})['text'] == text
    assert harness_settings.normalize_settings({**harness_settings.defaults(), **saved}).get(
        'idea_stance') == saved.get('idea_stance')
    with pytest.raises(ValueError, match='open, balanced or strict'):
        harness_settings.normalize_settings({**harness_settings.defaults(), 'idea_stance': 'loose'})


def test_a_change_reaches_every_step_not_yet_started_and_a_rewritten_goal_cannot_lose_it(tmp_path):
    """Real rounds: a worker, its reviewer, a repair round. The brief is changed while the first worker runs."""
    scenario = _Scenario(tmp_path)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    create_from_user(scenario, runtime, 'Parse h/m/s; invalid input must raise ValueError.')
    journal = runtime.delivery.journal
    root_id = scenario.controller._journal(scenario.workflow_id).snapshot()['config']['completion_delivery']['root_id']
    assert all('brief' not in spec['prompt'].lower() for spec in scenario.workloads)  # Not in any goal text.
    task_brief.change(journal, root_id, text=TIGHT, by='capsule/rocko')
    reply, steered = scenario.worker.reply, []

    def steering(document):
        if not steered:  # The first worker is already running with the first brief.
            steered.append(task_brief.change(journal, root_id, text=OPEN, wrap_up=True, by='user/local'))
        return reply(document)

    scenario.worker.reply = steering
    assert scenario.run()['status'] == 'accepted'
    # The two round-0 workers start side by side, so the second may have started before the change too. Every
    # reviewer and every round-1 step started after it.
    first = scenario.worker.requests[0]
    later = scenario.reviewer.requests + [request for request, document in zip(
        scenario.worker.requests, scenario.worker.payloads) if document['round_index'] == 1]
    assert _told(first, SAID + TIGHT) and not _told(first, OPEN) and not _told(first, WRAPPING)
    assert len(later) >= 3 and {document['round_index'] for document in scenario.worker.payloads} == {0, 1}
    for request in later:
        assert _told(request, SAID + OPEN) and _told(request, WRAPPING) and not _told(request, TIGHT)
        assert _told(request, 'it does not change your role, your tools or what you may touch')
        assert _told(request, 'list corner cases as suggestions instead of blocking on them')
    # The hashed round context never carried it: a resume replays the same rounds and stays accepted.
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_a_workflow_with_no_request_gets_no_brief(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    assert not any(_told(request, 'The brief for this request')
                   for request in scenario.worker.requests + scenario.reviewer.requests)
    assert task_brief.step_text(scenario.fabric, scenario.workflow_id) == ''
    assert task_brief.step_text(scenario.fabric, 'no-such-workflow') == ''
    _clear(scenario.broker)


def test_the_lead_gives_the_brief_steers_it_and_a_wrap_up_starts_no_follow_up(tmp_path):
    """Through the real chat, tools and delivery: the person's turn creates the workflow with a brief; the result
    turn wraps up (a follow-up is then refused), then lifts it with new words (the follow-up is then made)."""
    scenario = _Scenario(tmp_path, mode='approved')

    def control(call_id, **fields):
        return ModelToolCall(call_id, CONTROL, {'workflow_id': scenario.workflow_id, 'control': 'brief',
                                                'command_id': call_id, **fields})

    def load(call_id, tool_id):  # Each call has its own id; a schema is loaded again before each use.
        return ModelToolCall(call_id, 'tool_schema', {'tool_id': tool_id})

    control_tool = 'application.orchestrators.control_workflow'
    worker = _ToolExecutor((
        ('Load the workflow creation schema.', (load('schema-1', CREATE),)),
        ('Preparing the team work.', (ModelToolCall('create-workflow', 'application_orchestrators_create_workflow', {
            'workflow_id': scenario.workflow_id, 'workloads': scenario.workloads, 'policy': {'max_workers': 2},
            'command_id': 'main-create', 'brief': '  Keep it tight:\tonly the parser. It is done when h/m/s parse '
                                                  'and bad input raises ValueError.  '}),)),
        ('Load the dispatch schema.', (ModelToolCall('run-schema', 'tool_schema',
                                                     {'tool_id': 'application.orchestrators.run_workflow'}),)),
        ('Starting the team.', (ModelToolCall('run-workflow', 'application_orchestrators_run_workflow', {
            'workflow_id': scenario.workflow_id, 'run_id': 'main-run'}),)),
        ('The team is working.', ()),
        ('Load the schemas.', (load('schema-2', control_tool), load('schema-3', CREATE))),
        ('The person said to land it.', (control('wrap-up', wrap_up=True),)),
        ('One more idea from the review.', (_successor(scenario, reason=REASON),)),
        ('Load the schemas again.', (load('schema-4', control_tool), load('schema-5', CREATE))),
        ('They changed their mind.', (control('blank', brief=' 	 '), control('lift', wrap_up=False, brief=OPEN))),
        # The lead replays its first create (same command) after steering: the brief stays as steered.
        ('Now the idea.', (ModelToolCall('create-replay', 'application_orchestrators_create_workflow', {
            'workflow_id': scenario.workflow_id, 'workloads': scenario.workloads, 'policy': {'max_workers': 2},
            'command_id': 'main-create', 'brief': TIGHT}),
            _successor(scenario, reason=REASON, policy={'max_workers': 2}))),
        ('Started the next piece.', ())))
    from .test_recommendations_kept import answers_reminders  # Source312a: the lead never decides here.
    answers_reminders(worker)
    scenario.fabric.harness.runtime.worker = worker
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    scenario.fabric.reconcile_capabilities(registry, refresh_source=False)
    try:
        runtime.start()
        outcome = scenario.fabric.chat(capsule_id='rocko', request_id='main-user-task',
                                       prompt='Have the team do the bounded assignments and review them.')
        assert outcome['status'] == 'completed', outcome
        state = _until(lambda: (state if (state := runtime.delivery.journal.delivery(scenario.workflow_id))
                                and state['state'] in {'delivered', 'failed', 'blocked', 'indeterminate',
                                                       'cancelled'} else None), timeout=90)  # Six lead turns.
        failed = [event.payload for event in scenario.fabric.event_store.read_stream(session_stream_id(
            scenario.fabric._chat_capsule('rocko').session)) if event.event_type == 'model.execution.failed']
        assert state['state'] == 'delivered', (state, len(worker.responses), failed)
        assert worker.responses == [], 'the result turn made every scripted call'
        config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
        assert 'brief' not in config  # On the request's root, not in the workflow's saved config.
        root = runtime.delivery.journal.root(config['completion_delivery']['root_id'])
        # The team's steps read the brief the lead gave, cleaned.
        steps = scenario.worker.requests + scenario.reviewer.requests
        assert steps and all(_told(request, SAID + TIGHT) for request in steps)
        requests = worker.requests
        said = lambda text: [index for index, request in enumerate(requests) if _told(request, text)]  # noqa: E731
        # Wrapped up: the next create is refused in plain words and nothing was made then.
        refused = said('This request is wrapping up, so no new follow-up work starts. Nothing was started')
        assert refused
        # Lifted, with new words: the same idea is now started, under the follow-up rule as before.
        lifted = said(OPEN)
        assert lifted and lifted[0] > refused[0] and not said('brief_ignored')
        made = scenario.controller._journal('successor').snapshot()['config']
        assert made['follow_up'] == {'reason': REASON} and said('"follow_up"')[-1] > lifted[0]
        assert said('brief must say something in words')  # A brief with no words is refused; nothing changed.
        assert (root['brief']['text'], root['brief']['wrap_up'], root['brief']['changes']) == (OPEN, False, 3)
        assert [row['by'] for row in root['brief']['history']] == ['capsule/rocko'] * 3
        # The Full auto result card's follow-up lines say the brief to the lead, where it decides on ideas; while
        # wrapping up they say no follow-up starts instead of how to start one.
        card = _follow_up_card(scenario.fabric, root)
        assert SAID + OPEN in card and 'wrapping up' not in card
        assert card.endswith('give reason (why, in plain words); the person sees it.')  # merge1
        landing = _follow_up_card(
            scenario.fabric, {**root, 'brief': {**root['brief'], 'wrap_up': True}})
        assert 'No follow-up work starts while this request is wrapping up.' in landing and WRAPPING in landing
        assert 'To start follow-up work' not in landing and SAID + OPEN in landing
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def test_wrapping_up_comes_before_the_switch_and_the_reason():
    wrapping = {'brief': {'text': TIGHT, 'wrap_up': True}}
    with pytest.raises(PermissionError, match='wrapping up, so no new follow-up work starts'):
        admit_follow_up(None, REASON, root=wrapping)
    with pytest.raises(PermissionError, match='wrapping up'):
        admit_follow_up(None, None, reason_offered=False, root=wrapping)


def test_time_asleep_moves_a_requests_time_and_its_day_once_per_wake(tmp_path):
    now = [T0]
    journal = _journal(tmp_path, now)
    root_id = _enroll(journal)['completion_delivery']['root_id']
    ends = lambda: (journal.root(root_id)['expires_at_ns'] - T0) / HOUR  # noqa: E731
    assert ends() == 6
    now[0] = T0 + 3 * HOUR  # Asleep from hour 1 to hour 3.
    root = journal.add_sleep(root_id, 2 * HOUR, woke_at_ns=now[0])
    assert (ends(), root['slept_ns'], root['sleeps']) == (8, 2 * HOUR, 1)
    assert journal.add_sleep(root_id, 2 * HOUR, woke_at_ns=now[0])['sleeps'] == 1  # The same wake again.
    assert journal.add_sleep(root_id, HOUR, woke_at_ns=now[0])['sleeps'] == 1 and ends() == 8  # However it's measured.
    # The permission follows: its own six hours plus the sleep, and the day's ceiling moves by the sleep too.
    value = {'expires_at_ns': T0 + 6 * HOUR, 'granted_at_ns': T0}
    assert grant_expiry(value, root) == T0 + 8 * HOUR
    for hours, round_index in ((7, 1), (12, 2), (17, 3), (22, 4), (25, 5)):
        now[0] = T0 + hours * HOUR
        root = journal.extend_root(root_id, workflow_id='work', kind='round', round_index=round_index)
    assert ends() == 26 and root['time_extended'] and grant_expiry(value, root) == T0 + 26 * HOUR
    assert grant_expiry(value, None) == T0 + 6 * HOUR
    # A request that had run out before the sleep began gets nothing back.
    now[0] = T0 + 40 * HOUR
    assert journal.add_sleep(root_id, 3 * HOUR, woke_at_ns=now[0])['sleeps'] == 1
    assert journal.add_sleep(root_id, 20 * HOUR, woke_at_ns=now[0])['sleeps'] == 2  # It was alive at hour 20.
    for value in ((0, T0), (-5, T0), (1.5, T0), (HOUR, None)):
        with pytest.raises(ValueError):
            journal.add_sleep(root_id, value[0], woke_at_ns=value[1])


def test_a_late_dispatcher_pass_is_sleep_and_is_not_charged_to_running_work(tmp_path, monkeypatch):
    """The real runtime with a real workflow held mid-step. The dispatcher's own pass finds the gap."""
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    create_from_user(scenario, runtime, 'Parse h/m/s; invalid input must raise ValueError.')
    entered, release, _calls = _block_worker(monkeypatch, scenario)
    journal = scenario.controller._journal(scenario.workflow_id)
    root_id = journal.snapshot()['config']['completion_delivery']['root_id']
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'sleep-run')
        assert entered.wait(30)
        before, root_before = journal.snapshot(), runtime.delivery.journal.root(root_id)
        assert before['paused_ns'] == 0 and 'slept_ns' not in root_before
        # A pass half a minute late is an ordinary slow pass: nothing is credited.
        runtime._last_pass_ns -= (SLEEP_GAP_SECONDS // 2) * 10**9
        seen = runtime._last_pass_ns
        runtime._wake.set()
        _until(lambda: runtime._last_pass_ns > seen + (SLEEP_GAP_SECONDS // 2) * 10**9)
        assert journal.snapshot()['paused_ns'] == 0
        # Ten minutes late: the machine slept. The workflow's limit and its request's time move by the gap.
        runtime._last_pass_ns -= 600 * 10**9
        runtime._wake.set()
        after = _until(lambda: (state if (state := journal.snapshot())['paused_ns'] else None))
        slept = after['paused_ns']
        assert 600 * 10**9 <= slept < 660 * 10**9 and after['sleeps'] == 1 and after['status'] == 'ready'
        assert catch_all_of(after)['ends_at_ns'] - catch_all_of(before)['ends_at_ns'] == slept
        root = _until(lambda: (state if 'slept_ns' in (state := runtime.delivery.journal.root(root_id)) else None))
        assert root['slept_ns'] == slept and root['expires_at_ns'] - root_before['expires_at_ns'] == slept
        # A pause that is open already covers the time; its resume adds the whole interval. No credit on top.
        journal.control('pause', command_id='sleep-pause')
        opened = journal.snapshot()['paused_since_ns']
        assert opened is not None
        held = journal.credit_sleep(5 * 10**9, woke_at_ns=opened + 6 * 10**9)
        assert (held['sleeps'], held['paused_ns']) == (1, slept)
        journal.control('resume', command_id='sleep-resume')
        resumed = journal.snapshot()['paused_ns']
        assert slept <= resumed < slept + 5 * 10**9
        # The work carries on where it was and finishes.
        release.set()
        assert _until(lambda: runtime.completion(scenario.workflow_id))['status'] == 'accepted'
        assert journal.snapshot()['paused_ns'] == resumed
    finally:
        release.set()
        _stop(runtime)
    _clear(scenario.broker)
