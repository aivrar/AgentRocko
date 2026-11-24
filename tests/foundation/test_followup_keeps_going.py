"""A follow-up keeps working: what a model can correct is explained, and a workflow the agent made stays runnable."""
import json
import time
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko import task_new_projects
from agent_rocko.mediated_tool_contracts import MediatedToolInvalidArguments, MediatedToolPermissionDenied
from agent_rocko.task_new_projects import authorize, continues_own_work
from agent_rocko.workflow_failure_recovery import backup_differences
from agent_rocko.workflow_test_stage import preflight
from .test_chat_new_project import _followup_origin, create, project_fixture

RUN = 'application.workspaces.run_tests'
WRITE = 'application.workspaces.write_file'
GRANTED = {'runtime': 'python', 'arguments': ['test_game.py'], 'timeout_seconds': 10}


def live(fixture):
    return {'origin': fixture[4], 'expires_at_ns': time.time_ns() + 10**12}


def project(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    return fixture, create(fixture)['conversation']['workspace']['experiment_id']


def exact_list(monkeypatch):
    """Hold a project to its saved list, as every other kind of grant is."""
    real = task_new_projects.assignment
    monkeypatch.setattr(task_new_projects, 'assignment', lambda *a: {**real(*a), 'open': False})


def asked(fixture, experiment, monkeypatch, tool, arguments):
    fabric, _context, _creation, _config, origin = fixture
    snapshot = SimpleNamespace(workloads=[SimpleNamespace(workload_id='w', attempt=1, owner_capsule_id='branch')])
    monkeypatch.setattr(fabric, '_operation_authority', lambda _id: SimpleNamespace(snapshot=lambda: snapshot))
    monkeypatch.setattr('agent_rocko.workflow_workspace_scopes.operation_scope', lambda *_a: None)
    call = SimpleNamespace(operation_id='o', workload_id='w', workload_attempt=1, tool_id=tool, invocation_sha256='a' * 64,
                           arguments={'experiment_id': experiment, **arguments})
    return authorize(SimpleNamespace(fabric=fabric), call, origin=origin, root=None, previous=None, reserve_run=False)


def test_a_mistyped_test_command_is_explained_not_fatal(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    exact_list(monkeypatch)
    with pytest.raises(MediatedToolInvalidArguments, match='test_game.py') as refused:
        asked(fixture, experiment, monkeypatch, RUN, {**GRANTED, 'arguments': ['test_gme.py']})
    assert 'Allowed' in str(refused.value)


def test_a_longer_timeout_is_explained_not_fatal(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    exact_list(monkeypatch)
    with pytest.raises(MediatedToolInvalidArguments, match='"timeout_seconds": 10'):
        asked(fixture, experiment, monkeypatch, RUN, {**GRANTED, 'timeout_seconds': 120})


def test_the_granted_test_command_still_passes(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    assert asked(fixture, experiment, monkeypatch, RUN, GRANTED) is not None


def test_a_write_outside_the_project_is_explained_not_fatal(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    exact_list(monkeypatch)
    with pytest.raises(MediatedToolInvalidArguments, match='index.html'):
        asked(fixture, experiment, monkeypatch, WRITE, {'path': 'other.py'})


def test_a_follow_up_may_run_this_agents_own_workflow(tmp_path, monkeypatch):
    fixture, _ = project(tmp_path, monkeypatch)
    assert continues_own_work(fixture[0], 'rocko', {'owner_capsule_id': 'rocko'}, _followup_origin(fixture), live(fixture)) is True


def test_a_follow_up_may_not_run_another_agents_workflow(tmp_path, monkeypatch):
    fixture, _ = project(tmp_path, monkeypatch)
    assert continues_own_work(fixture[0], 'rocko', {'owner_capsule_id': 'other'}, _followup_origin(fixture), live(fixture)) is False


def test_a_message_without_full_auto_still_asks(tmp_path, monkeypatch):
    fixture, _ = project(tmp_path, monkeypatch)
    origin = _followup_origin(fixture, grant=False)
    assert continues_own_work(fixture[0], 'rocko', {'owner_capsule_id': 'rocko'}, origin, live(fixture)) is False


def test_a_plan_whose_task_has_expired_is_refused_plainly(tmp_path, monkeypatch):
    fixture, _ = project(tmp_path, monkeypatch)
    root = {**live(fixture), 'expires_at_ns': time.time_ns() - 1}
    with pytest.raises(PermissionError, match='Create a new workflow'):
        continues_own_work(fixture[0], 'rocko', {'owner_capsule_id': 'rocko'}, _followup_origin(fixture), root)


def test_a_plan_whose_grant_was_revoked_is_refused_plainly(tmp_path, monkeypatch):
    fixture, _ = project(tmp_path, monkeypatch)
    origin = _followup_origin(fixture)
    fixture[0].task_execution_authority.revoke(ApplicationPrincipal.internal('user', ('orchestrators:chat',)),
        capsule_id='rocko', request_id='new-project-task')
    with pytest.raises(PermissionError, match='Create a new workflow'):
        continues_own_work(fixture[0], 'rocko', {'owner_capsule_id': 'rocko'}, origin, live(fixture))


def test_a_plan_under_another_kind_of_grant_takes_the_approval_route(tmp_path, monkeypatch):
    fixture, _ = project(tmp_path, monkeypatch)
    origin, root = _followup_origin(fixture), live(fixture)
    real = task_new_projects.execution_source

    def explicit(fabric, asked):
        if asked is root['origin']:
            raise MediatedToolPermissionDenied('This task already has explicit workspace authority')
        return real(fabric, asked)
    monkeypatch.setattr(task_new_projects, 'execution_source', explicit)
    assert continues_own_work(fixture[0], 'rocko', {'owner_capsule_id': 'rocko'}, origin, root) is False


def test_another_project_is_explained_not_fatal(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    with pytest.raises(MediatedToolInvalidArguments, match=experiment):
        asked(fixture, 'other-project', monkeypatch, RUN, GRANTED)


def test_a_refused_delete_is_explained_not_fatal(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    with pytest.raises(MediatedToolInvalidArguments, match='deletion'):
        asked(fixture, experiment, monkeypatch, 'application.workspaces.delete_file', {'path': 'index.html'})


def refusal(task):
    fabric = SimpleNamespace(task_workspace_authority=SimpleNamespace(assignment_context=lambda *_a: task))
    spec = dict(capsule_id='c', role='worker', routing_phase='operation.workspace-edit.worker',
                test_command={**GRANTED, 'timeout_seconds': 120})
    with pytest.raises(PermissionError) as refused:
        preflight(fabric, spec, {'origin': 'saved'})
    return str(refused.value)


def test_a_test_step_refusal_shows_what_is_allowed():
    text = refusal({'state': 'active', 'options': {'commands': [GRANTED], 'max_runs': 1}})
    assert json.dumps([GRANTED]) in text


def test_a_test_step_refusal_says_when_no_runs_are_left():
    allowed = {**GRANTED, 'timeout_seconds': 120}
    assert 'no test runs' in refusal({'state': 'active', 'options': {'commands': [allowed], 'max_runs': 0}})


def test_a_test_step_refusal_says_when_there_is_no_grant():
    assert 'no active grant' in refusal(None)


def agent(**changes):
    return SimpleNamespace(**{**dict(capability_ids=('a',), project_ids=(), capsule_kind='worker', isolation_level='logical',
                                     max_descendant_depth=0, can_create_children=False), **changes})


@pytest.mark.parametrize('change,word', [
    ({'capability_ids': ('a', 'b')}, 'capabilities'), ({'project_ids': ('p',)}, 'projects'), ({'capsule_kind': 'reviewer'}, 'kind'),
    ({'isolation_level': 'strict'}, 'isolation'), ({'max_descendant_depth': 1}, 'depth'), ({'can_create_children': True}, 'children')])
def test_a_refused_backup_names_the_rule_it_broke(change, word):
    assert [word in text for text in backup_differences(agent(**change), agent(), True)] == [True]


def test_a_backup_on_another_copy_says_so():
    assert backup_differences(agent(), agent(), False) == ['it is bound to a different project copy']


def test_a_matching_backup_breaks_nothing():
    assert backup_differences(agent(), agent(), True) == []
