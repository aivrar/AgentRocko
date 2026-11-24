"""Delegated authors discover exact fields and cannot impersonate their parent."""
import json
import time
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from .test_mediated_application_services import _specialist_service


def catalog():
    calls = []
    services = _specialist_service('self_build.manage', calls)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/child-author'))
    return registry, calls


def context(tmp_path):
    return MediatedToolContext(workspace_root=tmp_path, operation_id='owned-operation',
        workload_id='owned-work', invocation_id='exact-call', lease_id='lease',
        fencing_token=1, started_at_ns=time.time_ns())


@pytest.mark.parametrize('name,required', [
    ('assess', {'assessment_id', 'capability_id', 'requirement_ids'}),
    ('propose', {'operation_id', 'gap_assessment_sha256', 'changes'}),
    ('prepare', {'proposal', 'expected_request_sha256', 'approval_id'}),
])
def test_author_actions_publish_exact_typed_fields(name, required):
    registry, _ = catalog()
    tool = registry.resolve('application.self_build.' + name, '1.0.0')
    contract = json.loads((Path(__file__).resolve().parents[2] /
        'contracts/product/mediated-tool-definition.schema.json').read_text())
    Draft202012Validator(contract).validate(tool.definition.as_dict())
    schema = tool.definition.as_dict()['argument_schema']
    assert set(schema['required']) == required
    assert 'payload_json' not in schema['properties']
    assert 'proposer_capsule_id' not in schema['properties']
    assert tool.definition.approval_required
    with pytest.raises(ValueError):
        tool.definition.validate_arguments({})


def test_proposal_uses_actual_child_identity_and_rejects_parent_override(tmp_path):
    registry, calls = catalog()
    tool = registry.resolve('application.self_build.propose', '1.0.0')
    arguments = dict(operation_id='candidate-operation', gap_assessment_sha256='a' * 64,
        changes=[dict(path='src/example.py', action='add', after_content='VALUE = 42\n')])
    tool.handler(context(tmp_path), tool.definition.validate_arguments(arguments))
    assert calls[0]['payload'] == {**arguments, 'action': 'propose', 'proposer_capsule_id': 'child-author'}
    for field, value in [('proposer_capsule_id', 'rocko'), ('action', 'promotion_handoff'), ('approved_by', 'user')]:
        with pytest.raises(ValueError):
            tool.definition.validate_arguments({**arguments, field: value})
    with pytest.raises(ValueError, match='fixed to the calling author'):
        tool.handler(context(tmp_path), {**arguments, 'proposer_capsule_id': 'rocko'})
    assert len(calls) == 1


def test_proposal_requires_closed_bounded_changes():
    registry, _ = catalog()
    tool = registry.resolve('application.self_build.propose', '1.0.0')
    arguments = dict(operation_id='candidate-operation', gap_assessment_sha256='a' * 64,
        changes=[dict(path='src/example.py', action='add', after_content='VALUE = 42\n')])
    for changes in ([], arguments['changes'] * 9,
                    [{**arguments['changes'][0], 'shell_command': 'uncontrolled'}]):
        with pytest.raises(ValueError):
            tool.definition.validate_arguments({**arguments, 'changes': changes})


def test_prepare_schema_preserves_exact_decimal_timestamp_and_sealed_proposer():
    registry, _ = catalog()
    tool = registry.resolve('application.self_build.prepare', '1.0.0')
    proposal = tool.definition.as_dict()['argument_schema']['properties']['proposal']
    assert proposal['properties']['proposed_at_ns']['type'] == 'string'
    assert 'proposer_capsule_id' in proposal['required']
    assert proposal['additionalProperties'] is False
    assert proposal['properties']['arguments']['properties']['changes']['maxItems'] == 8


def test_legacy_author_payload_is_still_available(tmp_path):
    registry, calls = catalog()
    tool = registry.resolve('application.self_build.author', '1.0.0')
    arguments = {'payload_json': json.dumps({'action': 'assess'})}
    tool.handler(context(tmp_path), tool.definition.validate_arguments(arguments))
    assert calls[0]['payload'] == {'action': 'assess'}


def test_status_is_discoverable_without_identifier_spelling_and_stays_author_scoped(tmp_path):
    from agent_rocko.harness_routing import default_harness_routing_policy
    from .test_mediated_application_services import _chat_binding

    services = _specialist_service('self_build.manage', [])
    registry = default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            services, principal_id='capsule/child-author'),
        include_model_discovery=True, discovery_version=4,
    )
    policy = default_harness_routing_policy()
    binding = policy.bind('operation.repository-self-build.worker', _chat_binding().route,
                          core_system_prompt='Read-only diagnostic')
    page = registry.resolve('tool.catalog_page', '1.1.0')
    for query in ('self-build', 'self_build', 'status'):
        # Broad categories may span pages as author actions are added. Exact
        # status lookup must still rank its matching tool on the first page.
        found = page.handler(replace(context(tmp_path), routing_binding=binding),
                             {'query': query, 'limit': 8})
        ids = {r['tool_id'] for r in found['tools']}
        if query == 'status':
            assert 'application.self_build.status' in ids
        else:
            while found['next_offset'] is not None:
                found = page.handler(replace(context(tmp_path), routing_binding=binding),
                    {'query': query, 'limit': 8, 'offset': found['next_offset']})
                ids.update(r['tool_id'] for r in found['tools'])
            assert 'application.self_build.status' in ids
    reviewer = policy.bind('operation.repository-analysis.reviewer', _chat_binding().route,
                           core_system_prompt='Review evidence', review_contract='orchestration.v2')
    assert 'application.self_build.status' not in {
        r['tool_id'] for r in registry.manifest(reviewer)['tools']}
