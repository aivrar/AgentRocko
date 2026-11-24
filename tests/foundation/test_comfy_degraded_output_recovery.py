"""A finished owned prompt remains collectible after a transient health failure."""
import hashlib
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict, PrivateWorkerComfyInstanceProvider
from .test_comfy_api import PNG, WORKFLOW, _server
from .test_comfy_private_supervisor import _authorities
from .test_comfy_workflow_runtime import _runtime


def recorded_provider(tmp_path, monkeypatch, port):
    containment, lifecycle = _authorities(tmp_path)
    process = SimpleNamespace(pid=101, process_start_token='recorded-start')
    worker = SimpleNamespace(worker_id='comfyui.fixture', generation=7, state='ready', failure_code=None,
        process=process, definition=SimpleNamespace(capability_id='comfy.workflows',
            component_id='comfyui.fixture', host='127.0.0.1', port=port))
    monkeypatch.setattr(lifecycle, 'get', lambda worker_id: worker if worker_id==worker.worker_id else None)
    # The durable generation-reference check uses the transactional row reader.
    # Keep the synthetic worker identical there; retain/release still use SQLite.
    monkeypatch.setattr(lifecycle, '_worker', lambda connection, worker_id:
        worker if worker_id == worker.worker_id else None)
    monkeypatch.setattr(lifecycle, 'list', lambda **kwargs: (worker,))
    live = [process]
    monkeypatch.setattr(containment, 'active', lambda **kwargs: tuple(live))
    monkeypatch.setattr('agent_rocko.comfy_workflow_runtime.observe_process_identity',
        lambda pid, **kwargs: SimpleNamespace(state='running', process_start_token=live[0].process_start_token))
    return PrivateWorkerComfyInstanceProvider(lifecycle), worker, live


def finish(state):
    state.job = {'job': {'status': 'completed', 'prompt_id': 'prompt-runtime'}}
    state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {
        '2': {'images': [{'filename': 'result.png', 'subfolder': '', 'type': 'output'}]}}}


@pytest.mark.parametrize('failure_code', ['worker.readiness_lost', 'worker.listener_lease_lost'])
def test_degraded_exact_process_can_wait_and_collect_without_becoming_ready_or_resubmitting(tmp_path, monkeypatch, failure_code):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        provider, worker, _live = recorded_provider(tmp_path, monkeypatch, port)
        runtime.instances = provider
        runtime.submit(WORKFLOW, operation_id='saved-video', owner_id='owner', idempotency_key='once')
        worker.state, worker.failure_code = 'degraded', failure_code
        finish(state)
        assert provider.instances() == ()
        with pytest.raises(ComfyWorkflowConflict, match='not ready'):
            runtime.submit(WORKFLOW, operation_id='new-video', owner_id='owner', idempotency_key='twice',
                instance_id='comfyui.fixture')
        observed = runtime.wait('saved-video', owner_id='owner')
        assert observed['observation']['state'] == 'completed' and observed['refresh_required']
        assert runtime.operation('saved-video').state == 'active'
        saved = runtime.refresh('saved-video')
        assert saved.state == 'completed' and saved.jobs[0].output_artifact_ids
        assert worker.state == 'degraded' and state.prompt_count == 1


@pytest.mark.parametrize('change', ['absent', 'ambiguous', 'start_token', 'generation', 'quarantined',
    'unrelated_failure', 'os_absent', 'os_reused'])
def test_saved_collection_refuses_dead_replaced_or_unsafe_workers(tmp_path, monkeypatch, change):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        provider, worker, live = recorded_provider(tmp_path, monkeypatch, port)
        runtime.instances = provider
        runtime.submit(WORKFLOW, operation_id='saved-video', owner_id='owner', idempotency_key='once')
        worker.state, worker.failure_code = 'degraded', 'worker.readiness_lost'
        finish(state)
        if change == 'absent':
            live.clear()
        elif change == 'ambiguous':
            live.append(SimpleNamespace(pid=102, process_start_token='other'))
        elif change == 'start_token':
            live[0] = SimpleNamespace(pid=101, process_start_token='replacement')
        elif change == 'generation':
            worker.generation = 8
        elif change == 'quarantined':
            worker.state = 'quarantined'
        elif change in {'os_absent', 'os_reused'}:
            monkeypatch.setattr('agent_rocko.comfy_workflow_runtime.observe_process_identity',
                lambda pid, **kwargs: SimpleNamespace(state='absent' if change == 'os_absent' else 'running',
                    process_start_token='reused'))
        else:
            worker.failure_code = 'worker.resource_failure'
        with pytest.raises(ComfyWorkflowConflict):
            runtime.refresh('saved-video')
        assert runtime.operation('saved-video').state == 'active'
        assert not runtime.operation('saved-video').jobs[0].output_artifact_ids
        assert state.prompt_count == 1


@pytest.mark.parametrize('stage', ['history', 'stream', 'publication'])
def test_process_replacement_during_collection_never_publishes_or_commits_output(tmp_path, monkeypatch, stage):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        provider, worker, live = recorded_provider(tmp_path, monkeypatch, port)
        runtime.instances = provider
        runtime.submit(WORKFLOW, operation_id='saved-video', owner_id='owner', idempotency_key='once')
        worker.state, worker.failure_code = 'degraded', 'worker.readiness_lost'
        finish(state)

        def replace_process():
            worker.process = SimpleNamespace(pid=202, process_start_token='new-start')
            live[:] = [worker.process]

        if stage == 'publication':
            original = runtime.artifact_store.ensure_file

            def changed(*args, **kwargs):
                result = original(*args, **kwargs)
                replace_process()
                return result

            monkeypatch.setattr(runtime.artifact_store, 'ensure_file', changed)
        else:
            from agent_rocko.comfy_api import ComfyPrivateApiClient
            name = 'history' if stage == 'history' else 'stream_output'
            original = getattr(ComfyPrivateApiClient, name)

            def changed(*args, **kwargs):
                result = original(*args, **kwargs)
                replace_process()
                return result

            monkeypatch.setattr(ComfyPrivateApiClient, name, changed)
        with pytest.raises(ComfyWorkflowConflict, match='identity changed'):
            runtime.refresh('saved-video')
        saved = runtime.operation('saved-video')
        assert saved.state == 'active' and not saved.jobs[0].output_artifact_ids
        assert runtime.artifact_store.get('sha256:' + hashlib.sha256(PNG).hexdigest()) is None
        assert not tuple(runtime.artifact_store.temporary_root.glob('.comfy-output-*'))
        assert state.prompt_count == 1
