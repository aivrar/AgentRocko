"""The no-chat-origin monitor uses the same strict production recorded DTO."""
import pytest

from . import test_comfy_cancel_confirmation as cancel_fixtures
from .test_comfy_degraded_output_recovery import recorded_provider

owned_run = cancel_fixtures.owned_run


@pytest.mark.parametrize('history_kind', ['interrupted', 'completed', 'real_error'])
def test_recorded_cancel_monitor_reconciles_without_chat_delivery_or_false_dto_conflict(owned_run, tmp_path, monkeypatch, history_kind):
    runtime, state, authority, _ = owned_run
    provider, _worker, _live = recorded_provider(tmp_path / 'provider', monkeypatch, runtime.instances.instance.port)
    runtime.instances = provider
    assert runtime.cancel('delayed-stop').state == 'cancel_requested'
    assert 'chat_delivery_origin' not in runtime.operation_store.load('delayed-stop').document['donor_provenance']
    state.running = []
    state.history['prompt-runtime'] = {'status': {'completed': history_kind == 'completed', 'messages': (
        [] if history_kind == 'completed' else [[
            'execution_interrupted' if history_kind == 'interrupted' else 'execution_error',
            {'prompt_id': 'prompt-runtime'}]])}, 'outputs': {}}
    first = runtime.reconcile_active_resource_operations()
    assert first['retained_on_error'] == 0 and first['reconciled'] == 1
    assert authority.get('delayed-stop').status == 'released'
    second = runtime.reconcile_active_resource_operations()
    assert second['retained_on_error'] == 0
    assert authority.get('delayed-stop').status == 'released'
