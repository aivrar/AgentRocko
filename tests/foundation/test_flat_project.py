"""One project, no coordinator model: Rocko places the team under the blank project it made."""
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import _typed_request
from agent_rocko.mediated_model_tools import MAX_SUPPORTED_MEDIATED_MODEL_TURNS, mediated_model_turn_limit
from agent_rocko.nested_workflow import NestedWorkflows
from agent_rocko.task_execution_authorization import _context_text
from agent_rocko.task_new_projects import assignment, place_under_owner
from agent_rocko.workflow_workspace_scopes import MAX_SCOPE_PATHS, normalize_scopes
from .test_chat_new_project import create, project_fixture

CREATE = 'application.orchestrators.create'
FLOW = 'application.orchestrators.create_workflow'


def placed(fixture, parent='branch'):
    fabric, context, *_ = fixture
    place_under_owner(fabric, parent_id=parent, principal_id='capsule/rocko', command_id='child-one', context=context)


def test_the_task_can_place_a_child_under_the_project_it_made(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    create(fixture)
    placed(fixture)


def test_the_child_shares_the_copy_and_its_permission(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    created = create(fixture)
    fabric, _context, _creation, _config, origin = fixture
    placed(fixture)
    fabric.create_capsule(capsule_id='impl', parent_capsule_id='branch', capsule_kind='worker', origin='delegated',
        name='Worker', objective='Write the files.', isolation_level='logical', project_ids=(),
        capability_ids=('workspaces.read', 'workspaces.manage'), can_create_children=False, max_descendant_depth=0,
        command_id='child-one')
    selected = assignment(fabric, 'impl', origin)
    assert selected['state'] == 'active'
    assert selected['options']['experiment_id'] == created['conversation']['workspace']['experiment_id']


def test_another_parent_stays_on_the_generic_route(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    create(fixture)
    with pytest.raises(Exception, match='project this agent created|authority'):
        placed(fixture, parent='rocko')


def test_a_different_caller_cannot_use_the_project(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    create(fixture)
    fabric, context, *_ = fixture
    with pytest.raises(Exception, match='project this agent created'):
        place_under_owner(fabric, parent_id='branch', principal_id='capsule/other', command_id='child-one', context=context)


def test_a_user_call_is_not_a_placement(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    create(fixture)
    fabric, context, *_ = fixture
    with pytest.raises(Exception, match='Only an agent'):
        place_under_owner(fabric, parent_id='branch', principal_id='user', command_id='child-one', context=context)


def follow_up(fixture, monkeypatch, **options):
    from .test_chat_new_project import _followup_origin
    origin = _followup_origin(fixture, **options)
    monkeypatch.setattr('agent_rocko.workflow_delivery_origin.resolve_workflow_continuation',
                        lambda *_a, **_k: {'origin': origin})
    return origin


def test_a_follow_up_can_add_an_agent_to_the_project_it_continues(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    create(fixture)
    origin = follow_up(fixture, monkeypatch)
    placed(fixture)
    fabric = fixture[0]
    fabric.create_capsule(capsule_id='impl', parent_capsule_id='branch', capsule_kind='worker', origin='delegated',
        name='Worker', objective='Write the files.', isolation_level='logical', project_ids=(),
        capability_ids=('workspaces.read', 'workspaces.manage'), can_create_children=False, max_descendant_depth=0,
        command_id='child-one')
    assert assignment(fabric, 'impl', origin)['state'] == 'active'


def test_a_follow_up_without_full_auto_is_refused(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    create(fixture)
    follow_up(fixture, monkeypatch, grant=False)
    with pytest.raises(Exception, match='Full auto'):
        placed(fixture)


def test_a_follow_up_cannot_use_another_agents_project(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    create(fixture)
    follow_up(fixture, monkeypatch)
    fabric, context, *_ = fixture
    with pytest.raises(Exception, match='project this agent created'):
        place_under_owner(fabric, parent_id='branch', principal_id='capsule/other', command_id='child-one', context=context)


def test_the_schema_offers_the_parent_at_96_only():
    new = _typed_request(CREATE, 'capsule/rocko', discovery_version=96)
    old = _typed_request(CREATE, 'capsule/rocko', discovery_version=95)
    assert 'parent_capsule_id' in new['schema']['properties']
    assert 'parent_capsule_id' not in new['schema']['required']
    assert new['defaults']['parent_capsule_id'] == 'rocko'
    assert 'parent_capsule_id' not in old['schema']['properties']
    assert 'is fixed to it' in old['description']


def test_the_workflow_schema_says_time_is_free_and_takes_the_project_size():
    new = _typed_request(FLOW, 'capsule/rocko', discovery_version=96)['schema']['properties']
    old = _typed_request(FLOW, 'capsule/rocko', discovery_version=95)['schema']['properties']
    item = 'workloads', 'items', 'properties', 'task_budget_seconds'
    budget = lambda schema: schema['workloads']['items']['properties']['task_budget_seconds']['description']
    deadline = lambda schema: schema['policy']['properties']['deadline_seconds']['description']
    scopes = lambda schema: schema['policy']['properties']['file_scopes']['additionalProperties']['maxItems']
    assert 'Unused time costs nothing' in budget(new) and 'Unused time costs nothing' in deadline(new)
    assert 'Unused time costs nothing' not in budget(old) and 'Unused time costs nothing' not in deadline(old)
    assert scopes(new) == MAX_SCOPE_PATHS and scopes(old) == 32


def test_one_worker_can_own_a_whole_project():
    paths = [f'file{index}.py' for index in range(MAX_SCOPE_PATHS)]
    assert normalize_scopes({'impl': paths})['impl'] == paths
    with pytest.raises(ValueError, match='1 to 64'):
        normalize_scopes({'impl': [*paths, 'one-more.py']})


def binding(phase, version):
    return SimpleNamespace(policy_id='agent-rocko.default', phase=phase, policy_version=version)


@pytest.mark.parametrize('phase', ['operation.workspace-edit.worker', 'operation.orchestration.worker',
                                   'operation.repository-author.worker'])
def test_work_steps_get_what_a_full_auto_chat_has(phase, monkeypatch):
    import agent_rocko.mediated_model_tools as tools
    monkeypatch.setattr(tools, 'HarnessRoutingBinding', SimpleNamespace, raising=False)
    assert mediated_model_turn_limit(binding(phase, '2.121.0')) == MAX_SUPPORTED_MEDIATED_MODEL_TURNS


def test_a_saved_step_keeps_its_old_limit():
    assert mediated_model_turn_limit(binding('operation.orchestration.worker', '2.120.0')) == 8
    assert mediated_model_turn_limit(binding('operation.workspace-edit.worker', '2.120.0')) == 12
    assert mediated_model_turn_limit(binding('operation.repository-author.worker', '2.120.0')) == 12


def test_other_phases_keep_their_limit():
    assert mediated_model_turn_limit(binding('operation.repository-analysis.reviewer', '2.121.0')) == 8


def test_the_policy_is_the_one_the_gate_reads():
    assert default_harness_routing_policy().version == '2.165.0'  # Dynamic latest-upstream engine review and install tools.


def test_the_new_text_is_flat_and_old_grants_keep_their_bytes():
    new, old = _context_text(32, 60), _context_text(32, 59)
    assert 'stay the coordinator yourself' in new and 'parent_capsule_id' in new
    assert 'read the orchestrator-new-coding-project example' not in new
    assert 'operation.orchestration.worker' in new
    assert 'stay the coordinator yourself' not in old
    assert 'read the orchestrator-new-coding-project example' in old
    assert len(new) < len(old)


class _Runtime:
    def __init__(self):
        self.calls = []

    def control(self, workflow_id, action, command_id):
        self.calls.append((workflow_id, action))


def test_a_workflow_never_started_keeps_the_workers_report(monkeypatch):
    nested = NestedWorkflows.__new__(NestedWorkflows)
    nested.runtime = _Runtime()
    nested.controller = SimpleNamespace(_journal=lambda _id: SimpleNamespace(snapshot=lambda: {'run_requests': []}))
    nested.child_for = lambda *_a: {'workflow_id': 'child'}
    nested._parent = lambda _c: ({}, {}, SimpleNamespace(state='running'), {})
    context = SimpleNamespace(operation_id='operation')
    assert nested.prepare(context, {'workload_id': 'build'}, 'prompt', 'system', object(), object()) is None
    assert nested.runtime.calls == [('child', 'cancel')]
