"""Source302 (item 2 part 2a, auditor option (a)): the lead decides every suggestion a review made (take, follow_up
or leave, with a reason the person sees). A delivery that leaves any undecided still delivers, records
suggestions_undecided:<n>, and names them in the chat as not decided, so nothing is hidden."""
import json

import pytest

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_conversation_branches import seed
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _clear
from .test_orchestration_workflow_services import _registry, _invoke, _ok, _plain, READ, MANAGE
from .test_workflow_completion_delivery import _create


def _decide(registry, workflow_id, decisions, command_id='decide'):
    return _invoke(registry, MANAGE, {'action': 'control_workflow', 'workflow_id': workflow_id,
                                      'control': 'decide_suggestions', 'command_id': command_id,
                                      'suggestion_decisions': decisions})


def test_the_lead_decides_each_suggestion_and_ones_it_leaves_are_closed_by_the_host_in_those_words(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    fabric = scenario.fabric
    request = seed(fabric, [('chat.user.message', 'Add the plan status page')], key='status-request')[-1]
    origin = dict(kind='user_message', stream_id=request.stream_id, event_id=request.event_id,
                  event_hash=request.event_hash, capsule_id='rocko')
    _create(scenario, runtime, origin=origin)          # left undecided by the lead (Source312a: the host closes)
    _create(scenario, runtime, 'decided-workflow')     # decided by the lead
    early = _decide(registry, 'decided-workflow', [{'suggestion_id': '0' * 64, 'disposition': 'leave',
                                                    'rationale': 'x'}])
    assert early.status == 400  # Not before the workflow has finished.
    assert 'after the workflow has finished' in json.dumps(early.as_dict(), default=str)
    scenario.run()
    assert scenario.controller.run(workflow_id='decided-workflow', run_id='run-decided')['status'] == 'accepted'

    # What a read shows the lead: every suggestion to decide, with its id and title.
    shown = _plain(_ok(_invoke(registry, READ, {'action': 'workflow', 'workflow_id': 'decided-workflow'})))
    to_decide = shown['suggestion_decisions']['to_decide']
    assert len(to_decide) == 2 and {row['title'] for row in to_decide} == {'Optional extension'}
    assert shown['suggestion_decisions']['decisions'] is None
    first, second = (row['suggestion_id'] for row in to_decide)

    # Every suggestion, once, with a known disposition and a reason; otherwise refused and nothing recorded.
    refused = [
        [{'suggestion_id': first, 'disposition': 'take', 'rationale': 'Needed now.'}],  # one left out
        [{'suggestion_id': first, 'disposition': 'later', 'rationale': 'x'},
         {'suggestion_id': second, 'disposition': 'leave', 'rationale': 'x'}],
        [{'suggestion_id': first, 'disposition': 'take', 'rationale': ' '},
         {'suggestion_id': second, 'disposition': 'leave', 'rationale': 'x'}],
        [{'suggestion_id': first, 'disposition': 'take', 'rationale': 'x'},
         {'suggestion_id': first, 'disposition': 'leave', 'rationale': 'x'}],
    ]
    for decisions in refused:
        assert _decide(registry, 'decided-workflow', decisions).status == 400, decisions
    assert runtime.delivery.journal.suggestion_decisions('decided-workflow') is None
    # Source314a: follow_up is no longer a choice, and take is accepted only with work that does it.
    refused = _decide(registry, 'decided-workflow', [
        {'suggestion_id': first, 'disposition': 'follow_up', 'rationale': 'Worth a later change.'},
        {'suggestion_id': second, 'disposition': 'leave', 'rationale': 'Outside the request.'}])
    assert refused.status == 400 and 'follow_up is no longer a choice' in json.dumps(refused.as_dict(), default=str)
    refused = _decide(registry, 'decided-workflow', [
        {'suggestion_id': first, 'disposition': 'take', 'rationale': 'Needed now.'},
        {'suggestion_id': second, 'disposition': 'leave', 'rationale': 'Outside the request.'}])
    assert refused.status == 400 and 'take means added' in json.dumps(refused.as_dict(), default=str)
    assert runtime.delivery.journal.suggestion_decisions('decided-workflow') is None
    decisions = [{'suggestion_id': first, 'disposition': 'leave', 'rationale': 'Not worth a change.'},
                 {'suggestion_id': second, 'disposition': 'leave', 'rationale': 'Outside the request.'}]
    answer = _plain(_ok(_decide(registry, 'decided-workflow', decisions)))
    assert answer['suggestion_decisions']['to_decide'] == []
    assert [(row['title'], row['disposition'], row['rationale']) for row in answer['suggestion_decisions']['decisions']] == [
        ('Optional extension', 'leave', 'Not worth a change.'), ('Optional extension', 'leave', 'Outside the request.')]
    # A replay of the same decisions is fine; changing them afterwards is not.
    assert _decide(registry, 'decided-workflow', decisions, 'decide-again').status == 200
    changed = [{**decisions[0], 'rationale': 'Another reason.'}, decisions[1]]
    assert _decide(registry, 'decided-workflow', changed, 'decide-changed').status == 400
    # The decisions sit in the delivery journal's own stream; the workflow journal's tail is untouched.
    assert scenario.controller._journal('decided-workflow').snapshot()['status'] == 'accepted'

    # Delivery: the decided workflow delivers plainly; the undecided one delivers, counts, and tells its chat.
    monkeypatch.setattr(fabric, 'notification_busy', lambda capsule_id: None, raising=False)
    for workflow_id in (scenario.workflow_id, 'decided-workflow'):
        runtime._complete(scenario.controller._journal(workflow_id))
    delivery = runtime.delivery
    delivery.start()
    try:
        for workflow_id in (scenario.workflow_id, 'decided-workflow'):
            _until(lambda: (delivery.journal.delivery(workflow_id) or {}).get('state') in {
                'delivered', 'blocked', 'failed', 'cancelled', 'indeterminate'}, timeout=30)
        assert delivery.journal.delivery('decided-workflow')['state'] == 'delivered'
        assert delivery.journal.delivery('decided-workflow')['reason'] is None
        undecided = delivery.journal.delivery(scenario.workflow_id)
        assert (undecided['state'], undecided['reason']) == ('delivered', 'suggestions_closed_by_host:2')
        from agent_rocko.workflow_completion_delivery import NO_ROOM
        closed = delivery.journal.suggestion_decisions(scenario.workflow_id)
        assert [(row['disposition'], row['rationale']) for row in closed] == [('leave', NO_ROOM)] * 2  # This lead's plain turn takes no reminder.
    finally:
        assert delivery.stop()['thread_count'] == 0
        _clear(scenario.broker)
    notes = [json.loads(event.payload['content']) for event in fabric.event_store.read_stream(request.stream_id)
             if event.event_type == 'chat.runtime.result']
    assert [(note['kind'], note['job_id'], note['state'], note['reason']) for note in notes] == [
        ('workflow.delivery', scenario.workflow_id, 'decided',
         'Optional extension | Rejected: ' + NO_ROOM + chr(10)
         + 'Optional extension | Rejected: ' + NO_ROOM)]
    from agent_rocko.runtime_update_delivery import validate_runtime_notice
    with pytest.raises(ValueError):  # 'failed' keeps its 200-character bound; 'undecided' allows 1024.
        validate_runtime_notice(json.dumps({**notes[0], 'state': 'failed', 'reason': 'x' * 201}))
    assert validate_runtime_notice(json.dumps({**notes[0], 'state': 'undecided', 'reason': 'x' * 1024}))


def test_the_lead_model_tool_offers_decide_suggestions_from_its_discovery_version():
    from agent_rocko.mediated_application_services import _typed_request
    new = _typed_request('application.orchestrators.control_workflow', discovery_version=111)
    old = _typed_request('application.orchestrators.control_workflow', discovery_version=110)
    assert 'decide_suggestions' in new['schema']['properties']['control']['enum']
    assert 'suggestion_decisions' in new['schema']['properties'] and 'Decide EVERY one' in new['description']
    assert 'decide_suggestions' not in old['schema']['properties']['control']['enum']
    assert 'suggestion_decisions' not in old['schema']['properties']
