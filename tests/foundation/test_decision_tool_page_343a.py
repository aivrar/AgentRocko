"""Source343a: a tool the host itself tells the lead to call in its result turn is on the lead's page. Through the real
chat, model tool loop, tools and completion delivery, with a scripted lead and a stand-in workflow whose one review
makes one recommendation."""
import json
from dataclasses import replace

import pytest

from agent_rocko import workflow_completion_delivery
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.workflow_revisions import suggestion_id

from .test_follow_up_switch import CREATE
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop, _until
from .test_orchestrator_fabric import _ToolExecutor
from .test_recommendations_kept import OPTIONAL, _told
from .test_chat_tool_preferences import compose
from .test_compact_tool_discovery import catalog
from .test_mediated_tool_execution import _environment, _ScriptedProvider
from .test_ordered_chat_tool_preferences import setup
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.model_provider import ModelMessage, ModelRequest

CONTROL_ID = 'application.orchestrators.control_workflow'
CONTROL = 'application_orchestrators_control_workflow'  # The name the model sees.
CLOSED = 'orchestrator.workflow.suggestions_closed_by_host'
BEFORE_RESULT = 5  # The lead's requests before its result turn: two schema loads, create, run, one answer.
TOOL_POLICY = ('preferred_tool_ids', 'required_tool_ids', 'ordered_tool_preferences', 'context_sized_tool_preferences',
               'completion_tool_page', 'completion_tool_history', 'recent_schema_page_bytes', 'host_asked_tool_ids')


def _load(call_id, tool_id):
    return ModelToolCall(call_id, 'tool_schema', {'tool_id': tool_id})


def _run(tmp_path, result_turn, *, suggestions, hold_closing=False, after=None):
    """One workflow: the lead creates and runs it, then answers its result turn with `result_turn` (a list of scripted
    replies, each a function of the request it answers). `suggestions`: how many reviews make their recommendation,
    0, 1 (review ra only) or 2. Returns the lead, the delivery's state, the decisions, the host log rows and the
    result turn's runs."""
    scenario = _Scenario(tmp_path, mode='approved')
    review = scenario.reviewer.reply

    def reply(document):
        output = json.loads(review(document))
        if suggestions == 0 or (suggestions == 1 and document['assignment']['workload_id'] == 'rb'):
            output['suggested_tasks'] = []
        return json.dumps(output)
    scenario.reviewer.reply = reply
    lead = _ToolExecutor((
        ('Load the workflow creation schema.', (_load('schema-1', CREATE),)),
        ('Preparing the team work.', (ModelToolCall('create-workflow', 'application_orchestrators_create_workflow', {
            'workflow_id': scenario.workflow_id, 'workloads': scenario.workloads, 'policy': {'max_workers': 2},
            'command_id': 'main-create'}),)),
        ('Load the dispatch schema.', (_load('schema-2', 'application.orchestrators.run_workflow'),)),
        ('Starting the team.', (ModelToolCall('run-workflow', 'application_orchestrators_run_workflow', {
            'workflow_id': scenario.workflow_id, 'run_id': 'main-run'}),)),
        ('The team is working.', ()),
        *[None] * len(result_turn)))
    answer, replies = lead.execute, list(result_turn)

    def execute(request, **kwargs):
        if len(lead.requests) >= BEFORE_RESULT:
            lead.responses[0] = replies.pop(0)(request)
        return answer(request, **kwargs)
    lead.execute = execute
    scenario.fabric.harness.runtime.worker = lead
    log = OperationDebugLog(tmp_path / 'delivery-log')
    runtime = BoundedWorkflowRuntime(scenario.controller, operation_log=log)
    if hold_closing:  # As if the host stopped between the turn's end and its closing.
        runtime.delivery._close_undecided = lambda *args, **kwargs: 0
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    scenario.fabric.reconcile_capabilities(registry, refresh_source=False)
    runs = []
    run = MediatedModelToolTurnRunner.run

    def recorded(self, request, **kwargs):
        if self.workflow_completion:
            runs.append((self, request))
        return run(self, request, **kwargs)
    MediatedModelToolTurnRunner.run = recorded
    try:
        runtime.start()
        outcome = scenario.fabric.chat(capsule_id='rocko', request_id='main-user-task',
                                       prompt='Have the team do the bounded assignments and review them.')
        assert outcome['status'] == 'completed', outcome
        state = _until(lambda: (state if (state := runtime.delivery.journal.delivery(scenario.workflow_id))
                                and state['state'] in {'delivered', 'failed', 'blocked', 'indeterminate',
                                                       'cancelled'} else None), timeout=90)
        if after is not None:
            after(scenario, runtime, runs)
        decisions = runtime.delivery.journal.suggestion_decisions(scenario.workflow_id) or []
        rows = [json.loads(line) for line in log.path.read_text(encoding='utf-8').splitlines()] \
            if log.path.exists() else []
    finally:
        MediatedModelToolTurnRunner.run = run
        _stop(runtime)
        _clear(scenario.broker)
    assert lead.responses == [] and replies == [], (state, len(lead.responses))
    return scenario, lead, state, decisions, rows, runs


def _names(request):
    return {tool.name for tool in request.tools}


def _policy(runs):
    runner, request = runs[0]
    return runner._single_event(runner._events(request.request_id), POLICY_EVENT).payload


def test_the_decision_tool_is_shown_and_a_decision_made_with_it_is_recorded(tmp_path):
    """(1) With one recommendation to decide, the decision tool is on the lead's first result-turn page, with no
    schema load and no name in any message. (2) The lead decides with it at once; the decision is recorded, the turn
    ends with no reminder, and there is no host-closed row. A resumed run replays from its saved policy."""
    ids = [suggestion_id({**OPTIONAL, 'workload_ids': ['wa']})]
    decide = {'workflow_id': 'workflow-under-test', 'control': 'decide_suggestions', 'command_id': 'lead-decides',
              'suggestion_decisions': [{'suggestion_id': ids[0], 'disposition': 'leave',
                                        'rationale': 'Outside what was asked.'}]}
    scenario, lead, state, decisions, rows, runs = _run(tmp_path, [
        lambda request: ('Deciding the one recommendation.', (ModelToolCall('decide', CONTROL, decide),)),
        lambda request: ('Done; the one recommendation is rejected.', ())], suggestions=1)
    first = lead.requests[BEFORE_RESULT]
    assert CONTROL in _names(first) and not _told(first, CONTROL), sorted(_names(first))
    assert _policy(runs)['host_asked_tool_ids'] == [CONTROL_ID]
    assert (state['state'], state['reason']) == ('delivered', None), state
    assert [(row['suggestion_id'], row['disposition'], row['rationale']) for row in decisions] == [
        (ids[0], 'leave', 'Outside what was asked.')]
    assert len(lead.requests) == BEFORE_RESULT + 2
    assert not any(_told(request, 'Host check: ') for request in lead.requests)
    assert [row for row in rows if row['event_type'] == CLOSED] == []
    runner, request = runs[0]
    before = list(lead.requests)
    assert runner.run(request).replayed and lead.requests == before


def test_a_lead_that_still_does_not_decide_is_closed_as_today_and_the_row_says_the_tool_was_shown(tmp_path):
    """(3) The decision tool is on every page of the turn; the lead answers three times without it. The host
    reminds it twice, by the tool's exact name, then closes the recommendation as before; the row says the tool was
    shown."""
    scenario, lead, state, decisions, rows, runs = _run(
        tmp_path, [lambda request: ('It is done.', ())] * 3, suggestions=1)
    turn = lead.requests[BEFORE_RESULT:]
    assert len(turn) == 3 and all(CONTROL in _names(request) for request in turn)
    told = [request for request in turn if _told(request, 'Host check: 1 reviewer recommendation(s)')]
    assert len(told) == 2 and all(_told(request, f'one {CONTROL} call with control decide_suggestions')
                                  for request in told)
    assert (state['state'], state['reason']) == ('delivered', 'suggestions_closed_by_host:1'), state
    assert [(row['disposition'], row['rationale']) for row in decisions] == [('leave', 'Rocko gave no decision')]
    closed = [row for row in rows if row['event_type'] == CLOSED]
    assert [row['details'] for row in closed] == [{'detail': '1', 'decision_tool_shown': True}], closed


def test_with_nothing_to_decide_the_page_is_exactly_as_before(tmp_path, monkeypatch):
    """(4) No recommendation: the result turn's pages and policy are the same as when the host asks for no tool at
    all (the check without its ask, which is the code before this change)."""
    pages = {}
    for name in ('now', 'before'):
        if name == 'before':
            monkeypatch.delattr(workflow_completion_delivery._FinishCheck, 'host_asked_tool_ids')
        scenario, lead, state, decisions, rows, runs = _run(
            tmp_path / name, [lambda request: ('The team finished; here is the result.', ())], suggestions=0)
        assert (state['state'], state['reason'], decisions) == ('delivered', None, []), state
        saved = _policy(runs)
        policy = (sorted(saved), {key: saved.get(key) for key in TOOL_POLICY})
        pages[name] = ([[tool.as_dict() for tool in request.tools] for request in lead.requests[BEFORE_RESULT:]],
                       policy)
    assert pages['now'] == pages['before']
    assert 'host_asked_tool_ids' not in pages['now'][1][0]
    assert CONTROL not in {tool['name'] for page in pages['now'][0] for tool in page}


def test_a_tool_the_host_asks_for_is_required_on_a_crowded_small_page(tmp_path):
    """G1: an 8k window and every tool of the catalog promoted: the squeeze that leaves optional tools out leaves the
    decision tool out as promoted, and keeps it once the run's saved policy says the host asked for it."""
    runner, _, base = setup(tmp_path, context=8192)
    crowd = {binding.tool_id for binding in runner.catalog.bindings} - {'tool.schema', 'tool.catalog_page'}
    assert CONTROL_ID in crowd

    def page():
        selected, _, _ = runner._turn_catalog(base, base.messages, set(crowd), context_version=42,
            completion_tool_page=True, preferred_tool_ids=('application.orchestrators.read',))
        return {tool.name for tool in selected}
    squeezed = page()
    assert CONTROL not in squeezed and len(squeezed) <= runner._context_tool_limit(8192)
    runner._host_asked_on_page = frozenset({CONTROL_ID})
    assert CONTROL in page()


class _Delivery:
    """The host's two reads with one recommendation open; the reminder is the delivery's own."""
    _undecided_reminder = workflow_completion_delivery.WorkflowCompletionDelivery._undecided_reminder

    def _undecided_suggestions(self, workflow_id, config):
        return ['Optional extension']


class _OldCheck(workflow_completion_delivery._FinishCheck):
    host_asked_tool_ids = None  # As before this change: the host asked for no tool and the policy saved none.


class _Interrupted(BaseException):
    pass


def _resumed(tmp_path, first, second):
    """One result turn interrupted after its first reminder (before its third model call), then resumed on a new
    runner with the `second` check. Returns the requests sent, the turn-2 request the resumed run rebuilt, and the
    resumed run's saved policy."""
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind('chat', env.binding.route,
                                                                     core_system_prompt='Core'))
    provider = _ScriptedProvider(env.binding.route, [('It is done.', ()), ('It is done.', ()), ('Done.', ())])
    provider.context_tokens = 131072
    registry = catalog(tool_discovery_version_for_binding(env.binding))
    request = ModelRequest('result-turn', (ModelMessage('user', 'The workflow finished.'),), max_output_tokens=4096,
                           stream=False)
    rebuilt = {}

    def runner_with(check, *, interrupt):
        runner = compose(env, provider, registry, lambda: ()).runner
        runner.finish_check = check
        messages, turn_request = runner._context_messages, runner._turn_request

        def context(base, history, sha, turn, promoted, **kwargs):
            if interrupt and turn == 3:
                raise _Interrupted()
            return messages(base, history, sha, turn, promoted, **kwargs)

        def made(base, history, turn, definitions):
            value = turn_request(base, history, turn, definitions)
            rebuilt.setdefault(interrupt, {})[turn] = value
            return value
        runner._context_messages, runner._turn_request = context, made
        return runner
    with pytest.raises(_Interrupted):
        runner_with(first, interrupt=True).run(request)
    assert len(provider.requests) == 2
    runner = runner_with(second, interrupt=False)
    outcome = runner.run(request)
    assert not outcome.replayed and len(provider.requests) == 3
    policy = runner._single_event(runner._events(request.request_id), POLICY_EVENT).payload
    return provider.requests, rebuilt[False][2], policy


OLD_WORDS = 'one control_workflow call with control decide_suggestions, each'
NEW_WORDS = f'one {CONTROL} call with control decide_suggestions, each'


def test_a_run_saved_before_this_change_resumes_with_its_old_words_and_the_same_request(tmp_path):
    """G2: saved with no host-asked tool and an old-worded reminder; resumed on the new check, it rebuilds the saved
    request exactly and finishes, its next reminder in the same old words."""
    delivery = _Delivery()
    sent, rebuilt, policy = _resumed(tmp_path, _OldCheck(delivery, 'wf', {}),
                                     workflow_completion_delivery._FinishCheck(delivery, 'wf', {}))
    assert 'host_asked_tool_ids' not in policy
    assert _told(sent[1], OLD_WORDS) and _told(sent[2], OLD_WORDS)
    assert not any(_told(request, CONTROL) for request in sent)
    assert (rebuilt.messages, rebuilt.tools) == (sent[1].messages, sent[1].tools)


def test_a_new_run_interrupted_after_its_first_reminder_resumes_with_the_new_words_and_the_same_request(tmp_path):
    """G2: saved with the decision tool asked; both reminders name it exactly, it is on every page, and the resumed
    run rebuilds the saved request exactly."""
    delivery = _Delivery()
    sent, rebuilt, policy = _resumed(tmp_path, workflow_completion_delivery._FinishCheck(delivery, 'wf', {}),
                                     workflow_completion_delivery._FinishCheck(delivery, 'wf', {}))
    assert policy['host_asked_tool_ids'] == [CONTROL_ID]
    assert _told(sent[1], NEW_WORDS) and _told(sent[2], NEW_WORDS)
    assert not any(_told(request, OLD_WORDS) for request in sent)
    assert all(CONTROL in _names(request) for request in sent)
    assert (rebuilt.messages, rebuilt.tools) == (sent[1].messages, sent[1].tools)


def test_a_closing_after_a_restart_says_unknown_not_false(tmp_path):
    """G3: the host stops between the turn's end and its closing. The resumed delivery's new check meets the turn
    rebuilt from its record and is never told a page: the row says null. Told pages without the tool: false."""
    found = {}

    def resume(scenario, runtime, runs):
        workflow_id = scenario.workflow_id
        config = scenario.controller._journal(workflow_id).snapshot()['config']
        fresh = workflow_completion_delivery._FinishCheck(runtime.delivery, workflow_id, config)
        runner, request = runs[0]
        runner.finish_check = fresh
        assert runner.run(request).replayed and fresh.shown is None
        found['closed'] = workflow_completion_delivery.WorkflowCompletionDelivery._close_undecided(  # the real one
            runtime.delivery, workflow_id, config, asked=True, shown=fresh.shown)
    scenario, lead, state, decisions, rows, runs = _run(
        tmp_path, [lambda request: ('It is done.', ())] * 3, suggestions=1, hold_closing=True, after=resume)
    assert found['closed'] == 1
    closed = [row for row in rows if row['event_type'] == CLOSED]
    assert [row['details'] for row in closed] == [{'detail': '1', 'decision_tool_shown': None}], closed
    check = workflow_completion_delivery._FinishCheck(_Delivery(), 'wf', {})
    check.tools_seen(('tool.schema',))
    assert check.shown is False
    check.tools_seen((CONTROL_ID,))
    check.tools_seen(())
    assert check.shown is True
