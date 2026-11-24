"""Source232: work that names files to delete is accepted only when they are gone; offered from catalog 107."""
import pytest

from agent_rocko.mediated_application_services import _typed_request
from agent_rocko.orchestration_workflow_plan import normalize_policy
from agent_rocko.start_change import START_CHANGE_SCHEMA_V2, START_CHANGE_TOOL_ID, START_CHANGE_V3_VERSION, plan
from .test_orchestration_workflow_runtime import _clear
from .test_start_change import _registry
from .test_task_workspace_authorization import CONTENT, setup_task


def test_the_policy_takes_only_paths_from_the_scopes():
    scopes = {'edit': ['a.py', 'old.py']}
    assert normalize_policy({'file_scopes': scopes, 'remove_paths': ['old.py']})['remove_paths'] == ['old.py']
    for bad in (['elsewhere.py'], [], ['old.py', 'old.py'], 'old.py'):
        with pytest.raises(ValueError, match='remove_paths'):
            normalize_policy({'file_scopes': scopes, 'remove_paths': bad})
    with pytest.raises(ValueError, match='remove_paths'):
        normalize_policy({'remove_paths': ['old.py']})


def test_a_file_edited_instead_of_deleted_is_not_accepted(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    try:
        original = env.controller._journal('workspace-task').snapshot()['config']
        env.controller.create(workflow_id='stub', owner_capsule_id='owner', workloads=original['original_workloads'],
            policy={'max_workers': 1, 'max_repair_rounds': 0, 'file_scopes': {'edit': ['pyproject.toml']},
                    'remove_paths': ['pyproject.toml']},
            command_id='create-stub', _continuation={'origin': original['original_request']['origin']})
        result = env.controller.run(workflow_id='stub', run_id='run-stub')
        assert (env.root / 'pyproject.toml').read_text() == CONTENT  # Written and approved, but still there.
        assert result['status'] == 'blocked' and result['reason'] == 'removal_not_done:pyproject.toml', result
    finally:
        _clear(env.broker)


def test_start_change_puts_remove_paths_in_the_policy_and_refuses_one_it_cannot_edit():
    arguments = {'command_id': 'c1', 'project': 'dedupe', 'editable_paths': ['a.py', 'old.py'],
                 'goal': 'Merge old.py into a.py and delete old.py.', 'remove_paths': ['old.py']}
    workflow = next(step[2] for step in plan(arguments, None) if step[0] == 'workflow')
    assert workflow['policy']['remove_paths'] == ['old.py']
    assert normalize_policy(workflow['policy'])['remove_paths'] == ['old.py']
    with pytest.raises(ValueError, match='remove_paths'):
        plan({**arguments, 'remove_paths': ['other.py']}, None)


def test_remove_paths_are_offered_from_107_and_older_catalogs_keep_their_tools():
    # Literal catalogs: 106 is pinned in sessions that started before this source; 107 is the first to offer it.
    new = _registry([], discovery=107)._entries[START_CHANGE_TOOL_ID].definition
    old = _registry([], discovery=106)._entries[START_CHANGE_TOOL_ID].definition
    assert new.version == START_CHANGE_V3_VERSION and 'remove_paths' in new.argument_schema['properties']
    assert old.version == '1.1.0' and set(old.argument_schema['properties']) == set(START_CHANGE_SCHEMA_V2['properties'])
    def policy(discovery):
        request = _typed_request('application.orchestrators.create_workflow', 'capsule/rocko', discovery_version=discovery)
        return request['schema']['properties']['policy']['properties']
    assert 'remove_paths' in policy(107) and 'remove_paths' not in policy(106)
