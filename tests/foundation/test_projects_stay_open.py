"""A project AR made can grow on a later message, and a chat turn never runs out of time in silence."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import task_new_projects
from agent_rocko.mediated_failure_progress import FINAL_REPORT_NS, FailureProgress, time_is_nearly_up
from agent_rocko.mediated_tool_contracts import MediatedToolInvalidArguments
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.task_new_projects import command_granted, path_granted
from agent_rocko.task_workspace_authorization import canonical_task_path
from agent_rocko.workflow_test_stage import preflight
from agent_rocko.workflow_workspace_scopes import narrow_assignment
from .test_followup_keeps_going import GRANTED, RUN, WRITE, asked, exact_list, project
from .test_mediated_task_budget import NS, _compose, _request, clock as clock
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider

OPEN = {'open': True, 'options': {'editable_paths': ['a.py'], 'commands': [GRANTED]}}
EXACT = {'options': {'editable_paths': ['a.py'], 'commands': [GRANTED]}}
OTHER_COMMAND = {'runtime': 'bash', 'arguments': ['-c', 'true'], 'timeout_seconds': 600}


@pytest.mark.parametrize('path', ['new.py', 'bloggen/search.py', 'tests/test_search.py'])
def test_an_open_project_takes_a_new_file(path):
    assert path_granted(OPEN, path) and not path_granted(EXACT, path)


@pytest.mark.parametrize('path', ['', '../x', 'a/../b', '/etc/passwd'.lstrip('/') + '/..', 'a//b', '.git/config', 'a\\b', 'c:x', 'a\nb', None, 3])
def test_the_path_rules_still_hold_in_an_open_project(path):
    assert not path_granted(OPEN, path) and not canonical_task_path(path)


def test_an_open_project_runs_another_command_and_a_fixed_list_does_not():
    assert command_granted(OPEN, OTHER_COMMAND) and not command_granted(EXACT, OTHER_COMMAND)
    assert command_granted(EXACT, GRANTED)


def test_a_worker_scope_may_name_a_new_file_only_in_an_open_project():
    assert narrow_assignment(OPEN, ['new.py'])['options']['editable_paths'] == ['new.py']
    with pytest.raises(PermissionError):
        narrow_assignment(EXACT, ['new.py'])


def test_a_new_file_goes_through_on_a_real_project(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    assert asked(fixture, experiment, monkeypatch, WRITE, {'path': 'search.py'}) is not None


def test_a_worker_scope_still_binds_in_an_open_project(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    fabric, origin = fixture[0], fixture[4]
    snapshot = SimpleNamespace(workloads=[SimpleNamespace(workload_id='w', attempt=1, owner_capsule_id='branch')])
    monkeypatch.setattr(fabric, '_operation_authority', lambda _id: SimpleNamespace(snapshot=lambda: snapshot))
    monkeypatch.setattr('agent_rocko.workflow_workspace_scopes.operation_scope', lambda *_a: ['index.html'])
    monkeypatch.setattr('agent_rocko.workflow_workspace_scopes.generated_by', lambda *_a: None)
    call = SimpleNamespace(operation_id='o', workload_id='w', workload_attempt=1, tool_id=WRITE, invocation_sha256='a' * 64,
                           arguments={'experiment_id': experiment, 'path': 'other.py'})
    with pytest.raises(MediatedToolInvalidArguments, match='index.html'):
        task_new_projects.authorize(SimpleNamespace(fabric=fabric), call, origin=origin, root=None, previous=None, reserve_run=False)


def test_a_write_that_escapes_is_refused_even_when_open(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    with pytest.raises(MediatedToolInvalidArguments, match='relative path') as refused:
        asked(fixture, experiment, monkeypatch, WRITE, {'path': '../outside.py'})
    assert 'Allowed paths' not in str(refused.value)


def test_a_new_test_command_goes_through_on_a_real_project(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    assert asked(fixture, experiment, monkeypatch, RUN, OTHER_COMMAND) is not None


def test_a_saved_list_still_binds_when_a_project_is_not_open(tmp_path, monkeypatch):
    fixture, experiment = project(tmp_path, monkeypatch)
    exact_list(monkeypatch)
    with pytest.raises(MediatedToolInvalidArguments, match='Allowed paths'):
        asked(fixture, experiment, monkeypatch, WRITE, {'path': 'search.py'})


def test_the_mark_reaches_the_workflow_checks(tmp_path, monkeypatch):
    fixture, _ = project(tmp_path, monkeypatch)
    monkeypatch.setattr('agent_rocko.workflow_task_requirements.validate_task_request', lambda value: value)
    monkeypatch.setattr('agent_rocko.workflow_task_requirements._canonical_task', lambda *_a: 'Make a game')
    assert fixture[0].task_workspace_authority.assignment_context('branch', {'origin': fixture[4]})['open'] is True


def test_a_test_stage_may_use_a_new_command_in_an_open_project():
    fabric = SimpleNamespace(task_workspace_authority=SimpleNamespace(
        assignment_context=lambda *_a: {'state': 'active', 'open': True, 'options': {'commands': [], 'max_runs': 1}}))
    spec = dict(capsule_id='c', role='worker', routing_phase='operation.workspace-edit.worker', test_command=OTHER_COMMAND)
    assert preflight(fabric, spec, {'origin': 'saved'})['command'] == OTHER_COMMAND


def receipt(at):
    return SimpleNamespace(completed_at_ns=at)


@pytest.mark.parametrize('total,left,stops', [(900, 200, False), (900, 179, True), (900, 1, True), (100, 21, False), (100, 19, True)])
def test_time_is_nearly_up_from_saved_times(total, left, stops):
    budget = SimpleNamespace(feedback_started_ns=1000, deadline_ns=1000 + total * NS)
    assert time_is_nearly_up(budget, [receipt(1000), receipt(budget.deadline_ns - left * NS)]) is stops
    assert FINAL_REPORT_NS == 180 * NS


def test_out_of_time_stops_tools_and_asks_for_a_report():
    guard = FailureProgress()
    assert not guard.stop and guard.guidance() == ''
    guard.out_of_time = True
    assert guard.stop and 'what is finished' in guard.guidance() and guard.snapshot()['out_of_time'] is True
    assert guard.projected([], {}, {}).out_of_time is True


def chat_turn(tmp_path, clock, seconds_each, *, owner=True):
    """Each tool takes `seconds_each`. The second model call must be the last when time runs short."""
    env = _environment(tmp_path)

    def tool(_context, arguments):
        clock.advance(seconds_each * NS)
        return {'value': arguments['value']}
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('one', 'fixture_operation', {'value': 1}),)),
        ('Here is where things stand.', ()), ('', (ModelToolCall('two', 'fixture_operation', {'value': 2}),)), ('Done.', ())])
    built = _compose(env, provider, _fixture_registry(tool), seconds=20)
    if owner:
        binding = built.runner.routing_binding
        built.runner.routing_binding = replace(binding, phase='chat', role=replace(binding.role, role_id='orchestrator.primary'))
    return built.runner.run(_request()), provider


def test_a_chat_turn_near_its_limit_gets_a_last_call_with_no_tools(tmp_path, clock):
    outcome, provider = chat_turn(tmp_path, clock, 18)
    # Source313a: the turn only looked things up and this last call takes no tools, so the host's sentence is on top.
    from agent_rocko.owner_turn_record import NOTHING_RAN
    assert outcome.final_result.content == NOTHING_RAN + '\n\nHere is where things stand.'
    assert not provider.requests[1].tools
    assert 'what is finished' in ' '.join(message.content for message in provider.requests[1].messages)


def test_a_chat_turn_with_time_left_carries_on(tmp_path, clock):
    _, provider = chat_turn(tmp_path, clock, 1)
    assert provider.requests[1].tools and 'what is finished' not in ' '.join(m.content for m in provider.requests[1].messages)


def test_a_worker_is_not_cut_short(tmp_path, clock):
    _, provider = chat_turn(tmp_path, clock, 18, owner=False)
    assert provider.requests[1].tools
