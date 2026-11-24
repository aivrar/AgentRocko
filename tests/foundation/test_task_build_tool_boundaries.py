"""Candidate role tools use the existing service without permitting other actions."""
import json
import time

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext, MediatedToolError
from .test_mediated_application_services import _specialist_service


def test_context_reader_updates_only_its_current_discovery_contract():
    services = _specialist_service('self_build.manage', [])
    catalogs = []
    for version in (21, 22):
        registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
            services, principal_id='capsule/reviewer', discovery_version=version), discovery_version=version)
        catalogs.append(registry)
    old = catalogs[0].resolve('application.self_build.review_file', '1.0.0').definition
    new = catalogs[1].resolve('application.self_build.review_file', '1.0.0').definition
    assert 'exact changed candidate path' in old.description
    assert 'unchanged supporting context' in new.description
    assert old.implementation_sha256 != new.implementation_sha256
    assert old.as_dict()['argument_schema'] == new.as_dict()['argument_schema']
    for tool in ('review_diff', 'review', 'review_summary', 'qualification_log', 'qualify'):
        assert catalogs[0].resolve('application.self_build.' + tool, '1.0.0').definition == (
            catalogs[1].resolve('application.self_build.' + tool, '1.0.0').definition)


def test_candidate_search_is_published_only_to_its_new_discovery_version():
    services = _specialist_service('self_build.manage', [])
    catalogs = [default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            services, principal_id='capsule/reviewer', discovery_version=version),
        discovery_version=version,
    ) for version in (25, 26)]
    with pytest.raises(MediatedToolError, match='not registered'):
        catalogs[0].resolve('application.self_build.review_search', '1.0.0')
    definition = catalogs[1].resolve('application.self_build.review_search', '1.0.0').definition
    assert definition.effect == 'read_only'
    assert set(definition.as_dict()['argument_schema']['required']) == {
        'candidate_id', 'path', 'query',
    }


@pytest.mark.parametrize('tool_id,arguments,action', [
    ('application.self_build.status', {}, 'status'),
    ('application.self_build.author', {'payload_json': '{"action":"assess"}'}, 'assess'),
    ('application.self_build.author_state', {'payload_json': '{"action":"candidate","candidate_id":"saved"}'}, 'candidate'),
    ('application.self_build.qualify', {'candidate_id': 'saved'}, 'qualify'),
    ('application.self_build.baseline', {'candidate_id': 'saved'}, 'baseline'),
    ('application.self_build.review_summary', {'candidate_id': 'saved'}, 'review_summary'),
    ('application.self_build.review_state', {'candidate_id': 'saved'}, 'candidate'),
    ('application.self_build.review_file', {'candidate_id': 'saved', 'path': 'src/example.py'}, 'candidate_file'),
    ('application.self_build.review_search', {'candidate_id': 'saved', 'path': 'src/example.py', 'query': 'needle'}, 'candidate_search'),
    ('application.self_build.review_diff', {'candidate_id': 'saved', 'path': 'src/example.py'}, 'candidate_diff'),
    ('application.self_build.qualification_log', {'candidate_id': 'saved', 'log_sha256': 'a' * 64}, 'qualification_log'),
    ('application.self_build.review', {'candidate_id': 'saved', 'review_id': 'review',
        'verdict': 'approved', 'evidence_ids': ['exact-qualification']}, 'review'),
])
def test_candidate_tools_bind_fixed_actions_and_match_published_definition(tmp_path, tool_id, arguments, action):
    from pathlib import Path
    calls = []
    # review_state now projects a verified candidate journal, not a payload echo.
    journal = {
        'candidate_id': 'saved', 'operation_id': 'candidate-op', 'journal_sha256': 'a' * 64,
        'candidate_qualification': None, 'qualification_outcome': None,
        'prepared': {'candidate_plan': {'changes': []}, 'plan_sha256': 'b' * 64,
                     'candidate_manifest_sha256': 'c' * 64, 'candidate_tree_sha256': 'd' * 64},
    } if tool_id == 'application.self_build.review_state' else None
    if tool_id == 'application.self_build.qualify':
        from .test_task_build_result_summaries import qualification_result
        journal = qualification_result()
    services = _specialist_service('self_build.manage', calls, result=journal)
    version = 26 if action == 'candidate_search' else 7 if action in {'baseline', 'review_summary'} else 1
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/fixture', discovery_version=version), discovery_version=version)
    tool = registry.resolve(tool_id, '1.0.0')
    contract = json.loads((Path(__file__).resolve().parents[2] /
        'contracts/product/mediated-tool-definition.schema.json').read_text())
    Draft202012Validator(contract).validate(tool.definition.as_dict())
    context = MediatedToolContext(workspace_root=tmp_path, operation_id='candidate-op', workload_id='candidate-work',
        invocation_id='candidate-call', lease_id='lease', fencing_token=1, started_at_ns=time.time_ns())
    tool.handler(context, tool.definition.validate_arguments(arguments))
    assert calls[0]['payload']['action'] == action and calls[0]['principal_id'] == 'capsule/fixture'
    assert tool.definition.approval_required is (action in {'assess', 'qualify', 'review', 'baseline'})
    if 'payload_json' in arguments:
        with pytest.raises(ValueError, match='not permitted'):
            tool.handler(context, {'payload_json': '{"action":"promotion_handoff","candidate_id":"saved"}'})
    else:
        with pytest.raises(ValueError):
            tool.definition.validate_arguments({**arguments, 'action': 'promotion_handoff'})
        with pytest.raises(ValueError):
            tool.definition.validate_arguments({**arguments, 'approved_by': 'user'})
    assert len(calls) == 1
