"""Only verified cleanup of the exact recorded generation can settle unavailable work."""
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict
from . import test_comfy_cancel_confirmation as cancel_fixtures
from .test_comfy_degraded_output_recovery import recorded_provider

owned_run = cancel_fixtures.owned_run


def _recorded(owned_run, tmp_path, monkeypatch, *, cancelled):
    runtime, state, authority, broker = owned_run
    provider, worker, live = recorded_provider(tmp_path / 'provider', monkeypatch, runtime.instances.instance.port)
    runtime.instances = provider
    if cancelled:
        assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    return runtime, state, authority, broker, provider, worker, live


@pytest.mark.parametrize('cancelled,monitor,no_process', [
    (True, False, False), (True, True, True), (False, False, False), (False, True, False),
])
def test_verified_exact_worker_stop_terminalizes_and_cleanup_is_idempotent(
        owned_run, tmp_path, monkeypatch, cancelled, monitor, no_process):
    runtime, state, authority, broker, _, worker, live = _recorded(
        owned_run, tmp_path, monkeypatch, cancelled=cancelled)
    worker.state, worker.cleanup_verified = 'stopped', True
    if no_process:
        worker.process = None
    live.clear()
    monkeypatch.setattr('agent_rocko.comfy_workflow_runtime.observe_process_identity',
                        lambda *_args, **_kwargs: SimpleNamespace(state='absent'))
    def no_native_request(_instance):
        raise AssertionError('A proven stopped worker must not be queried or restarted')
    runtime.client_factory = runtime.resource_client_factory = no_native_request
    expected = 'cancelled' if cancelled else 'failed'
    if monitor:
        result = runtime.reconcile_active_resource_operations()
        assert result['retained_on_error'] == 0 and result['reconciled'] == 1
    else:
        assert runtime.refresh('delayed-stop').state == expected
    saved = runtime.operation('delayed-stop')
    assert saved.state == expected and saved.jobs[0].cleanup_truth == 'known'
    if cancelled:
        assert saved.jobs[0].cancellation_truth == 'known'
        assert saved.final_receipt['cancellation']['strategy'] == 'recorded_worker_stop_confirmed'
        assert saved.final_receipt['workflow_resource_lease'] == 'released'
    else:
        assert saved.jobs[0].failure.code == 'comfy.recorded_worker_stopped'
    released = authority.get('delayed-stop')
    assert released.status == 'released' and broker.activity_bindings(active_only=True) == ()
    revision = runtime.operation_store.load('delayed-stop').revision
    runtime.refresh('delayed-stop')
    runtime.reconcile_active_resource_operations()
    assert runtime.operation_store.load('delayed-stop').revision == revision
    assert authority.get('delayed-stop') == released
    assert state.prompt_count == 1


@pytest.mark.parametrize('case,cancelled', [
    ('missing', True), ('replacement', True), ('replacement', False),
    ('unverified', True), ('survivor', False), ('os_unknown', True), ('os_running', False),
    ('changed_during_confirmation', True),
])
def test_uncertain_or_replaced_worker_keeps_durable_state_and_ownership(
        owned_run, tmp_path, monkeypatch, case, cancelled):
    runtime, _, authority, broker, provider, worker, live = _recorded(
        owned_run, tmp_path, monkeypatch, cancelled=cancelled)
    before = runtime.operation_store.load('delayed-stop')
    worker.state, worker.cleanup_verified = 'stopped', True
    live.clear()
    monkeypatch.setattr('agent_rocko.comfy_workflow_runtime.observe_process_identity',
                        lambda *_args, **_kwargs: SimpleNamespace(state='absent'))
    if case == 'missing':
        monkeypatch.setattr(provider.lifecycle, 'get', lambda _worker_id: None)
    elif case == 'replacement':
        worker.generation += 1
        worker.state = 'ready'
        live.append(worker.process)
    elif case == 'unverified':
        worker.cleanup_verified = False
    elif case == 'survivor':
        live.append(worker.process)
    elif case in ('os_unknown', 'os_running'):
        monkeypatch.setattr('agent_rocko.comfy_workflow_runtime.observe_process_identity',
            lambda *_args, **_kwargs: SimpleNamespace(
                state='inaccessible' if case == 'os_unknown' else 'running', process_start_token='recorded-start'))
    else:
        def change_generation(*_args, **_kwargs):
            worker.generation += 1
            return SimpleNamespace(state='absent')
        monkeypatch.setattr('agent_rocko.comfy_workflow_runtime.observe_process_identity', change_generation)
    for _ in range(2):
        with pytest.raises(ComfyWorkflowConflict):
            runtime.refresh('delayed-stop')
        result = runtime.reconcile_active_resource_operations()
        assert result['retained_on_error'] == 1
        assert authority.get('delayed-stop').status == 'active'
        assert broker.activity_bindings(active_only=True)
        assert runtime.operation_store.load('delayed-stop').revision == before.revision


def test_running_monitor_rechecks_recorded_identity_after_native_history(owned_run, tmp_path, monkeypatch):
    runtime, state, authority, broker, _, worker, _ = _recorded(
        owned_run, tmp_path, monkeypatch, cancelled=False)
    state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {}}
    class ReplacementDuringHistory(cancel_fixtures.ComfyPrivateApiClient):
        def history(self, prompt_id):
            result = super().history(prompt_id)
            worker.generation += 1
            return result
    runtime.resource_client_factory = ReplacementDuringHistory
    result = runtime.reconcile_active_resource_operations()
    assert result['retained_on_error'] == 1
    assert authority.get('delayed-stop').status == 'active'
    assert broker.activity_bindings(active_only=True)
