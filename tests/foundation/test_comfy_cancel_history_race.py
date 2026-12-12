"""Queue exit must not hide a completion published after the first history read."""
from dataclasses import replace

import pytest

from agent_rocko.comfy_api import ComfyApiRequestError, ComfyPrivateApiClient
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict

from . import test_comfy_cancel_confirmation as cancel_fixtures
from .test_comfy_degraded_output_recovery import recorded_provider

owned_run = cancel_fixtures.owned_run


@pytest.mark.parametrize('outcome', ['completed', 'failed'])
def test_cancel_rechecks_history_after_queue_exit_before_publishing_terminal_state(owned_run, outcome):
    runtime, state, authority, _ = owned_run
    assert runtime.cancel('delayed-stop').state == 'cancel_requested'

    class CompletionDuringJob(ComfyPrivateApiClient):
        def job(self, prompt_id):
            state.running = []
            if outcome == 'completed':
                state.history[prompt_id] = {'status': {'completed': True}, 'outputs': {
                    '2': {'images': [{'filename': 'result.png', 'subfolder': '', 'type': 'output'}]}}}
            else:
                state.history[prompt_id] = {'status': {'completed': False, 'messages': [
                    ['execution_error', {'prompt_id': prompt_id, 'exception_message': 'fixture node failed'}]]}}
            return super().job(prompt_id)

    runtime.client_factory = CompletionDuringJob
    result = runtime.refresh('delayed-stop')
    assert result.state == outcome
    if outcome == 'completed':
        assert len(result.final_receipt['artifact_ids']) == 1
    else:
        assert result.failure.code == 'comfy.execution_failed'
    assert authority.get('delayed-stop').status == 'released'


@pytest.mark.parametrize('failure', ['unreachable', 'replacement'])
def test_cancel_retains_ownership_when_final_history_confirmation_fails(owned_run, failure):
    runtime, state, authority, _ = owned_run
    assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    state.running = []

    class FinalHistoryFailure(ComfyPrivateApiClient):
        history_reads = 0

        def history(self, prompt_id):
            self.history_reads += 1
            if self.history_reads == 2:
                if failure == 'unreachable':
                    raise ComfyApiRequestError('fixture final history unreachable')
                runtime.instances.instance = replace(self.instance, generation=self.instance.generation + 1)
            return super().history(prompt_id)

    runtime.client_factory = FinalHistoryFailure
    with pytest.raises(ComfyApiRequestError if failure == 'unreachable' else ComfyWorkflowConflict):
        runtime.refresh('delayed-stop')
    assert runtime.operation('delayed-stop').state == 'cancel_requested'
    assert authority.get('delayed-stop').status == 'active'


@pytest.mark.parametrize('real_error', [False, True])
def test_resource_monitor_reports_confirmed_interrupt_as_cancel_not_node_failure(owned_run, real_error):
    runtime, state, authority, _ = owned_run
    assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    state.running = []
    messages = [['execution_interrupted', {'prompt_id': 'prompt-runtime'}]]
    if real_error:
        messages.append(['execution_error', {'prompt_id': 'prompt-runtime'}])
    state.history['prompt-runtime'] = {'status': {'completed': False, 'messages': messages}}
    result = runtime.reconcile_resource_operation('delayed-stop')
    assert result['outcome'] == 'released'
    assert result['terminal_truth'] == ('comfy.execution_failed' if real_error else 'comfy_workflow_cancelled')
    assert authority.get('delayed-stop').terminal_reason == (
        'comfy.execution_failed_confirmed' if real_error else 'comfy_cancelled_confirmed')


def test_cancel_uses_the_production_recorded_process_shape_without_false_identity_failure(owned_run, tmp_path, monkeypatch):
    runtime, state, authority, _ = owned_run
    provider, _worker, _live = recorded_provider(tmp_path / 'provider', monkeypatch, runtime.instances.instance.port)
    runtime.instances = provider
    result = runtime.cancel('delayed-stop')
    assert result.state == 'cancel_requested'
    assert state.interrupt_count == 1
    assert authority.get('delayed-stop').status == 'active'
    state.running = []
    assert runtime.refresh('delayed-stop').state == 'cancelled'
    assert authority.get('delayed-stop').status == 'released'


@pytest.mark.parametrize('phase', ['before_transport', 'requested_refresh', 'requested_monitor'])
def test_replacement_without_old_process_stop_proof_retains_cancel_ownership(owned_run, phase):
    runtime, state, authority, _ = owned_run
    if phase != 'before_transport':
        assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    prior_interrupts = state.interrupt_count
    runtime.instances.instance = replace(runtime.instances.instance,
        generation=runtime.instances.instance.generation + 1)
    if phase == 'requested_monitor':
        result = runtime.reconcile_resource_operation('delayed-stop')
        assert result['outcome'] == 'retained'
        assert result['terminal_truth'] == 'cancellation_exit_unconfirmed'
    else:
        with pytest.raises(ComfyWorkflowConflict):
            (runtime.cancel if phase == 'before_transport' else runtime.refresh)('delayed-stop')
    assert state.interrupt_count == prior_interrupts
    assert runtime.operation('delayed-stop').state == 'cancel_requested'
    assert runtime.operation('delayed-stop').jobs[0].cancellation_truth == 'unknown'
    assert authority.get('delayed-stop').status == 'active'
