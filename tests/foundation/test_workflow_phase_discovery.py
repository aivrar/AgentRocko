"""New help must expose phase fit without changing saved catalogs or authority."""
from copy import deepcopy
from dataclasses import replace

from agent_rocko.mediated_application_services import _typed_request, application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_mediated_application_services import _chat_binding, _specialist_service


def test_phase_guidance_is_versioned_and_does_not_change_arguments_or_permissions():
    for tool in ('application.orchestrators.create_operation', 'application.orchestrators.create_workflow'):
        old = _typed_request(tool, None, discovery_version=35)
        new = _typed_request(tool, None, discovery_version=36)
        def get(x):
            return x['schema']['properties']['workloads']['items']['properties']['routing_phase']
        assert 'Supplied repository analysis:' in get(old)['description']
        assert 'workflows do not inspect files' in get(new)['description']
        restored = deepcopy(new)
        get(restored)['description'] = get(old)['description']
        assert restored == old
        assert _typed_request(tool, None, discovery_version=35) == old


def test_focused_lookup_guidance_changes_only_current_generic_description():
    binding = _chat_binding()
    for capability in ('contracts.read', 'orchestrators.read'):
        def registry(version):
            return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
                _specialist_service(capability, []), principal_id='capsule/rocko', discovery_version=version),
                discovery_version=version)
        old = registry(35).schema('application.' + capability, replace(binding, policy_version='2.48.0'))
        new = registry(36).schema('application.' + capability, binding)
        assert old['description'] != new['description']
        restored = dict(new)
        restored['description'] = old['description']
        assert restored == old
