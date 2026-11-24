"""Phase budgets are explicit, durable, bounded, and visible to planners."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent_rocko.mediated_application_services import _typed_request
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner, host_feedback_version_for_binding
from agent_rocko.orchestration_workflow_plan import plan_sha256
from .test_task_workspace_authorization import setup_task
from .test_orchestration_workflow_runtime import _clear
from .test_mediated_task_budget import _AdvancingProvider, _compose, _environment, _request, _events, _one, clock, NS


def _specs(env):
    return deepcopy(env.controller._journal('workspace-task').snapshot()['config']['original_workloads'])


def test_new_catalog_exposes_budget_without_changing_old_schema():
    old = _typed_request('application.orchestrators.create_workflow', 'capsule/rocko', discovery_version=90)
    new = _typed_request('application.orchestrators.create_workflow', 'capsule/rocko', discovery_version=91)
    old_properties = old['schema']['properties']['workloads']['items']['properties']
    new_properties = new['schema']['properties']['workloads']['items']['properties']
    assert 'task_budget_seconds' not in old_properties
    assert new_properties['task_budget_seconds']['minimum'] == 1
    assert new_properties['task_budget_seconds']['maximum'] == 900


def test_new_feedback_describes_budget_timing_without_changing_old_bindings(tmp_path):
    env = _environment(tmp_path)
    old = replace(env.binding, policy_version='2.115.0')
    assert host_feedback_version_for_binding(old) == 6
    assert host_feedback_version_for_binding(replace(env.binding, policy_version='2.116.0')) == 7
    assert host_feedback_version_for_binding(env.binding) == 10  # tfix1: the current feedback version is 10
    budget = SimpleNamespace(feedback_started_ns=0, deadline_ns=600 * NS,
                             feedback_parent_deadline_ns=900 * NS)
    old_note = MediatedModelToolTurnRunner._execution_host_note(
        {'feedback_version': 6}, 1, 8, 64, budget, [], 11)
    new_note = MediatedModelToolTurnRunner._execution_host_note(
        {'feedback_version': 7}, 1, 8, 64, budget, [], 11)
    assert 'initial resource admission' not in old_note.content
    assert 'starts after initial resource admission' in new_note.content
    assert 'Later provider or model-slot waits and tools consume the phase budget' in new_note.content
    line_note = MediatedModelToolTurnRunner._execution_host_note(
        {'feedback_version': 8}, 1, 8, 64, budget, [], 11)
    assert 'Time in line for a busy model slot does not consume the phase budget' in line_note.content
    assert 'Later provider or model-slot waits' not in line_note.content


@pytest.mark.parametrize('value', [True, 0, 86401, 1.5, '600', None])
def test_invalid_phase_budget_is_rejected_before_dispatch(tmp_path, monkeypatch, value):
    env = setup_task(tmp_path, monkeypatch)
    specs = _specs(env)
    next(x for x in specs if x['workload_id'] == 'edit')['task_budget_seconds'] = value
    with pytest.raises(ValueError, match='task_budget_seconds'):
        env.controller.preview_context(owner_capsule_id='owner', workloads=specs)
    assert not env.worker.requests and not env.reviewer.requests


def test_phase_budget_preview_validation_and_actual_runner(tmp_path, monkeypatch):
    import agent_rocko.orchestrator_fabric as fabric_module
    env = setup_task(tmp_path, monkeypatch)
    original = env.controller._journal('workspace-task').snapshot()['config']
    env.fabric.harness.runtime.resource_governor.lease_duration_ns = 900 * NS
    specs = _specs(env)
    edit = next(x for x in specs if x['workload_id'] == 'edit')
    edit['task_budget_seconds'] = 600
    policy = {**original['policy'], 'deadline_seconds': 900}
    continuation = {'origin': original['original_request']['origin']}
    preview = env.controller.preview_context(owner_capsule_id='owner', workloads=specs,
        policy=policy, _continuation=continuation)
    row = next(x for x in preview['workloads'] if x['workload_id'] == 'edit')
    assert row['execution_limits']['mediated_task_budget_seconds'] == 600
    with pytest.raises(ValueError, match='workflow deadline'):
        env.controller.preview_context(owner_capsule_id='owner', workloads=specs,
            policy={**policy, 'deadline_seconds': 599}, _continuation=continuation)
    env.fabric.harness.runtime.resource_governor.lease_duration_ns = 599 * NS
    # Source307b (A1): each round's steps get a lease sized to the workflow's limit plus a minute, so a shorter
    # configured lease no longer refuses the plan.
    env.controller.preview_context(owner_capsule_id='owner', workloads=specs,
        policy=policy, _continuation=continuation)
    # Source307b: on the catch-all a lead-set budget past 900 s is accepted (the run caps it); a set limit bounds it.
    long = deepcopy(specs)
    next(x for x in long if x['workload_id'] == 'edit')['task_budget_seconds'] = 5000
    unset = {key: value for key, value in policy.items() if key != 'deadline_seconds'}
    env.controller.preview_context(owner_capsule_id='owner', workloads=long, policy=unset,
        _continuation=continuation)
    with pytest.raises(ValueError, match='workflow deadline'):
        env.controller.preview_context(owner_capsule_id='owner', workloads=long,
            policy={**unset, 'deadline_seconds': 1800}, _continuation=continuation)
    env.fabric.harness.runtime.resource_governor.lease_duration_ns = 900 * NS
    assert plan_sha256(specs) != plan_sha256(original['original_workloads'])
    env.controller.create(workflow_id='budgeted-task', owner_capsule_id='owner', workloads=specs,
        policy=policy, command_id='create-budgeted', _continuation=continuation)
    assert next(x for x in env.controller._journal('budgeted-task').snapshot()['config']['original_workloads']
                if x['workload_id'] == 'edit')['task_budget_seconds'] == 600
    observed = []
    compose = fabric_module.compose_mediated_harness_operation
    def spy(*args, **kwargs):
        composition = compose(*args, **kwargs)
        observed.append(composition.runner.task_budget_ns)
        return composition
    with patch.object(fabric_module, 'compose_mediated_harness_operation', side_effect=spy):
        result = env.controller.run(workflow_id='budgeted-task', run_id='budgeted-run')
    assert result['status'] == 'accepted', result
    assert 600 * NS in observed
    _clear(env.broker)


@pytest.mark.parametrize('lead_budget', [None, 900, 'catch-all'])
def test_a_step_budget_comes_from_the_workflows_remaining_time(tmp_path, monkeypatch, lead_budget):
    # Source297 (auditor 090500 B; run PR5T2's research stopped at a fixed 300 s): unset, each step gets an equal
    # share of what's left with the stages after it; a budget the lead set is capped by what's left.
    # Source307b: on the catch-all a step gets at least 3 x its allowance (600 s start value), within what's left,
    # and what's left is the grown catch-all as soon as the round is prepared. A set ceiling keeps the plain share.
    import time
    import agent_rocko.orchestrator_fabric as fabric_module
    from agent_rocko.orchestration_workflow import catch_all_of
    env = setup_task(tmp_path, monkeypatch)
    original = env.controller._journal('workspace-task').snapshot()['config']
    env.fabric.harness.runtime.resource_governor.lease_duration_ns = 900 * NS
    specs = _specs(env)
    if type(lead_budget) is int:
        next(x for x in specs if x['workload_id'] == 'edit')['task_budget_seconds'] = lead_budget
    policy = {**original['policy'], 'deadline_seconds': 900}
    if lead_budget == 'catch-all':
        policy = {key: value for key, value in original['policy'].items() if key != 'deadline_seconds'}
        # Each step reads the allowance its round froze (650 s here), not one looked up again when it runs.
        monkeypatch.setattr(env.fabric, 'step_allowances',
                            lambda owner, workloads, **_: {str(spec['workload_id']): 650 for spec in workloads})
    env.controller.create(workflow_id='shared-time', owner_capsule_id='owner', workloads=specs, policy=policy,
        command_id='create-shared-time', _continuation={'origin': original['original_request']['origin']})
    observed, compose = [], fabric_module.compose_mediated_harness_operation
    def spy(*args, **kwargs):
        composition = compose(*args, **kwargs)
        observed.append((args[4].workload_id, composition.runner.task_budget_ns // NS, time.time_ns()))
        return composition
    allowances, budget = [], fabric_module.step_task_budget
    def budget_spy(*args, **kwargs):
        allowances.append(kwargs.get('allowance'))
        return budget(*args, **kwargs)
    started = time.time_ns()
    with patch.object(fabric_module, 'compose_mediated_harness_operation', side_effect=spy),             patch.object(fabric_module, 'step_task_budget', side_effect=budget_spy):
        result = env.controller.run(workflow_id='shared-time', run_id='shared-time-run')
    assert result['status'] == 'accepted', result
    # The 3 x allowance floor is passed on the catch-all only (the round's frozen 650 s).
    assert set(allowances) == ({650} if lead_budget == 'catch-all' else {None})
    assert observed and 300 not in [seconds for _, seconds, _ in observed]
    limit = catch_all_of(env.controller._journal('shared-time').snapshot())['seconds']
    assert (limit > 1800) is (lead_budget == 'catch-all')
    for workload_id, seconds, at in observed:
        left_most = limit - (at - started) // 10**9
        later = fabric_module._later_stages(specs, workload_id)
        share = (left_most if workload_id == 'edit' and type(lead_budget) is int
                 else min(left_most, max(left_most // (1 + later), 3 * 650))
                 if lead_budget == 'catch-all' else left_most // (1 + later))  # a set ceiling: the plain share
        assert share - 3 <= seconds <= share, (workload_id, seconds, share, later)
    _clear(env.broker)


def test_budget_allows_productive_400_seconds_without_sleep(tmp_path, clock):
    env = _environment(tmp_path, lease_seconds=900)
    provider = _AdvancingProvider(env.binding.route, [('Finished.', ())], clock, [400 * NS])
    result = _compose(env, provider, seconds=600).runner.run(_request())
    assert result.final_result.content == 'Finished.'
    assert len(provider.requests) == 1


def test_default_budget_still_stops_a_400_second_call(tmp_path, clock):
    env = _environment(tmp_path, lease_seconds=900)
    provider = _AdvancingProvider(env.binding.route, [('Too late.', ())], clock, [400 * NS])
    with pytest.raises(ModelProviderError) as error:
        _compose(env, provider).runner.run(_request())
    assert error.value.code == 'task_timeout'
    assert len(provider.requests) == 1


def test_elapsed_time_before_runner_start_does_not_spend_phase_budget(tmp_path, clock):
    env = _environment(tmp_path, lease_seconds=900)
    clock.advance(400 * NS)
    provider = _AdvancingProvider(env.binding.route, [('Finished.', ())], clock, [0])
    assert _compose(env, provider, seconds=600).runner.run(_request()).final_result.content == 'Finished.'
    budget = _one(_events(env), 'mediated_model_turn.budget_started').payload
    assert budget['started_at_ns'] == clock.wall
    assert budget['deadline_ns'] - budget['started_at_ns'] == 600 * NS
