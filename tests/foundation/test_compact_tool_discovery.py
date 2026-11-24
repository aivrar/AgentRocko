"""Search discovers exact visible tools without flooding constrained contexts."""
import json

from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry, declare_application_service_catalog
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_mediated_discovery_versions import _context, _registry
from .test_mediated_tool_execution import _environment, _executor


def catalog(version):
    services = ApplicationServiceRegistry()
    definitions = declare_application_service_catalog(services)
    services.freeze()
    snapshot = {'capabilities': [
        {'capability_id': d.capability_id, 'status': {'accepts_requests': True}} for d in definitions
    ]}
    application = application_service_tool_catalog(services, principal_id='capsule/rocko',
        discovery_version=version, catalog_snapshot=snapshot)
    return default_mediated_tool_registry(application_tool_catalog=application,
        include_model_discovery=True, discovery_version=version)


def page(registry, context, **arguments):
    row = next(r for r in registry.manifest(context.routing_binding)['tools'] if r['tool_id'] == 'tool.catalog_page')
    entry = registry.resolve(row['tool_id'], row['version'])
    return entry.handler(context, entry.definition.validate_arguments(arguments))


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def test_observed_child_search_includes_creation_despite_extra_keyword(tmp_path):
    context = _context(tmp_path)
    old = page(catalog(42), context, query='capsule create child agent', limit=8)
    assert 'application.orchestrators.create' not in {r['tool_id'] for r in old['tools']}
    new = page(catalog(43), context, query='capsule create child agent', limit=8)
    assert 'application.orchestrators.create' in {r['tool_id'] for r in new['tools']}


def test_observed_contract_search_prefers_identifier_and_bounds_default_result(tmp_path):
    context = _context(tmp_path)
    old = page(catalog(42), context, query='contracts read examples')
    assert old['tools'][0]['tool_id'] != 'application.contracts.read'
    assert len(encoded(old)) > 32 * 1024
    registry = catalog(43)
    new = page(registry, context, query='contracts read examples')
    assert new['tools'][0]['tool_id'] == 'application.contracts.read'
    assert new['limit'] == 8 and len(new['tools']) <= 8
    assert len(encoded(new)) < 8 * 1024
    assert 'tool.schema' in new['next_step']
    for row in new['tools']:
        full = registry.schema(row['tool_id'], context.routing_binding)
        assert full['description'].startswith(row['description'])
        assert len(row['description'].encode()) <= 512
        assert row['description_truncated'] == (row['description'] != full['description'])


def test_byte_limited_pages_are_complete_stable_and_nonempty(tmp_path):
    registry, context = catalog(43), _context(tmp_path)
    found, offset = [], 0
    while True:
        result = page(registry, context, limit=64, offset=offset)
        assert len(encoded(result)) <= 16 * 1024
        assert result['tools']
        found.extend(row['tool_id'] for row in result['tools'])
        if result['next_offset'] is None:
            break
        assert result['next_offset'] > offset
        offset = result['next_offset']
    expected = [row['tool_id'] for row in registry.manifest(context.routing_binding)['tools']]
    assert found == expected and len(found) == len(set(found))


def test_exact_names_and_visible_scope_stay_authoritative(tmp_path):
    context = _context(tmp_path)
    registry = _registry(43, allowed=('history.read',))
    assert page(registry, context, query='application.contracts.read')['tools'] == []
    result = page(registry, context, query='history.read')
    assert result['match_count'] == 1
    assert result['tools'][0]['tool_id'] == 'application.history.read'
    assert page(registry, context, query='zz_nonexistent_keyword')['tools'] == []


def test_utf8_summary_is_explicit_and_full_schema_remains_exact(tmp_path):
    services = ApplicationServiceRegistry()
    services.declare(ApplicationServiceDefinition('fixture.unicode', '\U0001f642' * 125))
    services.freeze()
    snapshot = {'capabilities': [{'capability_id': 'fixture.unicode', 'status': {'accepts_requests': True}}]}
    app = application_service_tool_catalog(services, principal_id='capsule/rocko',
        discovery_version=43, catalog_snapshot=snapshot)
    registry = default_mediated_tool_registry(application_tool_catalog=app,
        include_model_discovery=True, discovery_version=43)
    context = _context(tmp_path)
    result = page(registry, context, query='fixture.unicode')
    row = result['tools'][0]
    assert row['description_truncated'] and '\ufffd' not in row['description']
    assert len(row['description'].encode('utf-8')) <= 512
    schema = registry.resolve('tool.schema', '1.3.0').handler(context, {'tool_id': row['tool_id']})['tool']
    assert schema['description'].startswith(row['description'])
    assert '\U0001f642' * 125 in schema['description']


def test_compact_catalog_result_replays_without_rerunning_search(tmp_path):
    env = _environment(tmp_path)
    registry = default_mediated_tool_registry(include_model_discovery=True, discovery_version=43)
    invocation = env.invocation('compact-page', tool_id='tool.catalog_page', tool_version='1.3.0',
                                arguments={'query': 'read file', 'limit': 2})
    first = _executor(env, registry).execute(invocation, env.binding)
    again = _executor(env, registry).execute(invocation, env.binding)
    assert again.receipt.replayed and again.result == first.result
    assert len(env.graph.artifact_store.read(first.receipt.result_artifact)) <= 16 * 1024
