"""Saved Comfy detail must work through the actual read-only projection."""
import json
import time

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.mediated_application_services import application_service_tool_catalog, specialist_read_projection_inventory
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.task_execution_authorization import _context_text
from .test_comfy_workflow_runtime import _runtime, _server, _complete_png_output, PNG


def test_recipe_saved_lookup_is_in_read_projection_and_works_after_worker_stops(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        _complete_png_output(runtime, state, operation_id='saved-postcard', content=PNG)
    projection = next(p for p in specialist_read_projection_inventory()
                      if p['tool_id'] == 'application.comfy.workflows.observe')
    assert 'history' in projection['allowed_actions'] and 'status' not in projection['allowed_actions']
    def no_worker(*args, **kwargs):
        raise AssertionError('A saved-history detail lookup must not contact a stopped worker')
    monkeypatch.setattr(runtime, '_client', no_worker)
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    context = ApplicationServiceContext('saved', ApplicationPrincipal.internal('operator-one', ('comfy:invoke',)))
    result = registry.invoke('comfy.workflows', context, {'action': 'history', 'operation_id': 'saved-postcard', 'limit': 1})
    assert result.ok, result.error_message
    assert result.result['operations'][0]['state'] == 'completed'
    assert result.result['operations'][0]['final_receipt']['outputs'][0]['artifact_id']
    assert result.result['next_cursor'] is None and not result.result['refreshes_runtime']
    mediated = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        registry, principal_id='operator-one', discovery_version=60))
    definition = mediated._entries['application.comfy.workflows.observe'].definition
    tool = mediated.resolve(definition.tool_id, definition.version)
    tool_context = MediatedToolContext(workspace_root=tmp_path, operation_id='lookup', workload_id='lookup',
        invocation_id='lookup', lease_id='lease', fencing_token=1, started_at_ns=time.time_ns())
    observed = tool.handler(tool_context, {'payload_json': json.dumps({'action': 'history', 'operation_id': 'saved-postcard'})})
    assert not tool.definition.approval_required and observed['result']['operations'][0]['state'] == 'completed'
    assert 'history operation_id=<selected-id>' in _context_text(32, 10)
    assert 'and read status refresh=false' not in _context_text(32, 10)


@pytest.mark.parametrize('extra', [{'after_document_id': 'saved-postcard'}, {'newest_first': True}])
def test_exact_history_cannot_silently_ignore_paging_options(tmp_path, extra):
    runtime, _ = _runtime(tmp_path, 1)
    with pytest.raises(ValueError, match='cannot combine'):
        runtime.history(operation_id='saved-postcard', **extra)


def test_exact_history_refuses_an_unrelated_document_schema(tmp_path):
    runtime, _ = _runtime(tmp_path, 1)
    runtime.operation_store.create('foreign', {'owner_id': 'operator-one'},
        document_schema='fixture.unrelated', document_schema_version=1, command_id='foreign')
    from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntimeError
    with pytest.raises(ComfyWorkflowRuntimeError, match='unsupported document schema'):
        runtime.history(operation_id='foreign', compact=True)
