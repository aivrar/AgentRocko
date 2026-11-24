"""Explicit cleanup verification cannot dispatch work or forgive missing ownership."""
from dataclasses import replace
from types import SimpleNamespace
import time

import pytest

from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable, operation_stream_id
from agent_rocko.orchestration_workflow_runtime import (
    BoundedWorkflowRuntime, WorkflowRuntimeCleanupRequired, _digest,
)
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _accepted, _clear, _release, _request, _stop, _until
from .test_orchestration_workflow_services import _context, _invoke, _ok, _registry


def terminal(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    runtime = BoundedWorkflowRuntime(scenario.controller)
    runtime._record_failure(scenario.workflow_id, 'fixture_cleanup_failure', cleanup=True)
    operation = scenario.controller.read(scenario.workflow_id)['current_operation_id']
    scenario.controller._observed[operation] = 'cleanup_failed'
    return scenario, runtime, operation


def proofs(runtime, workflow_id):
    journal = runtime.controller._journal(workflow_id)
    return runtime.store.read_stream(operation_stream_id(runtime.controller.session,
                                                        journal.operation_id + '-cleanup'))


def test_postrelease_failure_can_be_verified_then_complete_without_repeating_work(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    real_view = scenario.broker.lease_view

    def failed_read(lease_id):
        view = real_view(lease_id)
        if view.receipt.request.workload_id == 'workflow-coordinator' and view.status == 'released':
            return SimpleNamespace(status='cleanup_required', receipt=view.receipt)
        return view

    try:
        with monkeypatch.context() as patch:
            patch.setattr(scenario.broker, 'lease_view', failed_read)
            runtime.start()
            runtime.submit(scenario.workflow_id, 'original-run')
            _until(lambda: runtime.snapshot()['state'] == 'cleanup_required')
            _stop(runtime, clean=False)
        before = scenario.counts().copy()
        events = scenario.broker.events()
        journal_before = scenario.controller._journal(scenario.workflow_id).snapshot()
        assert runtime.recover_cleanup(scenario.workflow_id)['recovered']
        assert runtime.snapshot()['clean']
        assert scenario.broker.events() == events
        assert scenario.controller._journal(scenario.workflow_id).snapshot() == journal_before
        assert not runtime.recover_cleanup(scenario.workflow_id)['recovered']
        proof, = proofs(runtime, scenario.workflow_id)
        assert proof.event_type == 'workflow.cleanup_verified'
        assert proof.payload['work_executed'] is False
        assert proof.payload['resources_released'] is False
        runtime.start()
        _accepted(runtime, scenario.workflow_id)
        _stop(runtime)
        assert scenario.counts() == before
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


def test_clear_resources_reconcile_historical_observation_and_keep_failure(tmp_path):
    scenario, runtime, operation = terminal(tmp_path)
    saved = scenario.controller._journal(scenario.workflow_id).snapshot()
    before = scenario.counts().copy()
    assert scenario.controller.read(scenario.workflow_id)['resource_status'] == 'cleanup_required'
    assert runtime.recover_cleanup(scenario.workflow_id)['recovered']
    assert scenario.controller.read(scenario.workflow_id)['resource_status'] == 'clear'
    assert scenario.controller._journal(scenario.workflow_id).snapshot() == saved
    assert runtime.snapshot()['failures'] == ['fixture_cleanup_failure']
    assert scenario.counts() == before


def test_live_reservation_requires_cleanup_before_verification(tmp_path):
    scenario, runtime, _ = terminal(tmp_path)
    receipt = scenario.broker.admit(_request(scenario, scenario.workflow_id), now_ns=time.time_ns()).receipt
    try:
        with pytest.raises(WorkflowRuntimeCleanupRequired, match='reservation'):
            runtime.recover_cleanup(scenario.workflow_id)
        assert scenario.broker.lease_view(receipt.lease_id).status == 'active'
        assert runtime.snapshot()['state'] == 'cleanup_required'
        assert not proofs(runtime, scenario.workflow_id)
    finally:
        _release(scenario.broker, receipt)
    assert runtime.recover_cleanup(scenario.workflow_id)['recovered']


@pytest.mark.parametrize('kind', ['job', 'driver', 'operation'])
def test_held_execution_owner_blocks_cleanup_acknowledgement(tmp_path, kind):
    scenario, runtime, operation = terminal(tmp_path)
    journal = runtime.controller._journal(scenario.workflow_id)
    key = {'job': 'workflow-job-' + _digest(journal.stream_id)[:32],
           'driver': 'workflow-driver-' + _digest(journal.workflow_id + journal.stream_id),
           'operation': 'recursive-supervisor-' + _digest(scenario.fabric._operation_authority(operation).stream_id)}[kind]
    with runtime.store.acquire_execution_lease(key):
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            runtime.recover_cleanup(scenario.workflow_id)
    assert runtime.snapshot()['state'] == 'cleanup_required'
    assert not proofs(runtime, scenario.workflow_id)
    assert runtime.recover_cleanup(scenario.workflow_id)['recovered']


def test_receipt_mismatch_and_failed_audit_keep_latch(tmp_path, monkeypatch):
    scenario, runtime, operation = terminal(tmp_path)
    actual = scenario.broker.lease_view
    lease_id = scenario.fabric.operation(operation)['operation']['workloads'][0]['lease_id']
    def wrong_fence(key):
        view = actual(key)
        return SimpleNamespace(status=view.status, receipt=replace(view.receipt,
            fencing_token=view.receipt.fencing_token+1)) if key == lease_id else view
    with monkeypatch.context() as patch:
        patch.setattr(scenario.broker, 'lease_view', wrong_fence)
        with pytest.raises(ValueError, match='receipt mismatch'):
            runtime.recover_cleanup(scenario.workflow_id)
    with monkeypatch.context() as patch:
        def failed_append(**kwargs):
            raise OSError('audit unavailable')
        patch.setattr(runtime.store, 'append_command', failed_append)
        with pytest.raises(OSError, match='audit unavailable'):
            runtime.recover_cleanup(scenario.workflow_id)
    assert runtime.snapshot()['state'] == 'cleanup_required'
    assert scenario.controller._observed[operation] == 'cleanup_failed'
    assert not proofs(runtime, scenario.workflow_id)


def test_wrong_workflow_and_unattributed_failure_cannot_clear_runtime(tmp_path):
    scenario, runtime, _ = terminal(tmp_path)
    with pytest.raises(WorkflowRuntimeCleanupRequired, match='does not own'):
        runtime.recover_cleanup('another-workflow')
    runtime._record_failure(None, 'unattributed_failure', cleanup=True)
    assert runtime.recover_cleanup(scenario.workflow_id)['recovered']
    assert runtime.snapshot()['state'] == 'cleanup_required'
    with pytest.raises(RuntimeError, match='requires cleanup'):
        runtime.start()


def test_recovery_api_checks_permission_and_resumes_only_after_proof(tmp_path):
    scenario, runtime, _ = terminal(tmp_path)
    registry = _registry(scenario, runtime)
    payload = {'action': 'recover_workflow', 'workflow_id': scenario.workflow_id}
    denied = _invoke(registry, 'orchestrators.manage', payload,
                     _context(principal='capsule/workflow-wa'))
    assert not denied.ok
    assert not proofs(runtime, scenario.workflow_id)
    before = scenario.counts().copy()
    try:
        result = _ok(_invoke(registry, 'orchestrators.manage', payload))
        assert result['dispatch']['state'] == 'running'
        assert not result['dispatch'].get('recovery_required', False)
        _ok(_invoke(registry, 'orchestrators.manage', payload))
        assert len(proofs(runtime, scenario.workflow_id)) == 1
    finally:
        _stop(runtime)
    assert scenario.counts() == before


def test_nonterminal_workflow_is_not_completed_by_recovery(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    runtime._record_failure(scenario.workflow_id, 'fixture', cleanup=True)
    with pytest.raises(WorkflowRuntimeCleanupRequired, match='unfinished'):
        runtime.recover_cleanup(scenario.workflow_id)
    assert scenario.controller.read(scenario.workflow_id)['status'] == 'ready'
    assert not scenario.counts() and not proofs(runtime, scenario.workflow_id)


def test_failed_proof_lock_release_preserves_cleanup_observations(tmp_path, monkeypatch):
    scenario, runtime, operation = terminal(tmp_path)
    journal = runtime.controller._journal(scenario.workflow_id)
    key = 'workflow-job-' + _digest(journal.stream_id)[:32]
    acquire = runtime.store.acquire_execution_lease

    class ReleaseFailure:
        def __init__(self, lease):
            self.lease = lease
        def __exit__(self, *args):
            self.lease.__exit__(*args)
            raise RuntimeError('fixture unlock failed')

    with monkeypatch.context() as patch:
        patch.setattr(runtime.store, 'acquire_execution_lease',
                      lambda name: ReleaseFailure(acquire(name)) if name == key else acquire(name))
        with pytest.raises(RuntimeError, match='unlock failed'):
            runtime.recover_cleanup(scenario.workflow_id)
    assert runtime.snapshot()['state'] == 'cleanup_required'
    assert scenario.controller._observed[operation] == 'cleanup_failed'
    assert not proofs(runtime, scenario.workflow_id)
    assert runtime.recover_cleanup(scenario.workflow_id)['recovered']


def test_expired_request_during_verification_does_not_acknowledge_cleanup(tmp_path):
    scenario, runtime, operation = terminal(tmp_path)
    calls = []
    def check():
        calls.append(True)
        if len(calls) == 3:
            raise RuntimeError('request expired')
    with pytest.raises(RuntimeError, match='request expired'):
        runtime.recover_cleanup(scenario.workflow_id, admission_check=check)
    assert len(calls) == 3
    assert runtime.snapshot()['state'] == 'cleanup_required'
    assert scenario.controller._observed[operation] == 'cleanup_failed'
    assert not proofs(runtime, scenario.workflow_id)
