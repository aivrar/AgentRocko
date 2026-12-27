"""Agents can ask for the time a run really gets, and older sessions keep what they had."""
from pathlib import Path

import pytest

from agent_rocko import workspace_commands as commands
from agent_rocko.conversation_branches import (
    CONVERSATION_CREATE_SCHEMA, CONVERSATION_CREATE_SCHEMA_V94, CONVERSATION_CREATE_SCHEMA_V143,
)
from agent_rocko.javascript_runtime import NODE_ROOT
from agent_rocko.self_build_behavioral_qualification import WORKSPACE_PATH, qualify
from agent_rocko.task_workspace_authorization import (
    MAX_TASK_COMMANDS, MAX_TASK_PATHS, MAX_TASK_RUNS, MAX_TASK_WRITES, validate_workspace_task,
)
from agent_rocko.workspace_task_tools import RUN_TOOL_SECONDS, workspace_task_request

TOOL = 'application.workspaces.run_tests'


def test_every_owner_of_the_limit_agrees():
    assert RUN_TOOL_SECONDS == commands.MAX_RUN_SECONDS


def test_the_new_discovery_version_offers_the_real_time():
    request = workspace_task_request(TOOL, discovery_version=95)
    assert request['schema']['properties']['timeout_seconds']['maximum'] == RUN_TOOL_SECONDS
    assert request['schema']['properties']['runtime']['enum'] == ['python', 'bash']
    assert "doesn't count against your task budget" in request['description']
    assert 'nothing it writes is kept' in request['description']


def test_an_older_session_keeps_exactly_what_it_had():
    request = workspace_task_request(TOOL, discovery_version=94)
    assert request['schema']['properties']['timeout_seconds']['maximum'] == 30
    assert request['schema']['properties']['runtime']['enum'] == ['python']
    assert 'task budget' not in request['description']


GRANT = dict(experiment_id='copy', editable_paths=['a.py'], max_writes=1, max_runs=1)


def test_a_grant_may_ask_for_the_full_time_and_no_more():
    command = dict(runtime='python', arguments=['-m', 'unittest'])
    allowed = validate_workspace_task({**GRANT, 'commands': [dict(command, timeout_seconds=RUN_TOOL_SECONDS)]})
    assert allowed['commands'][0]['timeout_seconds'] == RUN_TOOL_SECONDS
    with pytest.raises(ValueError, match='timeout'):
        validate_workspace_task({**GRANT, 'commands': [dict(command, timeout_seconds=RUN_TOOL_SECONDS + 1)]})


def test_a_bash_command_keeps_its_runtime():
    command = dict(runtime='bash', arguments=['-c', 'node --version'], timeout_seconds=60)
    assert validate_workspace_task({**GRANT, 'commands': [command]})['commands'][0]['runtime'] == 'bash'
    with pytest.raises(ValueError, match='Bash'):
        validate_workspace_task({**GRANT, 'commands': [dict(command, runtime='ruby')]})


def test_the_new_schema_and_the_host_agree_and_the_old_one_is_exact():
    task = CONVERSATION_CREATE_SCHEMA['properties']['project_task']['properties']
    old = CONVERSATION_CREATE_SCHEMA_V94['properties']['project_task']['properties']
    assert task['editable_paths']['maxItems'] == MAX_TASK_PATHS
    assert task['commands']['maxItems'] == MAX_TASK_COMMANDS
    assert task['max_writes']['maximum'] == MAX_TASK_WRITES
    assert task['max_runs']['maximum'] == MAX_TASK_RUNS
    assert task['commands']['items']['properties']['timeout_seconds']['maximum'] == RUN_TOOL_SECONDS
    assert task['commands']['items']['properties']['runtime']['enum'] == ['python', 'bash', 'node']
    v143 = CONVERSATION_CREATE_SCHEMA_V143['properties']['project_task']['properties']
    assert v143['commands']['items']['properties']['runtime']['enum'] == ['python', 'bash']
    assert old['editable_paths']['maxItems'] == 32 and old['commands']['maxItems'] == 8
    assert old['max_writes']['maximum'] == 32 and old['max_runs']['maximum'] == 32
    assert old['commands']['items']['properties']['timeout_seconds']['maximum'] == 30
    assert old['commands']['items']['properties']['runtime']['enum'] == ['python']


def test_the_path_names_the_installed_node():
    assert NODE_ROOT.as_posix() in WORKSPACE_PATH


@pytest.mark.skipif(not Path(NODE_ROOT, 'node').exists(), reason='needs the installed Node')
def test_a_run_can_call_node_by_name(tmp_path):
    (tmp_path / 'project').mkdir()
    (tmp_path / 'project' / 'test.sh').write_text('node --version', encoding='utf-8')
    result = qualify(tmp_path / 'project', workspace_command=['bash', 'test.sh'])
    assert result['returncode'] == 0 and 'v24.21.0' in result['log_tail'], result


def test_the_model_is_told_a_timeout_is_fixed_and_older_sessions_are_not():
    assert 'fixed when the project is created' in CONVERSATION_CREATE_SCHEMA['properties']['project_task']['description']
    assert 'fixed when' not in CONVERSATION_CREATE_SCHEMA_V94['properties']['project_task']['description']
