"""Governed CLI discovery stays bounded without serial catalog lookups."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceRegistry, declare_application_service_catalog
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_model_tools import POLICY_EVENT
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.native_cli_provider import NativeCliModelAdapter, _prompt_payload, _normalized_native_tool_response
from .test_leading_tool_schema_page import setup
from .test_mediated_tool_execution import _ScriptedProvider, _turn_runner
from .test_orchestrator_tool_preflight import environment
from .test_schema_lookup_choices import choices


class GovernedCli(_ScriptedProvider, NativeCliModelAdapter):
    """Exercise real CLI-specific runner branches without a child or account."""
    process_group_recovery_supported = False

    def execute_with_process_observer(self, request, *, process_observer, cpu_millicores, operation_id, **options):
        del process_observer, cpu_millicores, operation_id
        return self.execute(request, **options)


def cli_setup(tmp_path):
    runner, provider, request = setup(tmp_path)
    provider.__class__ = GovernedCli
    return runner, provider, request


def test_new_governed_cli_can_discover_workflow_prerequisites_in_one_lookup(tmp_path):
    runner, provider, request = cli_setup(tmp_path)
    runner.run(request)
    sent = provider.requests[0]
    ids = choices(sent.tools)
    assert ids is not None
    assert ids == sorted(binding.tool_id for binding in runner.catalog.bindings)
    assert {'application.orchestrators.create', 'application.orchestrators.create_workflow',
            'application.orchestrators.run_workflow'} <= set(ids)
    assert choices(runner.catalog.definitions) is None
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent),
                                        sent.max_output_tokens) <= provider.context_tokens
    policy = runner._single_event(runner._events(request.request_id), POLICY_EVENT)
    assert policy.payload['schema_lookup_choices'] == 2
    assert runner.run(request).replayed and len(provider.requests) == 1


def test_saved_governed_cli_without_index_resumes_exact_older_tool_page(tmp_path, monkeypatch):
    runner, provider, request = cli_setup(tmp_path)
    append = runner._append
    def old_policy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'].pop('schema_lookup_choices', None)
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', old_policy)
    load = runner._load_task_budget
    def interrupt(*args, **kwargs):
        raise RuntimeError('saved before inference')
    monkeypatch.setattr(runner, '_load_task_budget', interrupt)
    with pytest.raises(RuntimeError, match='saved before inference'):
        runner.run(request)
    monkeypatch.setattr(runner, '_append', append)
    monkeypatch.setattr(runner, '_load_task_budget', load)
    runner.run(request)
    assert choices(provider.requests[0].tools) is None
    assert runner.run(request).replayed and len(provider.requests) == 1


def test_governed_cli_small_crowded_context_does_not_force_an_index(tmp_path):
    runner, provider, request = cli_setup(tmp_path)
    provider.context_tokens = runner.context_tokens = 8192
    request = replace(request, max_output_tokens=512,
                      messages=(ModelMessage('system', 'x' * 19900), ModelMessage('user', 'Hello.')))
    before = runner._turn_catalog(request, request.messages, set(), context_version=13)
    after = runner._turn_catalog(request, request.messages, set(), context_version=13,
                                 schema_lookup_choices=True)
    assert choices(after[0]) is None and after == before
    assert not provider.requests


def test_native_serialized_choices_batch_scoped_prerequisites_and_promote_without_effects(tmp_path, monkeypatch):
    env = environment(tmp_path)
    services = ApplicationServiceRegistry()
    declared = declare_application_service_catalog(services)
    services.freeze()  # Deliberately no effect handlers or dispatch implementation.
    assert 'history.read' in {item.capability_id for item in declared}
    catalog = application_service_tool_catalog(services, principal_id='capsule/rocko',
        allowed_capability_ids=('orchestrators.manage',), discovery_version=43,
        catalog_snapshot={'capabilities': [{'capability_id': item.capability_id,
            'status': {'accepts_requests': True}} for item in declared]})
    registry = default_mediated_tool_registry(application_tool_catalog=catalog,
        include_model_discovery=True, discovery_version=43)
    provider = GovernedCli(env.binding.route, [])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider, registry)  # Existing eight-turn limit.
    request = ModelRequest('native-batched-schemas', (ModelMessage('user',
        'Inspect the available workflow prerequisite schemas only; do not create or run anything.'),),
        max_output_tokens=1536, stream=False)
    wanted = ('application.orchestrators.create', 'application.orchestrators.create_workflow',
              'application.orchestrators.run_workflow')
    serialized, scoped_calls = [], []
    scripted = provider.execute

    def fake_cli(sent, **options):
        payload = json.loads(_prompt_payload(sent, fixed_tool_fields=True))
        serialized.append(payload)
        assert payload['tools'] == [tool.as_dict() for tool in sent.tools]
        if len(serialized) == 1:
            lookup = next(tool for tool in payload['tools'] if tool['name'] == 'tool_schema')
            ids = lookup['parameters']['properties']['tool_id']['enum']
            assert ids == sorted(binding.tool_id for binding in runner.catalog.bindings)
            assert set(wanted) <= set(ids) and 'application.history.read' not in ids
            wire = {'type': 'tool_calls', 'content': '', 'calls': [
                {'call_id': f'lookup-{index}', 'name': lookup['name'], 'arguments': {'tool_id': tool_id}}
                for index, tool_id in enumerate(wanted)]}
        else:  # Source337a triage: Source313a asks once more after a turn that only looked things up.
            assert len(serialized) in (2, 3)
            wire = {'type': 'assistant', 'content': 'Three schemas inspected; nothing created or run.', 'calls': []}
        content, _, calls = _normalized_native_tool_response(
            SimpleNamespace(content=json.dumps(wire), finish_reason='stop'), sent, fixed_fields=True)
        scoped_calls.extend(calls)
        provider.responses.append((content, calls))
        return scripted(sent, **options)

    monkeypatch.setattr(runner.provider, 'execute', fake_cli)
    outcome = runner.run(request)
    assert len(serialized) == 3 and len(outcome.tool_receipts) == 3
    assert all(receipt.status == 'succeeded' for receipt in outcome.tool_receipts)
    assert all(call.name == 'tool_schema' for call in scoped_calls)
    assert len({call.call_id for call in scoped_calls}) == 3
    assert all(call.call_id.startswith('cli-call-') for call in scoped_calls)
    promoted = {tool['name'] for tool in serialized[1]['tools']}
    assert {name.replace('.', '_') for name in wanted} <= promoted
    assert 'application_history_read' not in promoted
    with pytest.raises(MediatedToolPermissionDenied):
        registry.model_schema('application.history.read', env.binding)
    assert choices(runner.catalog.definitions) is None
    policy = runner._single_event(runner._events(request.request_id), POLICY_EVENT)
    assert policy.payload['schema_lookup_choices'] == 2
    assert policy.payload['run_limits']['max_turns'] == runner.max_turns == 8
    assert runner.run(request).replayed and len(serialized) == 3
