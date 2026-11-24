"""A workflow read uses one current operation observation per round."""
from collections import Counter
from copy import deepcopy

import pytest

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime

from .test_orchestration_workflow import _Scenario


@pytest.mark.parametrize('mode', ['approved', 'repair'])
def test_projection_reads_each_round_once(tmp_path, monkeypatch, mode):
    scenario = _Scenario(tmp_path, mode=mode)
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    before = scenario.controller.read(scenario.workflow_id)
    reads = []
    original = scenario.fabric.operation
    def observed(operation_id):
        reads.append(operation_id)
        return original(operation_id)
    monkeypatch.setattr(scenario.fabric, 'operation', observed)
    after = scenario.controller.read(scenario.workflow_id)
    assert after == before
    assert Counter(reads) == Counter({row['operation_id']: 1 for row in after['rounds']})


@pytest.mark.parametrize('field', ['owner_capsule_id', 'operation_id'])
def test_projection_reused_operation_still_checks_owner_and_identity(tmp_path, monkeypatch, field):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    original = scenario.fabric.operation
    def crossed(operation_id):
        result = deepcopy(original(operation_id))
        result['operation'][field] = 'crossed-identity'
        return result
    monkeypatch.setattr(scenario.fabric, 'operation', crossed)
    with pytest.raises(ValueError, match='owner|identity'):
        scenario.controller.read(scenario.workflow_id)


@pytest.mark.parametrize('mode', ['approved', 'repair'])
def test_completion_uses_one_verified_workflow_observation(tmp_path, monkeypatch, mode):
    scenario = _Scenario(tmp_path, mode=mode)
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = scenario.controller._journal(scenario.workflow_id)
    public = scenario.controller.read(scenario.workflow_id)
    expected = {key: public[key] for key in (
        'schema_version', 'workflow_id', 'owner_capsule_id', 'status',
        'reason', 'current_operation_id',
    )}
    expected['round_count'] = len(public['rounds'])
    reads = []
    original = runtime.store.read_stream

    def observed(stream_id, **kwargs):
        if stream_id == journal.stream_id:
            reads.append(stream_id)
        return original(stream_id, **kwargs)

    monkeypatch.setattr(runtime.store, 'read_stream', observed)
    assert runtime._completion_material(journal) == expected
    assert reads == [journal.stream_id]


@pytest.mark.parametrize('blocker', ['cleanup_failed', 'child_resources'])
def test_completion_observation_retains_cleanup_checks(tmp_path, monkeypatch, blocker):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    public = scenario.run()
    assert public['status'] == 'accepted'
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = scenario.controller._journal(scenario.workflow_id)
    if blocker == 'cleanup_failed':
        scenario.controller._observed[public['current_operation_id']] = 'cleanup_failed'
    else:
        monkeypatch.setattr(runtime.nested, 'terminal_children_clear', lambda config: False)
    assert runtime._completion_material(journal) is None


@pytest.mark.parametrize('mode', ['approved', 'repair'])
def test_directory_reads_each_workflow_stream_once_without_changing_results(tmp_path, monkeypatch, mode):
    scenario = _Scenario(tmp_path, mode=mode)
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    runtime = BoundedWorkflowRuntime(scenario.controller)
    expected = runtime.discover_page()
    journal = scenario.controller._journal(scenario.workflow_id)
    original = runtime.store.read_stream
    before = original(journal.stream_id)
    provider_calls = scenario.counts()
    reads = []

    def observed(stream_id, **kwargs):
        if stream_id == journal.stream_id:
            reads.append(stream_id)
        return original(stream_id, **kwargs)

    monkeypatch.setattr(runtime.store, 'read_stream', observed)
    assert runtime.discover_page() == expected
    assert reads == [journal.stream_id]
    assert original(journal.stream_id) == before
    assert scenario.counts() == provider_calls
