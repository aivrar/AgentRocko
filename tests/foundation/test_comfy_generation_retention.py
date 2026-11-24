"""Unresolved native jobs own their recovery proof, independent of command churn."""
import time

import pytest

from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict, PrivateWorkerComfyInstanceProvider
from agent_rocko.private_worker_lifecycle import (
    PrivateWorkerConflict, PrivateWorkerIntegrityError, PrivateWorkerLifecycleAuthority,
)
from .test_comfy_api import WORKFLOW
from .test_comfy_retired_generation_recovery import retired_run  # noqa: F401


def _holds(lifecycle):
    with lifecycle._connection() as connection:
        return connection.execute('SELECT * FROM private_worker_generation_holds').fetchall()


@pytest.mark.parametrize('monitor', [False, True])
def test_command_pruning_and_restart_preserve_old_job_proof_and_successor(retired_run, monkeypatch, monitor):  # noqa: F811
    runtime, state, resources, _, containment, lifecycle, original, start = retired_run
    runtime.cancel('old-job')
    assert lifecycle.stop_worker(original.worker_id).cleanup_verified
    monkeypatch.setattr('agent_rocko.private_worker_lifecycle.MAX_PRIVATE_WORKER_COMMANDS', 2)
    successor = start('successor')  # Three normal commands prune the old stop.
    with lifecycle._connection() as connection:
        assert connection.execute('SELECT COUNT(*) FROM private_worker_commands').fetchone()[0] == 2
        assert not connection.execute("SELECT 1 FROM private_worker_commands WHERE command_id LIKE 'stop-complete%'").fetchall()
    reopened = PrivateWorkerLifecycleAuthority(lifecycle.database_path, containment=containment,
        build_id=lifecycle.build_id, instance_id=lifecycle.instance_id)
    reopened.integrity_check()
    successor = reopened.get(successor.worker_id)  # Startup intentionally demotes old readiness.
    assert successor.state == "reserved"
    runtime.instances = PrivateWorkerComfyInstanceProvider(reopened)
    runtime._admit_resource_lease('successor-job', observed_at_ns=time.time_ns())
    successor_lease = resources.get('successor-job')
    processes = containment.active()
    def no_native(_instance):
        raise AssertionError('Recovery must not call the successor')
    runtime.client_factory = runtime.resource_client_factory = no_native
    if monitor:
        assert runtime.reconcile_resource_operation('old-job')['outcome'] == 'released'
    else:
        runtime.refresh('old-job')
    assert runtime.operation('old-job').state == 'cancelled'
    assert resources.get('old-job').status == 'released'
    assert _holds(reopened) == []
    assert reopened.get(successor.worker_id) == successor
    assert containment.active() == processes and resources.get('successor-job') == successor_lease
    assert state.prompt_count == 1
    resources.release('successor-job', reason='test-complete', now_ns=time.time_ns())


def test_reference_capacity_refuses_before_native_submit_and_keeps_existing_job(retired_run, monkeypatch):  # noqa: F811
    runtime, state, resources, _, _, lifecycle, original, _ = retired_run
    monkeypatch.setattr('agent_rocko.private_worker_lifecycle.MAX_PRIVATE_WORKER_GENERATION_HOLDS', 1)
    before = _holds(lifecycle)
    with pytest.raises(ComfyWorkflowConflict, match='reference limit'):
        runtime.submit(WORKFLOW, operation_id='refused', owner_id='owner', idempotency_key='refused')
    assert state.prompt_count == 1 and runtime.operation('refused').state == 'failed'
    assert resources.get('refused').status == 'released'
    assert resources.get('old-job').status == 'active'
    assert _holds(lifecycle) == before
    assert lifecycle.get(original.worker_id).generation == original.generation


def test_generation_references_are_idempotent_exact_and_independently_released(retired_run):  # noqa: F811
    runtime, _, _, _, _, lifecycle, original, start = retired_run
    lifecycle.retain_generation('other-job', original.worker_id, expected_generation=original.generation)
    lifecycle.retain_generation('other-job', original.worker_id, expected_generation=original.generation)
    with pytest.raises(PrivateWorkerConflict, match='different identity'):
        lifecycle.retain_generation('other-job', original.worker_id, expected_generation=original.generation + 1)
    lifecycle.stop_worker(original.worker_id)
    start('successor')
    runtime.refresh('old-job')
    assert len(_holds(lifecycle)) == 1
    assert lifecycle.confirmed_retired_generation(original.worker_id, expected_generation=original.generation)
    lifecycle.release_generation('other-job')
    lifecycle.release_generation('other-job')
    assert not _holds(lifecycle)


def test_tampered_proof_refuses_without_releasing_old_job(retired_run):  # noqa: F811
    runtime, _, resources, _, _, lifecycle, original, start = retired_run
    lifecycle.stop_worker(original.worker_id)
    successor = start('successor')
    with lifecycle._connection() as connection:
        connection.execute("UPDATE private_worker_generation_holds SET stopped_snapshot_json=x'7b7d'")
    with pytest.raises(PrivateWorkerIntegrityError):
        runtime.refresh('old-job')
    assert resources.get('old-job').status == 'active'
    assert lifecycle.get(successor.worker_id) == successor


def test_version_two_state_migrates_preserving_worker_identity_and_command_history(retired_run):  # noqa: F811
    _, _, _, _, containment, lifecycle, original, _ = retired_run
    with lifecycle._connection() as connection:
        commands = list(connection.execute('SELECT * FROM private_worker_commands ORDER BY command_id'))
        connection.execute('DROP TABLE private_worker_generation_holds')
        connection.execute('UPDATE private_worker_metadata SET schema_version=2')
        connection.execute('PRAGMA user_version=2')
    reopened = PrivateWorkerLifecycleAuthority(lifecycle.database_path, containment=containment,
        build_id=lifecycle.build_id, instance_id=lifecycle.instance_id)
    restored = reopened.get(original.worker_id)
    assert restored.worker_id == original.worker_id and restored.generation == original.generation
    assert restored.process == original.process and restored.definition == original.definition
    assert restored.state == "reserved"  # Existing restart readiness requalification.
    with reopened._connection() as connection:
        assert list(connection.execute('SELECT * FROM private_worker_commands ORDER BY command_id')) == commands
    reopened.integrity_check()
    assert _holds(reopened) == []  # No invented proof for older records.


def test_interrupted_resource_release_leaves_reconcilable_terminal_job_without_proof_leak(retired_run, monkeypatch):  # noqa: F811
    runtime, _, resources, _, _, lifecycle, original, start = retired_run
    lifecycle.stop_worker(original.worker_id)
    successor = start('successor')
    release = resources.release
    def interrupted(*args, **kwargs):
        raise OSError('simulated resource-store interruption')
    monkeypatch.setattr(resources, 'release', interrupted)
    with pytest.raises(OSError, match='simulated'):
        runtime.refresh('old-job')
    assert runtime.operation('old-job').state == 'failed'  # Persisted before cleanup.
    assert resources.get('old-job').status == 'active' and not _holds(lifecycle)
    monkeypatch.setattr(resources, 'release', release)
    assert runtime.reconcile_resource_operation('old-job')['outcome'] == 'released'
    assert resources.get('old-job').status == 'released' and not _holds(lifecycle)
    assert lifecycle.get(successor.worker_id) == successor
