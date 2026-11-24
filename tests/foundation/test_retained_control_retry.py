"""Lifecycle retries preserve the exact command without repeating old controls."""

import pytest

from agent_rocko.durable_agent_graph import DurableAgentGraphConflict
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry, _invoke, _ok, MANAGE
from .test_durable_agent_graph import _authority, _root_and_child, _request, _budget
from agent_rocko.global_resource_broker import GlobalResourceBroker


def test_service_retry_keeps_later_state_and_rejects_changed_command(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    registry = _registry(scenario)
    fabric = scenario.fabric
    command = {'action': 'transition', 'capsule_id': 'workflow-wa',
               'status': 'paused', 'checkpoint_id': None, 'command_id': 'pause-once'}
    _ok(_invoke(registry, MANAGE, command))
    first = fabric.agent_graph.snapshot()
    _ok(_invoke(registry, MANAGE, command))
    assert fabric.agent_graph.snapshot() == first
    wake = {**command, 'status': 'active', 'command_id': 'wake-once'}
    _ok(_invoke(registry, MANAGE, wake))
    resumed = fabric.agent_graph.snapshot()
    # A lost pause response cannot pause the agent again after a later wake.
    _ok(_invoke(registry, MANAGE, command))
    _ok(_invoke(registry, MANAGE, wake))
    assert fabric.agent_graph.snapshot() == resumed
    assert fabric._retained_capsule('workflow-wa').status == 'active'
    for changes in ({'status': 'cancelled'}, {'capsule_id': 'workflow-wb'},
                    {'checkpoint_id': 'different-checkpoint'}):
        assert _invoke(registry, MANAGE, {**command, **changes}).status != 200
        assert fabric.agent_graph.snapshot() == resumed


def test_passivation_retry_after_restart_does_not_touch_new_work(tmp_path):
    broker = GlobalResourceBroker(tmp_path / 'resource.sqlite3', _budget())
    graph = _authority(tmp_path, broker)
    before = _root_and_child(graph).snapshot
    args = dict(expected_graph_revision=before.revision, expected_capsule_revision=0,
                observed_at_ns=12_000_000_000, checkpoint_id='checkpoint-1',
                command_id='passivate-once')
    parked = graph.transition_capsule('child-1', 'passivated', **args).snapshot
    graph.transition_capsule('child-1', 'active', expected_graph_revision=parked.revision,
        expected_capsule_revision=1, observed_at_ns=13_000_000_000,
        checkpoint_id='checkpoint-1', command_id='wake-once')
    graph = _authority(tmp_path, broker)
    request = _request(request_id='new-work', workload_id='new-work', owner='child-1', priority=10)
    admitted = broker.admit(request, now_ns=request.submitted_at_ns)
    assert admitted.receipt is not None
    try:
        active = graph.snapshot()
        assert graph.transition_capsule('child-1', 'passivated', **args).snapshot == active
        assert broker.active_leases()
        with pytest.raises(DurableAgentGraphConflict, match='active global'):
            graph.transition_capsule('child-1', 'passivated',
                expected_graph_revision=active.revision, expected_capsule_revision=2,
                observed_at_ns=14_000_000_000, checkpoint_id='checkpoint-2', command_id='new-passivation')
        # A changed command still conflicts even though a receipt exists.
        with pytest.raises(DurableAgentGraphConflict):
            graph.transition_capsule('child-1', 'passivated', **{**args, 'checkpoint_id': 'changed'})
        assert graph.snapshot() == active
    finally:
        broker.release(lease_id=admitted.receipt.lease_id,
            fencing_token=admitted.receipt.fencing_token, owner_instance_id='child-1',
            operation_id='operation-1', now_ns=15_000_000_000, reason='completed')
