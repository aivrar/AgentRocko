"""A failed discovery query neither grants authority nor blocks later valid work."""
import json

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_discovery_versions import _context, _registry
from .test_mediated_tool_execution import _environment, _executor, _ScriptedProvider, _turn_runner


def test_missing_and_hidden_schemas_have_the_same_nondisclosing_lookup_failure(tmp_path):
    registry = _registry(6)
    base = _context(tmp_path)
    observer = default_harness_routing_policy().bind(
        'operation.context-history.worker', base.routing_binding.route,
        core_system_prompt='Core')
    context = _context(tmp_path, observer)
    schema = registry.resolve('tool.schema', '1.3.0')
    failures = []
    for name in ('application.history.read', 'application_history_read',
                 'application.self_build.candidate_diff'):
        with pytest.raises(LookupError) as caught:
            schema.handler(context, {'tool_id': name})
        failures.append(str(caught.value))
    assert len(set(failures)) == 1
    assert 'tool.catalog_page' in failures[0]
    # The actual registry access boundary still refuses the hidden tool.
    with pytest.raises(MediatedToolPermissionDenied):
        registry.schema('application.history.read', observer)
    visible = schema.handler(context, {'tool_id': 'application.history.read.context-observe'})
    assert visible['tool']['tool_id'] == 'application.history.read.context-observe'


def test_legacy_discovery_identity_and_denial_stay_exact(tmp_path):
    legacy = default_mediated_tool_registry(include_model_discovery=True, discovery_version=5)
    # Captured from installed source151 before the change.
    assert legacy.catalog_sha256 == '096e3ad0ca1040e9eef6d1ed77338b480879f1b8c84952722d327c5b63b3c5d7'
    with pytest.raises(MediatedToolPermissionDenied):
        legacy.resolve('tool.schema', '1.2.0').handler(
            _context(tmp_path), {'tool_id': 'application.self_build.candidate_diff'})


def test_miss_is_saved_once_then_valid_schema_and_tool_can_run_and_reopen(tmp_path):
    env = _environment(tmp_path)
    registry = default_mediated_tool_registry(include_model_discovery=True, discovery_version=6)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('missing', 'tool_schema', {'tool_id': 'application.self_build.candidate_diff'}),)),
        ('', (ModelToolCall('discover', 'tool_schema', {'tool_id': 'repository.file_hash'}),)),
        ('', (ModelToolCall('use', 'repository_file_hash', {'path': 'sample.txt'}),)),
        ('Completed using the visible tool.', ()),
    ])
    provider.context_tokens = 16384
    request = ModelRequest('schema-miss-recovery', (ModelMessage('user', 'Find and use a visible tool.'),),
                           max_output_tokens=512, stream=False)
    runner, _ = _turn_runner(env, provider, registry)
    outcome = runner.run(request)
    assert [receipt.status for receipt in outcome.tool_receipts] == ['failed', 'succeeded', 'succeeded']
    message = next(m for m in provider.requests[1].messages
                   if m.role == 'tool' and m.tool_call_id == 'missing')
    detail = json.loads(json.loads(message.content)['failure'])
    assert detail['type'] == 'LookupError'
    assert 'tool.catalog_page' in detail['message']
    assert outcome.final_result.content == 'Completed using the visible tool.'
    assert len(provider.requests) == 4
    assert all('application_self_build_candidate_diff' not in {t.name for t in r.tools}
               for r in provider.requests)
    # Reopen through a new runner; exact failure and result replay invoke no model.
    reopened, _ = _turn_runner(env, provider, registry)
    replay = reopened.run(request)
    assert replay.replayed and len(provider.requests) == 4
    assert replay.final_result.content == outcome.final_result.content


def test_lookup_does_not_weaken_execution_role_checks(tmp_path):
    env = _environment(tmp_path)
    registry = default_mediated_tool_registry(include_model_discovery=True, discovery_version=6)
    invocation = env.invocation('wrong-role', tool_id='repository.file_hash', arguments={'path': 'sample.txt'})
    observer = default_harness_routing_policy().bind(
        'operation.context-history.worker', env.binding.route, core_system_prompt='Core')
    with pytest.raises(MediatedToolPermissionDenied):
        _executor(env, registry).execute(invocation, observer)
