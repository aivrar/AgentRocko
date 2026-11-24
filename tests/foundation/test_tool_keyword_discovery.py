"""Bounded discoverability without widening tool authority or legacy replay."""
from dataclasses import replace

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from .test_mediated_discovery_versions import _context, _registry
from .test_mediated_tool_execution import _environment, _executor


def page(registry, context, **arguments):
    entry = registry.resolve('tool.catalog_page', '1.2.0')
    return entry.handler(context, entry.definition.validate_arguments(arguments))


def test_plain_keywords_find_file_reader_without_hiding_description_matches(tmp_path):
    registry, context = _registry(23), _context(tmp_path)
    ids = lambda result: [row['tool_id'] for row in result['tools']]
    assert 'repository.read_range' in ids(page(registry, context, query='read file'))
    assert page(registry, context, query='  READ   file  ')['tools'] == page(registry, context, query='read file')['tools']
    result = page(registry, context, query='file', limit=64)
    assert ids(result).index('repository.file_hash') < ids(result).index('repository.read_range')
    assert page(registry, context, query='read no_such_keyword')['match_count'] == 0
    assert page(registry, context, query='read_range')['tools'][0]['tool_id'] == 'repository.read_range'
    assert page(registry, context, query='read_range')['match_count'] == 1


def test_ranked_pages_are_stable_complete_and_do_not_duplicate_results(tmp_path):
    registry, context = _registry(23), _context(tmp_path)
    whole = page(registry, context, query='file', limit=64)
    found, offset = [], 0
    while True:
        part = page(registry, context, query='file', limit=1, offset=offset)
        assert part['match_count'] == whole['match_count']
        found.extend(part['tools'])
        if part['next_offset'] is None:
            break
        offset = part['next_offset']
    assert found == whole['tools']
    assert len({row['tool_id'] for row in found}) == len(found)


def test_keyword_matching_uses_only_visible_role_manifest(tmp_path):
    registry, context = _registry(23, allowed=('history.read',)), _context(tmp_path)
    assert page(registry, context, query='contracts read')['match_count'] == 0
    schema = registry.resolve('tool.schema', '1.3.0')
    with pytest.raises(LookupError):
        schema.handler(context, {'tool_id': 'application.contracts.read'})
    for query in ('history.read', 'application.history.read'):
        assert [row['tool_id'] for row in page(registry, context, query=query)['tools']] == ['application.history.read']


def test_new_policy_enrolls_only_new_binding_and_legacy_matching_is_unchanged(tmp_path):
    current = default_harness_routing_policy().bind('chat', _context(tmp_path).routing_binding.route, core_system_prompt='Core')
    assert tool_discovery_version_for_binding(current) >= 43  # Source191: at least; the older mappings stay exact.
    assert tool_discovery_version_for_binding(replace(current, policy_version='2.30.0')) == 22
    assert tool_discovery_version_for_binding(replace(current, policy_id='custom.policy')) == 1
    legacy = _registry(22)
    handler = legacy.resolve('tool.catalog_page', '1.1.0').handler
    assert handler(_context(tmp_path), {'query':'read file'})['match_count'] == 0
    assert [row['tool_id'] for row in handler(_context(tmp_path), {'query':'file'})['tools']] == ['repository.file_hash']
    assert _registry(23).catalog_sha256 != legacy.catalog_sha256


def test_keyword_page_replays_without_repeating_execution(tmp_path):
    environment = _environment(tmp_path)
    registry = default_mediated_tool_registry(include_model_discovery=True, discovery_version=23)
    invocation = environment.invocation('keywords-v23', tool_id='tool.catalog_page', tool_version='1.2.0',
                                        arguments={'query':'read file', 'limit':2})
    first = _executor(environment, registry).execute(invocation, environment.binding)
    second = _executor(environment, registry).execute(invocation, environment.binding)
    assert first.result == second.result and second.receipt.replayed
    assert any(row['tool_id'] == 'repository.read_range' for row in first.result['tools'])
