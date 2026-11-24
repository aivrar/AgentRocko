"""Pause admission between completed stages, retaining outputs and the deadline."""
from collections import Counter

import pytest

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('resume_mode', ['normal', 'intent_only', 'cancel'])
def test_pause_at_completed_stage_stops_next_admission_and_keeps_saved_work(tmp_path, monkeypatch, resume_mode):
    env = _Scenario(tmp_path, mode='approved')
    env.create(max_workers=1)
    release = RecursiveOperationSupervisor._release
    paused = []

    def pause_after_release(supervisor, state, *, reason):
        release(supervisor, state, reason=reason)
        if reason == 'workload_completed' and not paused:
            paused.append(state.workload_id)
            env.control('pause')

    monkeypatch.setattr(RecursiveOperationSupervisor, '_release', pause_after_release)
    result = env.run()
    assert result['status'] == 'paused', result
    assert len(paused) == 1 and sum(env.counts().values()) == 1
    assert not env.reviewer.requests
    saved = env.controller._journal(env.workflow_id).snapshot()
    original_deadline_start = saved['rounds'][0]['created_at_ns']
    completed_output = result['outputs'][paused[0]]
    _clear(env.broker)
    restored = OrchestrationWorkflowController(env.fabric)
    if resume_mode == 'intent_only':
        # Simulate stopping after the durable intent but before the H3 control.
        restored._journal(env.workflow_id).control('resume', command_id='resume-intent-only')
    else:
        restored.control(workflow_id=env.workflow_id,
            action='cancel' if resume_mode == 'cancel' else 'resume', command_id='restore-control')
    resumed = env.run(controller=restored)
    assert resumed['status'] == ('cancelled' if resume_mode == 'cancel' else 'accepted'), resumed
    assert env.counts()[paused[0]] == 1
    if resume_mode == 'cancel':
        assert sum(env.counts().values()) == 1
    else:
        assert set(env.counts().values()) == {1}
        assert resumed['outputs'][paused[0]] == completed_output
    assert restored._journal(env.workflow_id).snapshot()['rounds'][0]['created_at_ns'] == original_deadline_start
    _clear(env.broker)
