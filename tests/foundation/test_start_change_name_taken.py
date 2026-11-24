"""Source259: a held project name is refused before any create, naming a free one, with a typed next step."""
import json

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.start_change import START_CHANGE_TOOL_ID
from .test_start_change import ARGS, _Authority, _run

OWNER, WORKER = ARGS['project'] + '-owner', ARGS['project'] + '-worker'


def refused(tmp_path, held, arguments=None, calls=None):
    calls = [] if calls is None else calls
    with pytest.raises(MediatedToolExecutionError) as error:
        _run(tmp_path, calls, authority=_Authority(in_use=held), arguments=arguments)
    return json.loads(error.value.failure_detail), calls


def test_a_held_name_is_refused_before_any_create_and_names_a_free_one(tmp_path):
    detail, calls = refused(tmp_path, {OWNER})
    assert [call['action'] for call in calls] == ['checkpoint_capture']  # The copy-in ran; no agent was made.
    text = json.dumps(detail)
    assert OWNER in text and repr(ARGS['project'] + '-2') in text and 'Nothing was created' in text
    assert detail['next_step'] == {'tool_id': START_CHANGE_TOOL_ID, 'action': 'start_change', 'covered': True}


def test_the_free_name_skips_names_that_are_held_too(tmp_path):
    detail, _ = refused(tmp_path, {WORKER, ARGS['project'] + '-2-owner'})
    assert repr(ARGS['project'] + '-3') in json.dumps(detail)


def test_a_long_name_stays_within_the_name_bound(tmp_path):
    project = 'p' * 47 + 'q'
    detail, _ = refused(tmp_path, {project + '-owner'}, arguments={**ARGS, 'project': project})
    assert repr('p' * 46 + '-2') in json.dumps(detail)


def test_the_retry_with_the_free_name_starts_and_the_copy_in_replays(tmp_path):
    from dataclasses import replace
    from .test_mediated_tool_execution import _environment
    from .test_start_change import _chat_binding
    environment, calls = replace(_environment(tmp_path), binding=_chat_binding()), []
    with pytest.raises(MediatedToolExecutionError):
        _run(tmp_path, calls, authority=_Authority(in_use={OWNER}), environment=environment)
    _, _, again = _run(tmp_path, calls, authority=_Authority(in_use={OWNER}), environment=environment,
                       arguments={**ARGS, 'project': ARGS['project'] + '-2'}, invocation_id='start-2', later_ns=10**6)
    assert again.result['status'] == 'started', again.result
    assert [(s['step'], s['replayed']) for s in again.result['steps_done']][0] == ('capture', True)
    assert again.result['workflow_id'] == ARGS['project'] + '-2'


def test_this_changes_own_agents_replay_instead_of_counting_as_held(tmp_path):
    from dataclasses import replace
    from .test_mediated_tool_execution import _environment
    from .test_start_change import _chat_binding
    environment, calls = replace(_environment(tmp_path), binding=_chat_binding()), []
    _, _, first = _run(tmp_path, calls, environment=environment)
    assert first.result['status'] == 'started'
    _, _, again = _run(tmp_path, calls, authority=_Authority(in_use={OWNER, WORKER}), environment=environment,
                       invocation_id='start-2', later_ns=10**6)
    assert again.result['status'] == 'started' and all(s['replayed'] for s in again.result['steps_done'])


def test_the_real_authority_reports_an_agent_that_exists(tmp_path, monkeypatch):
    from agent_rocko.conversation_branches import create_conversation
    from .test_chat_new_project import create, project_fixture
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    fabric, context, creation, config, _origin = fixture
    execution = fabric.task_execution_authority
    held = creation['capsule_id']
    assert execution.identities_in_use([held, 'nobody-holds-this']) == []
    create(fixture)
    assert execution.identities_in_use([held, 'nobody-holds-this']) == [held]
    # And that is exactly when a create with other settings is refused.
    with pytest.raises(ValueError, match='different creation options'):
        create_conversation(fabric, creation={**creation, 'name': 'Another change'}, conversation=config,
                            principal_id=context.principal.principal_id, _task_context=context)
