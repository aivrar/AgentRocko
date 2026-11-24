"""A project's owner and the agents under it can be read by project ID, and refusals say what to do next."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from agent_rocko import task_new_projects as projects
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.workflow_workspace_scopes import validate_assignments
from agent_rocko.workspace_session_bindings import MAX_PROJECT_AGENTS, own_projects, project_agents
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor

PROJECT = 'new-project-blog'
ROCKO = 'capsule/rocko'


class Bindings:
    """The real table's shape. `project_agents` reads one row from it."""

    def __init__(self, path, rows=()):
        self.path = path
        connection = self._connect()
        connection.execute('CREATE TABLE workspace_session_bindings(capsule_id TEXT, experiment_id TEXT, request_sha256 TEXT, '
                           'receipt_sha256 TEXT, checkpoint_sha256 TEXT, created_by TEXT)')
        # A1: the store makes both tables together (workspace_experiments.py); the project lists read releases.
        connection.execute('CREATE TABLE workspace_session_releases(capsule_id TEXT PRIMARY KEY, review_sha256 TEXT, '
                           'release_json BLOB)')
        connection.executemany('INSERT INTO workspace_session_bindings VALUES(?,?,?,?,?,?)',
                               [(capsule, project, 'a', 'b', 'c', 'capsule/rocko') for capsule, project in rows])
        connection.commit()
        connection.close()

    def _connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection


def add(fabric, capsule_id, parent, *, kind='worker', capabilities=('workspaces.read',), children=False, depth=0, readers=()):
    fabric.create_capsule(capsule_id=capsule_id, parent_capsule_id=parent, capsule_kind=kind, origin='user', name=capsule_id,
                          objective='Work on the blog', isolation_level='logical', project_ids=(), capability_ids=capabilities,
                          can_create_children=children, max_descendant_depth=depth, command_id=f'create-{capsule_id}',
                          _initial_grantees=tuple(('user', reader) for reader in readers))


@pytest.fixture
def team(tmp_path):
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    fabric.workspace_experiments = Bindings(tmp_path / 'bindings.sqlite3', [('blog-lead', PROJECT)])
    add(fabric, 'blog-lead', 'rocko', kind='sub_orchestrator', capabilities=('workspaces.manage', 'workspaces.read'),
        children=True, depth=2, readers=('user',))
    add(fabric, 'blog-worker', 'blog-lead', capabilities=('workspaces.manage', 'workspaces.read'), readers=('user',))
    add(fabric, 'blog-reviewer', 'blog-lead', kind='reviewer')
    add(fabric, 'other-agent', 'rocko')
    return fabric


def test_projects_lists_what_the_caller_made_newest_first(tmp_path):
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    fabric.workspace_experiments = Bindings(tmp_path / 'bindings.sqlite3', [('old-lead', 'project-old'), ('new-lead', 'project-new')])
    add(fabric, 'old-lead', 'rocko', kind='sub_orchestrator')
    add(fabric, 'new-lead', 'rocko', kind='sub_orchestrator')
    rows = own_projects(fabric, principal_id=ROCKO)['projects']
    assert [row['experiment_id'] for row in rows] == ['project-new', 'project-old']
    assert rows[0]['owner_capsule_id'] == 'new-lead' and rows[0]['name'] == 'new-lead'


def test_projects_hides_what_someone_else_made(team):
    assert own_projects(team, principal_id='capsule/other-agent')['projects'] == []


def test_a_project_whose_owner_is_gone_is_left_out(tmp_path):
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    fabric.workspace_experiments = Bindings(tmp_path / 'bindings.sqlite3', [('deleted-lead', 'project-gone')])
    assert own_projects(fabric, principal_id=ROCKO)['projects'] == []


def test_projects_says_when_there_are_more(tmp_path):
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    names = [f'lead-{index}' for index in range(MAX_PROJECT_AGENTS + 1)]
    fabric.workspace_experiments = Bindings(tmp_path / 'bindings.sqlite3', [(name, 'project-' + name) for name in names])
    for name in names:
        add(fabric, name, 'rocko', kind='sub_orchestrator')
    result = own_projects(fabric, principal_id=ROCKO)
    assert len(result['projects']) == MAX_PROJECT_AGENTS and result['more_projects'] is True


def test_the_read_answers_through_the_service(team):
    answer = service(team, 'orchestrators.read', 'read-projects', {'action': 'projects', 'capsule_id': 'rocko'})
    assert answer.ok and answer.as_dict()['result']['projects'][0]['experiment_id'] == PROJECT


def test_the_service_lists_projects_and_rejects_extra_fields(team):
    actions = service(team, 'orchestrators.read', 'read-list', {'action': 'capabilities'}).as_dict()['result']['actions']
    assert 'projects' in actions
    assert service(team, 'orchestrators.read', 'read-extra', {'action': 'projects', 'unexpected': 1}).status == 400


def test_it_lists_the_owner_and_the_agents_under_it(team):
    result = project_agents(team, PROJECT, principal_id=ROCKO)
    assert result['owner']['capsule_id'] == 'blog-lead'
    assert result['owner']['capability_ids'] == ['workspaces.manage', 'workspaces.read']
    assert {row['capsule_id'] for row in result['agents']} == {'blog-worker', 'blog-reviewer'}
    assert {row['capsule_kind'] for row in result['agents']} == {'worker', 'reviewer'}
    assert result['more_agents'] is False and 'parent_capsule_id' in result['use']


def test_a_child_of_a_worker_counts_but_a_separate_coordinator_and_its_team_dont(team):
    add(team, 'blog-helper', 'blog-lead', kind='worker', children=True, depth=1, capabilities=())
    add(team, 'blog-helper-child', 'blog-helper', capabilities=())
    add(team, 'blog-other-lead', 'blog-lead', kind='sub_orchestrator', children=True, depth=1, capabilities=())
    add(team, 'behind-other-lead', 'blog-other-lead', capabilities=())
    found = {row['capsule_id'] for row in project_agents(team, PROJECT, principal_id=ROCKO)['agents']}
    assert {'blog-helper', 'blog-helper-child'} <= found and not {'blog-other-lead', 'behind-other-lead'} & found


def test_a_big_project_is_cut_and_says_so(team):
    add(team, 'blog-many', 'blog-lead', children=True, depth=1, capabilities=())
    for index in range(MAX_PROJECT_AGENTS):
        add(team, f'blog-helper-{index}', 'blog-many', capabilities=())
    result = project_agents(team, PROJECT, principal_id=ROCKO)
    assert len(result['agents']) == MAX_PROJECT_AGENTS and result['more_agents'] is True
    newest = [row['capsule_id'] for row in result['agents']]
    assert 'blog-helper-31' in newest and 'blog-worker' not in newest


def test_someone_else_cant_read_a_project_they_have_no_grant_on(team):
    with pytest.raises(PermissionError):
        project_agents(team, PROJECT, principal_id='capsule/other-agent')


def test_a_reader_with_a_grant_sees_only_the_agents_it_may_read(team):
    assert [row['capsule_id'] for row in project_agents(team, PROJECT, principal_id='user')['agents']] == ['blog-worker']


@pytest.mark.parametrize('project', ['new-project-nobody', 'new-project-gone'])
def test_a_project_with_no_owner_says_so(team, tmp_path, project):
    team.workspace_experiments = Bindings(tmp_path / 'gone.sqlite3', [('agent-that-was-deleted', 'new-project-gone')])
    with pytest.raises(ValueError, match=f'No agent owns project {project}'):
        project_agents(team, project, principal_id=ROCKO)


def test_it_needs_the_workspace_store(team):
    team.workspace_experiments = None
    with pytest.raises(Exception, match='authority is unavailable'):
        project_agents(team, PROJECT, principal_id=ROCKO)


def service(fabric, capability, request_id, payload, *, principal=ROCKO, scope='orchestrators:read'):
    return build_application_service_registry(build_orchestrator_application_service_bindings(fabric)).invoke(
        capability, ApplicationServiceContext(request_id, ApplicationPrincipal.internal(principal, (scope,))), payload)


def test_a_project_is_read_by_the_name_the_user_calls_it(team):
    result = project_agents(team, 'Blog', principal_id=ROCKO)  # The owner is blog-lead.
    assert result['experiment_id'] == PROJECT and result['owner']['capsule_id'] == 'blog-lead'


def test_several_matching_projects_are_listed_to_pick_from_not_refused(team, tmp_path):
    team.workspace_experiments = Bindings(tmp_path / 'three.sqlite3', [('blog-lead', PROJECT), ('blog-sitemap-lead', 'p2')])
    add(team, 'blog-sitemap-lead', 'rocko', kind='sub_orchestrator')
    result = project_agents(team, 'blog', principal_id=ROCKO)
    assert result['experiment_id'] is None and [row['experiment_id'] for row in result['matches']] == ['p2', PROJECT]
    assert project_agents(team, 'blog sitemap', principal_id=ROCKO)['experiment_id'] == 'p2'  # Every word must match.


def test_a_name_matches_only_the_callers_own_projects(team):
    with pytest.raises(ValueError, match='No agent owns project blog'):
        project_agents(team, 'blog', principal_id='capsule/other-agent')


def test_no_match_lists_the_callers_projects_with_their_ids(team):
    with pytest.raises(ValueError, match=f'No agent owns project recipes.*blog-lead = {PROJECT}'):
        project_agents(team, 'recipes', principal_id=ROCKO)


def test_the_service_takes_project_id_and_says_what_to_send_without_one(team):
    answer = service(team, 'orchestrators.read', 'read-alias', {'action': 'project_agents', 'project_id': 'blog'})
    assert answer.ok and answer.as_dict()['result']['experiment_id'] == PROJECT
    missing = service(team, 'orchestrators.read', 'read-none', {'action': 'project_agents', 'capsule_id': 'blog'})
    assert missing.status == 400 and 'projects read' in json.dumps(missing.as_dict())


def test_the_read_works_through_the_service(team):
    answer = service(team, 'orchestrators.read', 'read-1', {'action': 'project_agents', 'experiment_id': PROJECT})
    assert answer.ok and answer.as_dict()['result']['owner']['capsule_id'] == 'blog-lead'


def test_the_service_lists_the_action_and_rejects_extra_fields(team):
    actions = service(team, 'orchestrators.read', 'read-2', {'action': 'capabilities'}).as_dict()['result']['actions']
    assert 'project_agents' in actions
    extra = service(team, 'orchestrators.read', 'read-3', {'action': 'project_agents', 'experiment_id': PROJECT, 'unexpected': 1})
    assert extra.status == 400


CREATE = dict(action='create', capsule_id='new-worker', capsule_kind='worker', origin='user', name='New worker',
              objective='Work', command_id='create-new-worker', max_descendant_depth=0)


def test_a_made_up_parent_says_what_to_do(team):
    answer = service(team, 'orchestrators.manage', 'create-1', {**CREATE, 'parent_capsule_id': 'bloggen-project-owner'},
                     scope='orchestrators:manage')
    assert answer.status == 404
    assert "No agent has the ID 'bloggen-project-owner'" in answer.error_message and 'project_agents' in answer.error_message
    assert 'new-worker' not in {item.capsule_id for item in team.agent_graph.snapshot().capsules}


def test_a_real_parent_isnt_refused_by_that_check(team):
    answer = service(team, 'orchestrators.manage', 'create-2', {**CREATE, 'parent_capsule_id': 'blog-lead'}, scope='orchestrators:manage')
    assert answer.ok


def test_a_capability_the_parent_lacks_is_named(team):
    with pytest.raises(PermissionError) as refused:
        add(team, 'too-strong', 'blog-lead', capabilities=('orchestrators.manage', 'workspaces.read'))
    text = str(refused.value)
    assert text.startswith('child capability authority exceeds its parent')
    assert "blog-lead lacks ['orchestrators.manage']" in text and "'workspaces.manage'" in text


WRITER = {'workload_id': 'edit', 'role': 'worker', 'routing_phase': 'operation.workspace-edit.worker', 'capsule_id': 'worker'}


@pytest.mark.parametrize('policy', [{}, {'file_scopes': {'edit': ['a.py']}}])
def test_a_worker_with_no_grant_is_pointed_at_the_read(policy):
    fabric = SimpleNamespace(task_workspace_authority=SimpleNamespace(assignment_context=lambda *args: None))
    config = {'policy': policy, 'original_request': 'request', 'original_workloads': [WRITER]}
    with pytest.raises(ValueError, match='no active workspace permission.*project_agents'):
        validate_assignments(fabric, config)


def test_a_parent_that_isnt_the_projects_owner_is_pointed_at_the_read(monkeypatch):
    monkeypatch.setattr('agent_rocko.workflow_delivery_origin.resolve_workflow_continuation', lambda *a, **k: {'origin': {}})
    monkeypatch.setattr(projects, 'execution_source', lambda *args: None)
    monkeypatch.setattr(projects, 'assignment', lambda *args: None)
    fabric = SimpleNamespace(task_workspace_authority=SimpleNamespace(runtime=None))
    with pytest.raises(Exception, match='must be the owner of a project this agent created.*project_agents'):
        projects.place_under_owner(fabric, parent_id='x', principal_id='capsule/rocko', command_id='c', context=None)
