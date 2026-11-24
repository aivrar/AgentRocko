"""Recent saved-work lookup must stay compact, pageable and strictly read-only."""
from copy import deepcopy
import hashlib
import json

import pytest

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_workflow_runtime import COMFY_OPERATION_DOCUMENT_SCHEMA, COMFY_OPERATION_DOCUMENT_VERSION
from agent_rocko.task_execution_authorization import _context_text
from .test_comfy_workflow_runtime import _runtime, _server, _complete_png_output, PNG, WORKFLOW


def no_contact(*args, **kwargs):
    raise AssertionError('History must not contact a worker')


def test_newest_created_keyset_pages_include_ties_and_preserve_default_projection(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        _complete_png_output(runtime, state, operation_id='older-z', content=PNG)
        old = runtime.operation_store.load('older-z')
    # Import two valid saved records at exactly the same creation time; ID is the tie breaker.
    for name in ('new-a', 'new-b'):
        document = deepcopy(dict(old.document))
        document.update(operation_id=name, job_id='comfy:' + name, idempotency_key=name)
        runtime.operation_store.create(name, document, document_schema=COMFY_OPERATION_DOCUMENT_SCHEMA,
            document_schema_version=COMFY_OPERATION_DOCUMENT_VERSION, command_id='fixture-' + name,
            created_at_ns=old.created_at_ns + 100)
    monkeypatch.setattr(runtime, '_client', no_contact)
    monkeypatch.setattr(runtime.instances, 'resolve', no_contact)
    first = runtime.history(newest_first=True, compact=True, limit=1)
    second = runtime.history(newest_first=True, compact=True, limit=1, after_document_id=first['next_cursor'])
    third = runtime.history(newest_first=True, compact=True, limit=2, after_document_id=second['next_cursor'])
    assert [page['operations'][0]['operation_id'] for page in (first, second, third)] == ['new-b', 'new-a', 'older-z']
    assert third['next_cursor'] is None and not first['refreshes_runtime']
    default = runtime.history()
    assert [item['operation_id'] for item in default['operations']] == ['new-a', 'new-b', 'older-z']
    assert default['operations'] == [runtime.operation(name).as_dict() for name in ('new-a', 'new-b', 'older-z')]


def test_compact_batch_has_real_output_ids_and_explicit_caps_without_private_metadata(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(WORKFLOW, operation_id='batch', owner_id='operator-one', idempotency_key='batch')
        state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {'2': {'images': [
            {'filename': f'result-{i}.png', 'subfolder': '', 'type': 'output'} for i in range(12)]}}}
        # Different valid PNG dimensions make twelve distinct imported artifacts.
        from .test_comfy_api import _minimal_png
        state.view_content_by_filename = {f'result-{i}.png': _minimal_png(width=i + 1, height=2) for i in range(12)}
        saved = runtime.refresh('batch')
        assert saved.state == 'completed' and len(saved.jobs[0].output_artifact_ids) == 12
    monkeypatch.setattr(runtime, '_client', no_contact)
    compact = runtime.history(compact=True)['operations'][0]
    assert compact['artifact_count'] == compact['output_count'] == 12
    assert len(compact['artifact_ids']) == len(compact['outputs']) == 8
    assert compact['artifacts_truncated'] and compact['outputs_truncated']
    assert compact['outputs'][0]['dimensions'] == {'width': 1, 'height': 2}
    assert compact['outputs'][0]['artifact_id'] == compact['artifact_ids'][0]
    assert not {'lifecycle', 'donor_provenance', 'jobs', 'final_receipt'} & compact.keys()
    assert 'descriptor' not in json.dumps(compact) and len(json.dumps(compact)) < 6000


def test_compact_history_retains_unreconciled_truth_after_restart(tmp_path, monkeypatch):
    with _server() as (_state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(WORKFLOW, operation_id='running', owner_id='operator-one', idempotency_key='running')
    reloaded, _ = _runtime(tmp_path, port)
    monkeypatch.setattr(reloaded, '_client', no_contact)
    row = reloaded.history(compact=True)['operations'][0]
    assert row['state'] == 'indeterminate' and row['artifact_count'] == 0
    assert row['failure']['code'] == 'comfy.process_liveness_unconfirmed'


@pytest.mark.parametrize('field,value', [('compact', 'true'), ('compact', 1), ('newest_first', 'true'), ('newest_first', 1)])
def test_history_binding_refuses_non_boolean_options(tmp_path, field, value):
    runtime, _ = _runtime(tmp_path, 1)
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    context = ApplicationServiceContext('history', ApplicationPrincipal.internal('operator-one', ('comfy:invoke',)))
    result = registry.invoke('comfy.workflows', context, {'action': 'history', field: value})
    assert not result.ok and 'boolean' in result.error_message


def test_published_recent_example_runs_through_real_binding_without_worker(tmp_path, monkeypatch):
    runtime, _ = _runtime(tmp_path, 1)
    monkeypatch.setattr(runtime, '_client', no_contact)
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    context = ApplicationServiceContext('history', ApplicationPrincipal.internal('operator-one', ('comfy:invoke',)))
    example = next(e for e in load_api_examples()['examples'] if e['id'] == 'comfy-recent-results')
    result = registry.invoke(example['capability_id'], context, example['payload'])
    assert result.ok, result.error_message
    assert result.result == {'operations': (), 'next_cursor': None, 'refreshes_runtime': False}


def test_saved_recipe_eight_is_unchanged_and_new_recipe_names_exact_example():
    assert hashlib.sha256(_context_text(32, 8).encode()).hexdigest() == '9f545b8889ffe05d2080047b7c85e933ebcfd724c0d2c4f686d8cc2167eda042'
    assert 'comfy-recent-results' not in _context_text(32, 8)
    assert 'comfy-recent-results' in _context_text(32, 9)
