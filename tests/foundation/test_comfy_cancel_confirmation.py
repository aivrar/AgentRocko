"""Interrupt acknowledgement is not proof the owned native prompt has stopped."""
from dataclasses import replace

import pytest

from agent_rocko.comfy_api import ComfyApiRequestError, ComfyPrivateApiClient
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict, ComfyWorkflowRuntime
from agent_rocko.creative_resource_leases import CreativeResourceLeaseAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget

from .test_comfy_api import WORKFLOW, _server
from .test_comfy_workflow_resources import _Instances, _vector


@pytest.fixture
def owned_run(tmp_path):
    broker = GlobalResourceBroker(tmp_path / 'global.sqlite3',
        ResourceBudget(_vector(4000), _vector(100), _vector(100)))
    authority = CreativeResourceLeaseAuthority(tmp_path / 'creative.sqlite3', broker,
        owner_instance_id='cancel-test-instance')
    with _server() as (state, port):
        runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path / 'jobs.sqlite3'),
            ProductArtifactStore(tmp_path / 'artifacts'), _Instances(port),
            resource_authority=authority, resource_vector=_vector(200))
        runtime.submit(WORKFLOW, operation_id='delayed-stop', owner_id='operator-one',
            idempotency_key='delayed-stop-request')

        class DelayedInterruptClient(ComfyPrivateApiClient):
            def cancel(self, prompt_id):
                outcome = super().cancel(prompt_id)
                # Comfy acknowledges interrupt before a long node returns.
                state.running = [prompt_id]
                return outcome

        runtime.client_factory = DelayedInterruptClient
        yield runtime, state, authority, broker


@pytest.mark.parametrize('exact_cancel_status', [404, 200])
def test_cancel_retains_truth_and_lease_until_exact_prompt_stops_even_after_restart(owned_run, exact_cancel_status):
    runtime, state, authority, broker = owned_run
    state.exact_cancel_status = exact_cancel_status
    cancelled = runtime.cancel('delayed-stop')
    assert cancelled.state == 'cancel_requested'
    assert cancelled.jobs[0].cancellation_truth == 'unknown'
    assert authority.get('delayed-stop').status == 'active'
    for _ in range(2):
        assert runtime.refresh('delayed-stop').state == 'cancel_requested'
        assert authority.get('delayed-stop').status == 'active'
    restarted = ComfyWorkflowRuntime(runtime.operation_store, runtime.artifact_store,
        runtime.instances, resource_authority=authority, resource_vector=_vector(200))
    assert restarted.refresh('delayed-stop').state == 'cancel_requested'
    assert authority.get('delayed-stop').status == 'active'
    state.running = []
    state.history['prompt-runtime'] = {'status': {'completed': False,
        'messages': [['execution_interrupted', {'prompt_id': 'prompt-runtime'}]]}}
    result = restarted.refresh('delayed-stop')
    assert result.state == 'cancelled' and result.jobs[0].cancellation_truth == 'known'
    assert result.jobs[0].cleanup_truth == 'known'
    assert authority.get('delayed-stop').status == 'released'
    assert broker.activity_bindings(active_only=True) == ()
    assert state.interrupt_count == (1 if exact_cancel_status == 404 else 0)


def test_successful_completion_racing_interrupt_keeps_actual_output(owned_run):
    runtime, state, authority, _ = owned_run
    assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    state.running = []
    state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {
        '2': {'images': [{'filename': 'result.png', 'subfolder': '', 'type': 'output'}]}}}
    completed = runtime.refresh('delayed-stop')
    assert completed.state == 'completed'
    assert len(completed.final_receipt['artifact_ids']) == 1
    assert authority.get('delayed-stop').status == 'released'


def test_cancel_does_not_use_replacement_process_to_confirm_exit(owned_run):
    runtime, state, authority, _ = owned_run

    class ReplacedClient(ComfyPrivateApiClient):
        def cancel(self, prompt_id):
            outcome = super().cancel(prompt_id)
            runtime.instances.instance = replace(self.instance, generation=self.instance.generation + 1)
            return outcome

    runtime.client_factory = ReplacedClient
    with pytest.raises(ComfyWorkflowConflict):
        runtime.cancel('delayed-stop')
    assert runtime.operation('delayed-stop').state == 'cancel_requested'
    assert authority.get('delayed-stop').status == 'active'


def test_failed_confirmation_retains_ownership_and_can_be_refreshed_later(owned_run):
    runtime, state, authority, _ = owned_run

    class UnreachableAfterAck(ComfyPrivateApiClient):
        def cancel(self, prompt_id):
            outcome = super().cancel(prompt_id)
            self.unreachable = True
            return outcome

        def history(self, prompt_id):
            if getattr(self, 'unreachable', False):
                raise ComfyApiRequestError('fixture observation unavailable')
            return super().history(prompt_id)

    client = UnreachableAfterAck(runtime.instances.resolve())
    runtime.client_factory = lambda _instance: client
    with pytest.raises(ComfyApiRequestError):
        runtime.cancel('delayed-stop')
    assert runtime.operation('delayed-stop').state == 'cancel_requested'
    assert authority.get('delayed-stop').status == 'active'
    runtime.client_factory = ComfyPrivateApiClient
    assert runtime.refresh('delayed-stop').state == 'cancelled'
    assert authority.get('delayed-stop').status == 'released'
    assert state.interrupt_count == 1


def test_nonterminal_history_without_messages_cannot_break_pending_cancel(owned_run):
    runtime, state, authority, _ = owned_run
    state.history['prompt-runtime'] = {'status': {'completed': False, 'messages': None}}
    assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    assert authority.get('delayed-stop').status == 'active'


def test_queue_read_from_replacement_cannot_release_old_operation(owned_run):
    runtime, state, authority, _ = owned_run
    assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    state.running = []

    class ReplacementDuringQueue(ComfyPrivateApiClient):
        def queue(self):
            result = super().queue()
            runtime.instances.instance = replace(self.instance, generation=self.instance.generation + 1)
            return result

    runtime.client_factory = ReplacementDuringQueue
    with pytest.raises(ComfyWorkflowConflict):
        runtime.refresh('delayed-stop')
    assert authority.get('delayed-stop').status == 'active'


def test_resource_monitor_cannot_release_interrupted_history_while_prompt_runs(owned_run):
    runtime, state, authority, _ = owned_run
    assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    state.history['prompt-runtime'] = {'status': {'completed': False,
        'messages': [['execution_interrupted', {'prompt_id': 'prompt-runtime'}]]}}
    assert runtime.reconcile_resource_operation('delayed-stop')['outcome'] == 'retained'
    assert authority.get('delayed-stop').status == 'active'
    state.running = []
    assert runtime.reconcile_resource_operation('delayed-stop')['outcome'] == 'released'
    assert authority.get('delayed-stop').status == 'released'


def test_real_execution_error_is_not_relabelled_as_cancelled(owned_run):
    runtime, state, _, _ = owned_run
    assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    state.running = []
    state.history['prompt-runtime'] = {'status': {'completed': False, 'messages': [
        ['execution_interrupted', {'prompt_id': 'prompt-runtime'}],
        ['execution_error', {'prompt_id': 'prompt-runtime', 'exception_message': 'fixture node failed'}]]}}
    result = runtime.refresh('delayed-stop')
    assert result.state == 'failed'
    assert result.failure.code == 'comfy.execution_failed'
