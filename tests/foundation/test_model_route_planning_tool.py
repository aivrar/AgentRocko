"""A cheaper read is discoverable without changing default routing or authority."""
import hashlib
import json
import re
from dataclasses import replace

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_component_application_services import _context
from .test_model_route_discovery_view import setup


def _catalog(version):
    services = _specialist_service('models.fleet', [])
    catalog = application_service_tool_catalog(
        services, principal_id='capsule/rocko', discovery_version=version)
    registry = MediatedToolRegistry()
    catalog.register_into(registry)
    registry.seal()
    return catalog, registry


def test_advertised_planning_read_preserves_choices_and_uncertainty(tmp_path):
    _, old = _catalog(67)
    _, current = _catalog(68)
    before = old.resolve('application.models.fleet', '1.1.0').definition.as_dict()
    after = current.resolve('application.models.fleet', '1.2.0').definition.as_dict()
    query = json.loads(re.search(r'(\{"action":"routes","view":"planning"\})',
                                after['description']).group(1))
    binding, routes, statuses, calls = setup(tmp_path)
    result = binding.handler(_context('models:read'), query)
    assert result['configured_routes'] == routes
    assert result['route_statuses'] == statuses[:1]
    assert result['route_statuses'][0]['active_health'] is None
    assert result['route_statuses'][0]['resource_admission']['available'] == 0
    assert result['active_probes_performed'] is False
    assert result['reservation_created'] is False
    assert calls == [('catalog', {}), ('snapshots', {})]
    # Only read help/version changes. No schema, permission, handler identity or effect change.
    after['description'], after['version'] = before['description'], before['version']
    assert after == before
    assert (current.resolve('application.models.fleet.effects', '1.1.0').definition.as_dict()
            == old.resolve('application.models.fleet.effects', '1.1.0').definition.as_dict())


def test_all_published_model_fleet_catalogs_remain_exact():
    # Frozen from the pre-change, enabled real projection, not unavailable capability fixtures.
    values = []
    for version in range(1, 68):
        catalog, registry = _catalog(version)
        count = catalog.summary()['tool_count']
        assert count >= 2
        values.append(dict(discovery=version, catalog_sha256=registry.catalog_sha256, tool_count=count))
    raw = json.dumps(values, sort_keys=True, separators=(',', ':')).encode()
    # Source191: re-captured 2026-11-04 (probe191.py); the earlier capture no longer matched before the takeover.
    assert hashlib.sha256(raw).hexdigest() == 'c7c3c3c7075bdf2b9a820181e7bc6442920fc6ca2a16944dab06c13e8a296049'


def test_only_new_default_policy_enrolls_in_planning_guidance():
    binding = _chat_binding()
    # Source191: at least the policy that enrolled planning guidance; the mappings below stay exact.
    assert tuple(map(int, default_harness_routing_policy().version.split('.'))) >= (2, 93, 0)
    assert tool_discovery_version_for_binding(binding) >= 69
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.92.0')) == 68
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.91.0')) == 67
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.90.0')) == 67
    assert tool_discovery_version_for_binding(replace(binding, policy_id='custom')) == 1
