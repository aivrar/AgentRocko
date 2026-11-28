"""Authorized saved outputs expose their actual model evidence without inference."""
from dataclasses import replace
from types import SimpleNamespace
import json

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.harness_event_store import operation_stream_id
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.recorded_model_identity import recorded_output_model_identity
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_reasoning_workflow import _ReasoningNested


def _accepted(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    # Requested aliases and provider-reported versions are deliberately different.
    for adapter, observed in ((scenario.worker, 'worker-version-42'),
                              (scenario.reviewer, 'review-version-17')):
        execute = adapter.execute
        adapter.execute = lambda *a, _execute=execute, _observed=observed, **k: replace(
            _execute(*a, **k), observed_model=_observed,
        )
    scenario.create()
    result = scenario.run()
    assert result['status'] == 'accepted'
    return scenario, result['current_operation_id']


def test_operation_read_exposes_both_recorded_models_without_current_routes_or_writes(tmp_path):
    scenario, operation_id = _accepted(tmp_path)
    fabric = scenario.fabric
    before = fabric.operation(operation_id)
    counts = scenario.counts()
    scenario.worker.route = scenario.reviewer.route
    scenario.resolver.resolve = lambda *a, **k: pytest.fail('Do not resolve a current route')
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    response = registry.invoke('orchestrators.read', ApplicationServiceContext(
        'saved-model-read', ApplicationPrincipal.internal('capsule/rocko', ('orchestrators:read',)),
    ), {'action': 'operation', 'operation_id': operation_id})
    assert response.ok
    pages = response.as_dict()['result']['output_pages']
    assert set(pages) == {'wa', 'wb', 'ra', 'rb'}
    for workload_id, page in pages.items():
        identity = page['recorded_model']
        role = before['outputs'][workload_id]['role']
        assert identity['status'] == 'recorded'
        assert identity['requested_model'] == f'resolved-{role}-model'
        assert identity['observed_model'] == ('worker-version-42' if role == 'worker' else 'review-version-17')
        assert (identity['model'], identity['model_basis']) == (identity['observed_model'], 'observed')
        assert identity['model_result_sha256'] == before['outputs'][workload_id]['model_result_sha256']
        source = identity['source']
        completed = fabric.event_store.read_event(source['stream_id'], source['event_id'])
        assert source['event_hash'] == completed.event_hash
        assert 'content' not in identity and 'prompt' not in identity
    assert len(json.dumps(pages, ensure_ascii=False).encode()) < 16000
    assert fabric.operation(operation_id) == before
    assert scenario.counts() == counts


def test_metadata_only_reader_never_loads_or_receives_saved_model_facts(tmp_path, monkeypatch):
    scenario, operation_id = _accepted(tmp_path)
    fabric = scenario.fabric
    read = fabric.event_store.read_stream
    child_streams = {operation_stream_id(c.session, operation_id)
                     for c in fabric.agent_graph.snapshot().capsules if c.capsule_id != 'rocko'}

    def scoped(stream):
        assert stream not in child_streams, 'Metadata-only caller read private execution evidence'
        return read(stream)

    monkeypatch.setattr(fabric.event_store, 'read_stream', scoped)
    result = fabric.operation_with_output_pages(operation_id, principal_id='ungranted-reader')
    assert 'output_pages' not in result
    assert 'recorded_model' not in json.dumps(result)
    with pytest.raises(PermissionError):
        fabric.operation_output(operation_id, 'wa', principal_id='ungranted-reader')


@pytest.mark.parametrize('damage', ['missing_completion', 'wrong_result_hash', 'duplicate_completion',
                                   'invalid_observed_type', 'oversized_observed', 'empty_observed'])
def test_unverifiable_legacy_or_damaged_identity_is_unknown_but_output_stays_readable(
    tmp_path, monkeypatch, damage,
):
    scenario, operation_id = _accepted(tmp_path)
    fabric = scenario.fabric
    read = fabric.event_store.read_stream

    def damaged(stream):
        events = []
        for event in read(stream):
            if event.event_type == 'recursive.model.completed' and event.payload.get('workload_id') == 'wa':
                if damage == 'missing_completion':
                    continue
                result = dict(event.payload['result'])
                if damage == 'wrong_result_hash':
                    result['response_sha256'] = '0' * 64
                elif damage.startswith('invalid_'):
                    result['observed_model'] = ['not-a-model-name']
                elif damage == 'oversized_observed':
                    result['observed_model'] = 'x' * 513
                elif damage == 'empty_observed':
                    result['observed_model'] = ''
                # Inject at the verified-store boundary. Constructing a real
                # HarnessEvent with altered bytes is correctly rejected earlier
                # by its hash check; this exercises the projection's own guard.
                event = SimpleNamespace(**{**vars(event), 'payload': {**event.payload, 'result': result}})
                if damage == 'duplicate_completion':
                    events.append(event)
            events.append(event)
        return events

    monkeypatch.setattr(fabric.event_store, 'read_stream', damaged)
    page = fabric.operation_output(operation_id, 'wa', principal_id='capsule/rocko')
    assert page['content']
    assert page['recorded_model'] == {
        'status': 'unavailable', 'reason': 'saved_model_evidence_unavailable',
    }


def test_missing_observed_name_remains_null_and_saved_local_key_is_preserved(tmp_path, monkeypatch):
    scenario, operation_id = _accepted(tmp_path)
    fabric = scenario.fabric
    read = fabric.event_store.read_stream

    def older(stream):
        events = []
        for event in read(stream):
            if event.payload.get('workload_id') == 'wa':
                payload = dict(event.payload)
                if event.event_type == 'recursive.model.completed':
                    payload['result'] = {**payload['result'], 'observed_model': None}
                elif event.event_type == 'recursive.model.accepted':
                    payload['model_key'] = 'saved-model-key'
                event = SimpleNamespace(**{**vars(event), 'payload': payload})
            events.append(event)
        return events

    monkeypatch.setattr(fabric.event_store, 'read_stream', older)
    page = fabric.operation_output(operation_id, 'wa', principal_id='capsule/rocko')
    assert page['recorded_model']['status'] == 'recorded'
    assert page['recorded_model']['observed_model'] is None
    # Codex names no answering model: the requested one is shown, labelled as requested.
    assert page['recorded_model']['model'] == page['recorded_model']['requested_model'] == 'resolved-worker-model'
    assert page['recorded_model']['model_basis'] == 'requested'
    assert page['recorded_model']['model_key'] == 'saved-model-key'


def test_nested_output_identity_uses_final_continuation_and_leaks_no_response_body(tmp_path):
    scenario = _ReasoningNested(tmp_path)
    try:
        scenario.start()
        assert scenario.done()['state'] == 'delivered'
        parent = scenario.controller.read('parent-workflow')
        output = parent['outputs']['parent']
        saved = scenario.fabric.operation(output['operation_id'])['outputs']
        identity = recorded_output_model_identity(scenario.fabric, output, observed_outputs=saved)
        source = output['nested_return']['continuation_completed']
        assert identity['status'] == 'recorded' and identity['source'] == source
        result = scenario.fabric.event_store.read_event(source['stream_id'], source['event_id']).payload['result']
        assert identity['observed_model'] == result['observed_model']
        assert identity['model_result_sha256'] == output['model_result_sha256']
        assert 'content' not in identity
        calls = scenario.calls.copy()
        assert recorded_output_model_identity(
            scenario.fabric, {**output, 'model_result_sha256': '0' * 64}, observed_outputs=saved,
        )['status'] == 'unavailable'
        assert scenario.calls == calls
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)
