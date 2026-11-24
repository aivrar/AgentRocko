"""Native completion releases a recovery slot without silently collecting media."""
import time

import pytest

from .test_comfy_api import WORKFLOW
from .test_comfy_generation_retention import _holds
from .test_comfy_retired_generation_recovery import retired_run  # noqa: F401
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict, ComfyWorkflowRuntime, _clone
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore


def _finish_native(state, prompt_id, *, kind='completed'):
    state.running = []
    state.pending = []
    state.history[prompt_id] = {
        'status': {'completed': kind == 'completed', 'messages': [] if kind == 'completed' else
                   [['execution_interrupted' if kind == 'cancelled' else 'execution_error', {'prompt_id': prompt_id}]]},
        'outputs': {'2': {'images': [{'filename': 'result.png', 'subfolder': '', 'type': 'output'}]}},
    }


@pytest.mark.parametrize('kind', ['failed', 'cancelled'])
def test_monitor_persists_confirmed_failure_and_cancellation_then_frees_proof(retired_run, monkeypatch, kind):  # noqa: F811
    runtime, state, resources, _, _, lifecycle, _, _ = retired_run
    monkeypatch.setattr('agent_rocko.private_worker_lifecycle.MAX_PRIVATE_WORKER_GENERATION_HOLDS', 1)
    for number in range(3):
        operation_id = 'old-job' if number == 0 else f'uncollected-{number}'
        if number:
            state.prompt_ids = [f'prompt-{number}']
            runtime.submit(WORKFLOW, operation_id=operation_id, owner_id='owner', idempotency_key=operation_id)
        assert len(_holds(lifecycle)) == 1
        if kind == 'cancelled':
            runtime.cancel(operation_id)
        _finish_native(state, runtime.operation_store.load(operation_id).document['prompt_id'], kind=kind)
        result = runtime.reconcile_active_resource_operations()
        assert result['retained_on_error'] == 0
        assert resources.get(operation_id).status == 'released'
        assert _holds(lifecycle) == []
        operation = runtime.operation(operation_id)
        assert operation.state == kind
        assert runtime.operation_store.load(operation_id).document['artifact_ids'] == []
    assert state.prompt_count == 3


def test_interrupted_h2_release_reuses_saved_native_observation(retired_run, monkeypatch):  # noqa: F811
    runtime, state, resources, _, _, lifecycle, _, _ = retired_run
    _finish_native(state, runtime.operation_store.load('old-job').document['prompt_id'], kind='failed')
    release = resources.release
    def interrupted(*args, **kwargs):
        raise OSError('simulated release interruption')
    monkeypatch.setattr(resources, 'release', interrupted)
    with pytest.raises(OSError, match='simulated release'):
        runtime.reconcile_resource_operation('old-job')
    assert resources.get('old-job').status == 'active'
    assert _holds(lifecycle) == []
    monkeypatch.setattr(resources, 'release', release)
    def no_repeat(_instance):
        raise AssertionError('saved terminal resource truth must survive an unavailable endpoint')
    runtime.resource_client_factory = no_repeat
    assert runtime.reconcile_resource_operation('old-job')['outcome'] == 'released'
    assert resources.get('old-job').status == 'released'
    assert runtime.operation('old-job').state == 'failed'


def test_missing_terminal_evidence_keeps_generation_proof(retired_run):  # noqa: F811
    runtime, state, resources, _, _, lifecycle, _, _ = retired_run
    assert not state.history
    before = _holds(lifecycle)
    result = runtime.reconcile_active_resource_operations()
    assert result['retained_on_error'] == 0
    assert resources.get('old-job').status == 'active'
    assert _holds(lifecycle) == before


def test_successful_uncollected_job_keeps_proof_and_capacity_explains_collection(retired_run, monkeypatch):  # noqa: F811
    runtime, state, resources, _, _, lifecycle, _, _ = retired_run
    monkeypatch.setattr('agent_rocko.private_worker_lifecycle.MAX_PRIVATE_WORKER_GENERATION_HOLDS', 1)
    _finish_native(state, runtime.operation_store.load('old-job').document['prompt_id'])
    runtime.reconcile_active_resource_operations()
    assert resources.get('old-job').status == 'released' and len(_holds(lifecycle)) == 1
    assert runtime.operation('old-job').state != 'completed'
    with pytest.raises(ComfyWorkflowConflict, match='[Cc]ollect'):
        runtime.submit(WORKFLOW, operation_id='capacity-refused', owner_id='owner', idempotency_key='capacity-refused')
    assert state.prompt_count == 1
    assert runtime.refresh('old-job').state == 'completed'
    assert _holds(lifecycle) == []
    runtime.submit(WORKFLOW, operation_id='after-collection', owner_id='owner', idempotency_key='after-collection')
    assert state.prompt_count == 2


@pytest.mark.parametrize('kind', ['completed', 'failed', 'cancelled'])
def test_no_h2_terminal_result_releases_its_exact_generation_reference(retired_run, tmp_path, kind):  # noqa: F811
    original, state, _, _, _, lifecycle, _, _ = retired_run
    before = list(_holds(lifecycle))
    runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path/'without-h2.sqlite3'),
        ProductArtifactStore(tmp_path/'without-h2-artifacts'), original.instances)
    state.prompt_ids = ['prompt-no-h2']
    runtime.submit(WORKFLOW, operation_id='without-h2', owner_id='owner', idempotency_key='without-h2')
    assert len(_holds(lifecycle)) == len(before)+1
    if kind == 'cancelled':
        runtime.client_factory = original.client_factory
        runtime.cancel('without-h2')
    _finish_native(state, 'prompt-no-h2', kind=kind)
    assert runtime.refresh('without-h2').state == kind
    assert _holds(lifecycle) == before


@pytest.mark.parametrize('legacy_known_cleanup', [False, True])
def test_no_h2_restart_drains_terminal_proof_after_interrupted_cleanup(retired_run, tmp_path, monkeypatch, legacy_known_cleanup):  # noqa: F811
    original, state, _, _, _, lifecycle, _, _ = retired_run
    before = list(_holds(lifecycle))
    store = DurableJobDocumentStore(tmp_path/'restart-without-h2.sqlite3')
    artifacts = ProductArtifactStore(tmp_path/'restart-without-h2-artifacts')
    runtime = ComfyWorkflowRuntime(store, artifacts, original.instances)
    state.prompt_ids = ['prompt-restart']
    runtime.submit(WORKFLOW, operation_id='restart-without-h2', owner_id='owner', idempotency_key='restart-without-h2')
    _finish_native(state, 'prompt-restart', kind='failed')
    release = runtime.instances.release_operation_generation
    def interrupted(_operation):
        raise OSError('simulated proof cleanup interruption')
    monkeypatch.setattr(runtime.instances, 'release_operation_generation', interrupted)
    with pytest.raises(OSError, match='proof cleanup interruption'):
        runtime.refresh('restart-without-h2')
    assert len(_holds(lifecycle)) == len(before)+1
    assert runtime.operation('restart-without-h2').state == 'failed'
    monkeypatch.setattr(runtime.instances, 'release_operation_generation', release)
    if legacy_known_cleanup:
        snapshot = store.load('restart-without-h2')
        document = _clone(snapshot.document)
        document['cleanup_truth'] = 'known'
        document['lifecycle']['cleanup']['state'] = 'not_applicable'
        store.save(snapshot.document_id, document, expected_revision=snapshot.revision,
            command_id='legacy-known-cleanup', changed_at_ns=max(time.time_ns(), snapshot.updated_at_ns+1))
    resumed = ComfyWorkflowRuntime(store, artifacts, original.instances)
    assert _holds(lifecycle) == before
    assert resumed.operation('restart-without-h2').jobs[0].cleanup_truth == 'known'
