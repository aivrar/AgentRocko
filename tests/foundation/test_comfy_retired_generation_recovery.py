"""Actual H1 stop/re-reservation retires only old job ownership."""
from dataclasses import replace
import time
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_api import ComfyPrivateApiClient
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict, ComfyWorkflowRuntime, PrivateWorkerComfyInstanceProvider
from agent_rocko.creative_resource_leases import CreativeResourceLeaseAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget
from .test_comfy_api import WORKFLOW, _server
from .test_comfy_recorded_stop_recovery import _recorded, owned_run  # noqa: F401
from .test_private_worker_lifecycle import _authority, _definition, _launch
from .test_comfy_workflow_resources import _vector


@pytest.fixture
def retired_run(tmp_path):
    broker = GlobalResourceBroker(tmp_path / 'global.sqlite3', ResourceBudget(_vector(4000), _vector(100), _vector(100)))
    resources = CreativeResourceLeaseAuthority(tmp_path / 'resources.sqlite3', broker, owner_instance_id='retired-test')
    with _server() as (state, port):
        containment, lifecycle = _authority(tmp_path / 'h1')
        definition = replace(_definition('comfyui.retired', port), capability_id='comfy.workflows')
        processes = []

        def start(command):
            saved = lifecycle.reserve(definition, holder_id='supervisor', operation_id='worker-start',
                command_id=command, observed_at_ns=time.time_ns(), check_port=False)
            process, record = _launch(containment, definition, tmp_path)
            processes.append(process)
            lifecycle.attach_process(saved.worker_id, record, expected_generation=saved.generation,
                command_id=command + '-attach', observed_at_ns=time.time_ns())
            return lifecycle.mark_ready(saved.worker_id, expected_generation=saved.generation,
                command_id=command + '-ready', observed_at_ns=time.time_ns())

        original = start('first')
        provider = PrivateWorkerComfyInstanceProvider(lifecycle)
        runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path / 'jobs.sqlite3'),
            ProductArtifactStore(tmp_path / 'artifacts'), provider, resource_authority=resources, resource_vector=_vector(200))
        runtime.submit(WORKFLOW, operation_id='old-job', owner_id='owner', idempotency_key='old-job')

        class DelayedInterrupt(ComfyPrivateApiClient):
            def cancel(self, prompt_id):
                result = super().cancel(prompt_id)
                state.running = [prompt_id]
                return result

        runtime.client_factory = DelayedInterrupt
        try:
            yield runtime, state, resources, broker, containment, lifecycle, original, start
        finally:
            lifecycle.shutdown()
            for process in processes:
                process.wait(timeout=5)


@pytest.mark.parametrize('cancelled,monitor', [(True, False), (True, True), (False, False), (False, True)])
def test_verified_h1_successor_settles_old_job_and_preserves_new_worker_and_lease(retired_run, cancelled, monitor):
    runtime, state, resources, broker, containment, lifecycle, original, start = retired_run
    if cancelled:
        assert runtime.cancel('old-job').state == 'cancel_requested'
    assert lifecycle.stop_worker(original.worker_id).cleanup_verified
    successor = start('second')
    runtime._admit_resource_lease('successor-job', observed_at_ns=time.time_ns())
    successor_lease = resources.get('successor-job')
    successor_records = containment.active(component_id=successor.definition.component_id)
    assert successor.generation > original.generation and len(successor_records) == 1

    def forbid_native(_instance):
        raise AssertionError('Retired recovery must not query or stop the successor endpoint')
    runtime.client_factory = runtime.resource_client_factory = forbid_native
    if monitor:
        result = runtime.reconcile_active_resource_operations()
        assert result['retained_on_error'] == 0 and result['reconciled'] == 1
    else:
        runtime.refresh('old-job')
    saved = runtime.operation('old-job')
    assert saved.state == ('cancelled' if cancelled else 'failed') and saved.jobs[0].cleanup_truth == 'known'
    assert resources.get('old-job').status == 'released'
    if cancelled:
        assert saved.final_receipt['cancellation']['worker_generation'] == original.generation
    else:
        assert saved.jobs[0].failure.code == 'comfy.recorded_worker_stopped'
    revision = runtime.operation_store.load('old-job').revision
    runtime.refresh('old-job')
    runtime.reconcile_active_resource_operations()
    assert runtime.operation_store.load('old-job').revision == revision
    assert lifecycle.get(successor.worker_id) == successor
    assert containment.active(component_id=successor.definition.component_id) == successor_records
    assert resources.get('successor-job') == successor_lease and successor_lease.status == 'active'
    assert state.prompt_count == 1
    resources.release('successor-job', reason='test-complete', now_ns=time.time_ns())
    assert broker.activity_bindings(active_only=True) == ()


def test_successor_without_retained_verified_stop_receipt_is_not_proof(retired_run):
    runtime, _, resources, _, _, lifecycle, original, start = retired_run
    runtime.cancel('old-job')
    lifecycle.stop_worker(original.worker_id)
    successor = start('second')
    # Missing both proof sources still fails closed; isolated state only.
    with lifecycle._connection() as connection:
        connection.execute('DELETE FROM private_worker_generation_holds')
        connection.execute('DELETE FROM private_worker_commands')
    for _ in range(2):
        with pytest.raises(ComfyWorkflowConflict):
            runtime.refresh('old-job')
        assert runtime.reconcile_active_resource_operations()['retained_on_error'] == 1
        assert resources.get('old-job').status == 'active'
        assert lifecycle.get(successor.worker_id) == successor


@pytest.mark.parametrize('token,accepted', [('unrelated-new-start', True), ('recorded-start', False), (None, False)])
def test_pid_reuse_proves_only_recorded_incarnation_absent(owned_run, tmp_path, monkeypatch, token, accepted):  # noqa: F811
    runtime, _, resources, _, _, worker, live = _recorded(owned_run, tmp_path, monkeypatch, cancelled=True)
    worker.state, worker.cleanup_verified = 'stopped', True
    live.clear()
    monkeypatch.setattr('agent_rocko.comfy_workflow_runtime.observe_process_identity',
        lambda *_args, **_kwargs: SimpleNamespace(state='running', process_start_token=token))
    if accepted:
        assert runtime.refresh('delayed-stop').state == 'cancelled'
        assert resources.get('delayed-stop').status == 'released'
    else:
        with pytest.raises(ComfyWorkflowConflict):
            runtime.refresh('delayed-stop')
        assert resources.get('delayed-stop').status == 'active'


def test_retired_proof_with_successor_changed_during_confirmation_keeps_old_ownership(retired_run, monkeypatch):
    runtime, _, resources, _, containment, lifecycle, original, start = retired_run
    runtime.cancel('old-job')
    lifecycle.stop_worker(original.worker_id)
    successor = start('second')
    real_get = lifecycle.get
    reads = 0
    def changed_get(worker_id):
        nonlocal reads
        saved = real_get(worker_id)
        reads += 1
        return replace(saved, updated_at_ns=saved.updated_at_ns + 1) if reads == 2 else saved
    monkeypatch.setattr(lifecycle, 'get', changed_get)
    assert runtime.instances.confirmed_recorded_stop(successor.worker_id, expected_generation=original.generation) is None
    assert resources.get('old-job').status == 'active'
    assert real_get(successor.worker_id) == successor
    assert len(containment.active(component_id=successor.definition.component_id)) == 1


def test_retained_stop_from_different_component_is_not_successor_proof(retired_run):
    runtime, _, resources, _, _, lifecycle, original, _start = retired_run
    runtime.cancel('old-job')
    lifecycle.stop_worker(original.worker_id)
    changed = replace(original.definition, component_id='foreign-component')
    successor = lifecycle.reserve(changed, holder_id='foreign-holder', operation_id='foreign-start',
        command_id='foreign-reserve', observed_at_ns=time.time_ns(), check_port=False)
    assert successor.generation > original.generation
    assert lifecycle.confirmed_retired_generation(original.worker_id, expected_generation=original.generation) is None
    with pytest.raises(ComfyWorkflowConflict):
        runtime.refresh('old-job')
    assert resources.get('old-job').status == 'active'
