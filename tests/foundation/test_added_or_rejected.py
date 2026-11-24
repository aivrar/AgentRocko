"""Source314a (road line 1's proofs, baby step 3: TRIAL16's four faults).
A: the generate step's words say the command itself creates each keep path. B: a CLI route with no reasoning level
set sends medium. C: a reviewer's recommendation ends added (with work the host checked) or rejected. D: the list of
a job's recommendations is saved under that job's own result turn."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko import workflow_campaign_tools as tools
from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                               build_application_service_registry)
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from agent_rocko.workflow_completion_delivery import _outcome

from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_task_execution_authorization import PROMPT, grant
from .test_workflow_completion_delivery import _done
from .test_workflow_task_requirements import create_from_user

REASON = 'The review asked for a test of the empty-input case.'


# ---- A ------------------------------------------------------------------------------------------------------------
def test_the_generate_words_say_the_command_writes_the_file_from_generation_118():
    from agent_rocko.mediated_application_services import _typed_request
    from agent_rocko.start_change import (GENERATE_DESCRIPTION, GENERATE_DESCRIPTION_V2, START_CHANGE_SCHEMA_V8,
                                          START_CHANGE_SCHEMA_V9, workflow_generate_schema)
    truth = 'The command itself must create each keep_paths file in the copy'
    assert truth in GENERATE_DESCRIPTION_V2 and 'What the command prints is not saved' in GENERATE_DESCRIPTION_V2
    assert 'exits 0 without creating a keep path' in GENERATE_DESCRIPTION_V2
    assert 'blocks the workflow before review' in GENERATE_DESCRIPTION_V2
    assert "from that command's output" in GENERATE_DESCRIPTION and truth not in GENERATE_DESCRIPTION
    assert START_CHANGE_SCHEMA_V9['properties']['generate']['description'].startswith(GENERATE_DESCRIPTION_V2)
    assert START_CHANGE_SCHEMA_V8['properties']['generate']['description'].startswith(GENERATE_DESCRIPTION)
    # Only the description differs between the two schemas.
    old, new = json.loads(json.dumps(START_CHANGE_SCHEMA_V8)), json.loads(json.dumps(START_CHANGE_SCHEMA_V9))
    old['properties']['generate'].pop('description'), new['properties']['generate'].pop('description')
    assert old == new
    # create_workflow carries the words itself from 118; before, it pointed at start_change.
    command = {'type': 'object', 'properties': {'runtime': {'type': 'string'}}}
    assert workflow_generate_schema(command)['description'] == 'Optional; as start_change generate.'
    assert workflow_generate_schema(command, truthful=True)['description'] == GENERATE_DESCRIPTION_V2
    create = 'application.orchestrators.create_workflow'
    items = lambda version: _typed_request(create, discovery_version=version)[  # noqa: E731
        'schema']['properties']['workloads']['items']['properties']
    assert items(118)['generate']['description'] == GENERATE_DESCRIPTION_V2
    assert items(117)['generate']['description'] == 'Optional; as start_change generate.'


def test_the_refusal_for_a_keep_path_not_written_says_what_to_do_and_the_host_still_knows_it():
    import inspect
    from agent_rocko import workspace_run_command, workflow_test_stage
    source = inspect.getsource(workspace_run_command)
    assert 'the generate step did not write {path}; it must write every keep path. What the command "' in source
    assert 'prints is not saved: have the command itself create the file in the copy' in source
    # The host tells this failure from an editor's by the start of the sentence, which is unchanged.
    assert 'the generate step did not write ' in inspect.getsource(workflow_test_stage)


# ---- B ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('configured,sent', [(None, 'medium'), ('high', 'high'), ('low', 'low')])
def test_a_cli_route_with_no_level_sends_medium_and_a_set_level_wins(tmp_path, configured, sent):
    from agent_rocko.native_cli_provider import (DEFAULT_CLI_REASONING, CodexCliModelAdapter, GrokCliModelAdapter,
                                                 sent_reasoning)
    assert DEFAULT_CLI_REASONING == 'medium' and sent_reasoning(configured) == sent
    import sys
    where = {'executable': sys.executable, 'workspace_root': tmp_path, 'scratch_root': tmp_path}
    codex = CodexCliModelAdapter(reasoning_effort=configured, **where)
    grok = GrokCliModelAdapter(reasoning_effort=configured, **where)
    assert (codex.reasoning_effort, codex.effort_sent) == (sent, sent)
    assert (grok._reasoning_effort, grok.effort_sent) == (sent, sent)
    # The page's label and an own-tools job both read these attributes, so both show and send the same level.
    from agent_rocko.chat_activity import model_activity_identity
    for adapter in (codex, grok):
        shown = model_activity_identity(adapter)
        assert (shown['reasoning_effort'], shown['reasoning_source']) == (sent, 'configured')


def test_claudes_route_takes_its_default_from_the_same_place():
    import inspect
    from agent_rocko import claude_sdk_provider, gateway_cli_routes
    signature = inspect.signature(claude_sdk_provider.ClaudeSdkModelAdapter.__init__)
    assert signature.parameters['reasoning_effort'].default == 'medium'
    assert 'reasoning_effort=sent_reasoning(effort)' in inspect.getsource(gateway_cli_routes)
    assert 'effort or "medium"' not in inspect.getsource(gateway_cli_routes)


# ---- C: the choices -----------------------------------------------------------------------------------------------
def test_from_generation_118_the_lead_is_offered_added_or_rejected_only():
    from agent_rocko.mediated_application_services import _typed_request
    control = 'application.orchestrators.control_workflow'
    new, old = (_typed_request(control, discovery_version=version) for version in (118, 117))
    row = new['schema']['properties']['suggestion_decisions']['items']
    assert row['properties']['disposition']['enum'] == ['take', 'leave'] and 'work' in row['properties']
    assert row['required'] == ['suggestion_id', 'disposition', 'rationale']
    assert 'take = added' in new['description'] and 'leave = rejected' in new['description']
    assert 'follow_up' not in json.dumps(new['schema']['properties']['suggestion_decisions'])
    assert 'follow_up' not in new['description'].split('When a workflow that is not a campaign')[1]
    older = old['schema']['properties']['suggestion_decisions']['items']
    assert older['properties']['disposition']['enum'] == ['take', 'follow_up', 'leave']
    assert 'work' not in older['properties'] and 'follow_up (worth doing later)' in old['description']
    assert 'decide_suggestions' in new['schema']['properties']['control']['enum']


def _tasks():
    return [{'title': 'Add a retry', 'workload_ids': ['wa']}, {'title': 'Cache the parse', 'workload_ids': ['wb']}]


def _ids():
    from agent_rocko.workflow_revisions import suggestion_id
    return [suggestion_id(task) for task in _tasks()]


def test_added_needs_work_and_follow_up_is_refused_for_a_new_decision():
    first, second = _ids()
    checked = []

    def work(named):
        checked.append(named)
        return {'work': named, 'work_kind': 'job'}

    leave = {'suggestion_id': second, 'disposition': 'leave', 'rationale': 'Outside the request.'}
    with pytest.raises(ValueError, match='follow_up is no longer a choice.*Nothing was recorded.*leave, with the reason'):
        tools.validate_suggestion_decisions(
            [{'suggestion_id': first, 'disposition': 'follow_up', 'rationale': 'Later.'}, leave], _tasks(), work=work)
    with pytest.raises(ValueError, match='take means added.*only with work that does it.*start_change or create_workflow'):
        tools.validate_suggestion_decisions(
            [{'suggestion_id': first, 'disposition': 'take', 'rationale': 'Needed.'}, leave], _tasks(), work=work)
    with pytest.raises(ValueError, match='disposition must be take or leave'):
        tools.validate_suggestion_decisions(
            [{'suggestion_id': first, 'disposition': 'later', 'rationale': 'x'}, leave], _tasks(), work=work)
    with pytest.raises(ValueError, match='work is the id'):
        tools.validate_suggestion_decisions(
            [{'suggestion_id': first, 'disposition': 'take', 'rationale': 'x', 'work': 'j' * 129}, leave], _tasks(),
            work=work)
    with pytest.raises(ValueError, match='and work with take'):
        tools.validate_suggestion_decisions(
            [{'suggestion_id': first, 'disposition': 'take', 'rationale': 'x', 'job': 'next'}, leave], _tasks(),
            work=work)
    assert checked == []  # Nothing is looked up for a call that is refused for its shape.
    rows = tools.validate_suggestion_decisions(
        [{**leave, 'work': 'ignored-beside-leave'},
         {'suggestion_id': first, 'disposition': 'take', 'rationale': 'Needed.', 'work': 'next-job'}], _tasks(),
        work=work)
    assert checked == ['next-job']
    assert rows == [
        {'suggestion_id': first, 'title': 'Add a retry', 'disposition': 'take', 'rationale': 'Needed.',
         'work': 'next-job', 'work_kind': 'job'},
        {'suggestion_id': second, 'title': 'Cache the parse', 'disposition': 'leave',
         'rationale': 'Outside the request.'}]


def test_decisions_already_saved_are_read_with_every_word_they_can_hold_and_nothing_is_checked_again():
    first, second = _ids()
    asked = [{'suggestion_id': first, 'disposition': 'follow_up', 'rationale': 'Later.'},
             {'suggestion_id': second, 'disposition': 'take', 'rationale': 'Now.'}]
    rows = tools.validate_suggestion_decisions(asked, _tasks())
    assert [(row['disposition'], row['rationale'], 'work' in row) for row in rows] == [
        ('follow_up', 'Later.', False), ('take', 'Now.', False)]
    again = tools.validate_suggestion_decisions([{**asked[1], 'work': 'next-job'}, asked[0]], _tasks())
    assert again[1] == {'suggestion_id': second, 'title': 'Cache the parse', 'disposition': 'take',
                        'rationale': 'Now.', 'work': 'next-job'}


def test_the_work_a_take_names_is_another_job_of_the_request_made_after_this_one_or_this_turns_card():
    root = {'root_id': 'root-1', 'turns': {'job-2': 'result-turn-2'},
            'workflows': {'job-1': {}, 'job-2': {}, 'job-3': {}, 'round-child': {'parent': {}}}}

    def check(named, *, root=root, card=None, made=True, started=True, of='job-2'):
        return tools.added_work(named, of, root=root, card=card, made=made, started=started)

    assert check('job-3') == {'work': 'job-3', 'work_kind': 'job'}
    for named, extra in (('job-1', {}),            # made before this job finished: it can't be work for it
                         ('job-2', {}),            # itself
                         ('round-child', {}),      # a round's own child workflow is the asked work
                         ('elsewhere', {}),        # exists, but belongs to another request
                         ('job-3', {'made': False})):
        with pytest.raises(ValueError, match='is not a job or a saved suggestion made for this request after job-2 '
                                             'finished. Nothing was recorded. Either start the work now'):
            check(named, **extra)
    # Made but never asked to run: nothing is being done yet, so it is not "added". The refusal says what to do.
    for owner in (root, None):
        with pytest.raises(ValueError, match="work names 'job-3', a job that was made but never asked to run.*"
                                             'Nothing was recorded. Start it .run_workflow., then decide again'):
            check('job-3', root=owner, started=False)
    assert check('by-hand-next', root=None) == {'work': 'by-hand-next', 'work_kind': 'job'}  # No request owns it.
    with pytest.raises(ValueError):
        check('by-hand', root=None, of='by-hand')
    card = {'root_id': 'root-1', 'request_id': 'result-turn-2', 'state': 'open'}
    name = 'fu-' + '1' * 40
    assert check(name, card=card) == {'work': name, 'work_kind': 'card'}
    assert check(name, card={**card, 'state': 'started'})['work_kind'] == 'card'
    for wrong in (None, {**card, 'root_id': 'root-2'}, {**card, 'request_id': 'result-turn-1'},
                  {**card, 'state': 'expired'}):
        with pytest.raises(ValueError, match='Nothing was recorded'):
            check(name, card=wrong)
    with pytest.raises(ValueError):
        check(name, card=card, root=None)


def test_the_person_reads_added_waiting_for_you_or_rejected_and_an_older_record_keeps_its_word():
    assert _outcome({'disposition': 'leave'}) == 'Rejected'
    assert _outcome({'disposition': 'take', 'work': 'job-3', 'work_kind': 'job'}) == 'Added (job job-3)'
    assert _outcome({'disposition': 'take', 'work': 'fu-1', 'work_kind': 'card'}) == (
        'Waiting for you (press Start it on its card)')
    # Saved before the rule: nothing was checked for these, so nothing more is claimed.
    assert _outcome({'disposition': 'take'}) == 'take' and _outcome({'disposition': 'follow_up'}) == 'follow_up'


# ---- C and D through the real result turn -------------------------------------------------------------------------
def test_in_the_result_turn_added_is_a_job_under_full_auto_and_the_list_is_saved_under_that_turn(tmp_path, monkeypatch):
    """The lead's result turn, with the real service, journals and delivery. Under a Full auto message the follow-up
    create makes the job and take names it. Refused decisions record nothing. The list is saved under the result
    turn. (Under any other message the same create is saved as the one-press card: test_recommendations_kept runs
    that through the real lead loop.)"""
    scenario = _Scenario(tmp_path / 'work', mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    authority = scenario.fabric.task_execution_authority = TaskExecutionAuthorization(runtime)
    grant((scenario, runtime, authority), maximum=4)
    scenario.fabric.workspace_experiments = SimpleNamespace(database_path=tmp_path / 'state' / 'workspaces' / 'db')
    create_from_user(scenario, runtime, PROMPT)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    journal = runtime.delivery.journal
    job = scenario.workflow_id
    seen = {}
    provider = scenario.bootstrap_worker
    original_execute = provider.execute

    def rocko(request, **kwargs):
        if 'turn' not in seen:
            try:
                seen['turn'] = request.request_id
                checked(request)
            except BaseException as error:
                seen['error'] = repr(error)[:2000]
                raise
        return original_execute(request, **kwargs)

    def checked(request):
        operation_id, workload_id, _ = scenario.fabric._chat_tool_operation_ids('rocko', request.request_id)
        workload, = scenario.fabric._operation_authority(operation_id).snapshot().workloads
        context = ApplicationServiceContext(
            'tool/lead', ApplicationPrincipal.internal('capsule/rocko', ('orchestrators:manage', 'orchestrators:read')),
            operation_id=operation_id, mediated_workload_id=workload_id, mediated_lease_id=workload.lease_id,
            mediated_fencing_token=workload.fencing_token)

        def manage(payload):
            return registry.invoke('orchestrators.manage', context, payload)

        def decide(decisions, command_id):
            return manage({'action': 'control_workflow', 'workflow_id': job, 'control': 'decide_suggestions',
                           'command_id': command_id, 'suggestion_decisions': decisions})

        shown = registry.invoke('orchestrators.read', context, {'action': 'workflow', 'workflow_id': job})
        assert shown.status == 200, shown.error_message
        to_decide = json.loads(json.dumps(shown.as_dict(), default=str))['result']['suggestion_decisions']
        assert 'added or rejected' in to_decide['guidance'] and 'take with work naming that job' in to_decide['guidance']
        assert 'rejected: "Rocko gave no decision"' in to_decide['guidance'] and 'follow_up' not in to_decide['guidance']
        ids = [row['suggestion_id'] for row in to_decide['to_decide']]
        assert len(ids) >= 2
        rest = [{'suggestion_id': digest, 'disposition': 'leave', 'rationale': 'Outside the request.'}
                for digest in ids[1:]]

        def take(**extra):
            return [{'suggestion_id': ids[0], 'disposition': 'take', 'rationale': 'Needed for the request.', **extra},
                    *rest]

        # Refused, in plain words, and nothing recorded: the old word, added with no work, and work that isn't.
        for decisions, said in (
                ([{'suggestion_id': ids[0], 'disposition': 'follow_up', 'rationale': 'Later.'}, *rest],
                 'follow_up is no longer a choice'),
                (take(), 'take means added, and added is accepted only with work that does it'),
                (take(work='no-such-job'), "work names 'no-such-job', which is not a job or a saved suggestion"),
                (take(work=job), 'which is not a job or a saved suggestion'),
                (take(work='fu-' + '0' * 40), 'which is not a job or a saved suggestion')):
            refused = decide(decisions, 'refused-' + str(len(seen)))
            assert refused.status == 400 and said in json.dumps(refused.as_dict(), default=str), (
                said, refused.as_dict())
        assert journal.suggestion_decisions(job) is None

        # The work: the same create either way. Full auto makes the job; any other message gets the card.
        made = manage({'action': 'create_workflow', 'workflow_id': 'added-job', 'owner_capsule_id': 'rocko',
                       'workloads': scenario.workloads, 'policy': {'max_workers': 2}, 'command_id': 'added-create',
                       'reason': REASON})
        assert made.status == 200, made.error_message
        result = json.loads(json.dumps(made.as_dict(), default=str))['result']
        exists = scenario.controller._journal('added-job')._read() is not None
        assert exists and result['follow_up'] == {'reason': REASON}
        seen['work'], kind = 'added-job', 'job'
        # Made is not started: until the job is asked to run, take naming it is refused and nothing is recorded.
        early = decide(take(work='added-job'), 'too-early')
        assert early.status == 400 and 'a job that was made but never asked to run' in json.dumps(
            early.as_dict(), default=str)
        assert journal.suggestion_decisions(job) is None
        # The request's record can't be read: refused, never taken as "no request owns this job".
        read_root = journal.root
        import sys

        def unreadable(root_id):  # Only the check's own read fails; the rest of the call reads as usual.
            if sys._getframe(1).f_code.co_name == '_added_work':
                raise RuntimeError('store busy')
            return read_root(root_id)

        journal.root = unreadable
        try:
            unread = decide(take(work='added-job'), 'unreadable')
        finally:
            journal.root = read_root
        assert unread.status == 400 and 'could not be read just now' in json.dumps(unread.as_dict(), default=str)
        assert journal.suggestion_decisions(job) is None
        # Asked to run (here at a set time, so this test's own turn ends first): now it is work under way.
        import time
        asked_to_run = manage({'action': 'run_workflow', 'workflow_id': 'added-job', 'run_id': 'added-run',
                               'not_before_at_ms': int(time.time() * 1000) + 120_000})
        assert asked_to_run.status == 200, asked_to_run.error_message
        decided = decide(take(work=seen['work']), 'decided')
        assert decided.status == 200, decided.as_dict()
        saved = journal.suggestion_decisions(job)
        assert saved[0] == {'suggestion_id': ids[0], 'title': saved[0]['title'], 'disposition': 'take',
                            'rationale': 'Needed for the request.', 'work': seen['work'], 'work_kind': kind}
        assert all(set(row) == {'suggestion_id', 'title', 'disposition', 'rationale'} for row in saved[1:])
        # The same decisions again are the same answer; other ones are refused, and the record stays.
        assert decide(take(work=seen['work']), 'decided-again').status == 200
        assert decide([{**row, 'disposition': 'leave'} for row in take()], 'changed').status == 400
        assert journal.suggestion_decisions(job) == saved
        seen['titles'] = [row['title'] for row in saved]

    monkeypatch.setattr(provider, 'execute', rocko)
    try:
        runtime.start()
        runtime.submit(job, 'run-one')
        state = _done(runtime, job)
        assert 'error' not in seen, seen['error']
        assert state['state'] == 'delivered' and state['reason'] is None, (state, seen)
    finally:
        _stop(runtime)
    stream = session_stream_id(scenario.fabric._chat_capsule('rocko').session)
    notes = [event for event in scenario.fabric.event_store.read_stream(stream)
             if event.event_type == 'chat.runtime.result']
    assert len(notes) == 1
    note = json.loads(notes[0].payload['content'])
    lines = note['reason'].split(chr(10))
    first = 'Added (job added-job)'
    assert lines[0] == f"{seen['titles'][0]} | {first}: Needed for the request."
    assert lines[1:] == [f'{title} | Rejected: Outside the request.' for title in seen['titles'][1:]]
    # D: the list is saved under this job's own result turn, so the page draws it beside this job's result.
    assert notes[0].correlation_id == seen['turn'] == journal.delivery(job)['request_id']
    turn = scenario.fabric._project_chat_turn(
        scenario.fabric._chat_capsule('rocko'),
        scenario.fabric.event_store.read_correlation(stream, seen['turn']))
    assert [json.loads(row['content'])['state'] for row in turn['runtime_results']] == ['decided']
    assert turn['notification']['workflow_id'] == job and turn['status'] == 'completed'
    _clear(scenario.broker)


def test_a_record_saved_before_the_rule_still_reads_and_replays_as_it_is(tmp_path):
    from .test_orchestration_workflow_services import MANAGE, READ, _invoke, _ok, _plain, _registry
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    job = scenario.workflow_id
    shown = _plain(_ok(_invoke(registry, READ, {'action': 'workflow', 'workflow_id': job})))
    first, second = (row['suggestion_id'] for row in shown['suggestion_decisions']['to_decide'])
    old = [{'suggestion_id': first, 'title': 'Optional extension', 'disposition': 'follow_up',
            'rationale': 'Worth a later change.'},
           {'suggestion_id': second, 'title': 'Optional extension', 'disposition': 'take', 'rationale': 'Now.'}]
    runtime.delivery.journal.decide_suggestions(job, old, command_id='before-314a')  # As 302 to 313a saved it.

    def decide(decisions, command_id):
        return _invoke(registry, MANAGE, {'action': 'control_workflow', 'workflow_id': job,
                                          'control': 'decide_suggestions', 'command_id': command_id,
                                          'suggestion_decisions': decisions})

    asked = [{key: row[key] for key in ('suggestion_id', 'disposition', 'rationale')} for row in old]
    again = _plain(_ok(decide(asked, 'again')))
    assert again['suggestion_decisions']['decisions'] == old and again['suggestion_decisions']['to_decide'] == []
    assert decide([{**asked[0], 'disposition': 'leave'}, asked[1]], 'changed').status == 400
    assert runtime.delivery.journal.suggestion_decisions(job) == old
    config = scenario.controller._journal(job).snapshot()['config']
    assert runtime.delivery._decisions_line(job, config).split(chr(10)) == [
        'Optional extension | follow_up: Worth a later change.', 'Optional extension | take: Now.']
    _clear(scenario.broker)


def test_an_own_tools_job_is_recorded_with_the_level_its_command_sent(tmp_path, monkeypatch):
    """Review item 4: Grok keeps its level as _reasoning_effort, so the job record read "cli-default" for a job that
    was sent medium. The record takes what the adapter put on its command line."""
    import sys
    from agent_rocko import cli_job_runner, model_call_record
    from agent_rocko.native_cli_provider import CodexCliModelAdapter, GrokCliModelAdapter
    noted = []
    monkeypatch.setattr(model_call_record, 'note_job', lambda **row: noted.append(row['effort']))
    where = {'executable': sys.executable, 'workspace_root': tmp_path, 'scratch_root': tmp_path}
    for adapter in (GrokCliModelAdapter(**where), GrokCliModelAdapter(reasoning_effort='high', **where),
                    CodexCliModelAdapter(**where), CodexCliModelAdapter(reasoning_effort='low', **where)):
        cli_job_runner._note_job(adapter, None)
    assert noted == ['medium', 'high', 'medium', 'low']


def test_the_create_time_refusal_for_a_keep_path_the_commands_run_says_the_true_thing():
    import inspect
    from agent_rocko import workflow_test_stage
    source = inspect.getsource(workflow_test_stage)
    assert "itself creates each keep path after the edits, so a keep path cannot be the test or" in source
    assert "The host writes keep" not in source.split("def generate_ok")[0].split("is a file the test or generate")[1]
