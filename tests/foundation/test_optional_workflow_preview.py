"""Optional planning guidance must not change admission or legacy contracts."""
from copy import deepcopy

import pytest

from agent_rocko.mediated_application_services import _typed_request


@pytest.mark.parametrize('action', ['create_operation', 'create_workflow'])
def test_simple_plan_preview_is_optional_only_in_new_catalog(action):
    name = 'application.orchestrators.' + action
    legacy = _typed_request(name, discovery_version=66)
    current = _typed_request(name, discovery_version=67)
    old_phase = legacy['schema']['properties']['workloads']['items']['properties']['routing_phase']['description']
    phase = current['schema']['properties']['workloads']['items']['properties']['routing_phase']['description']
    assert 'Before creation, use orchestrators.read action=workload_context' in old_phase
    assert 'otherwise a separate preview is optional' in phase
    assert 'Create child agents first' in phase
    assert 'If tool access or context is uncertain' in phase
    restored = deepcopy(current)
    restored['schema']['properties']['workloads']['items']['properties']['routing_phase']['description'] = old_phase
    if action == 'create_workflow':
        assert 'Before creation, preview workloads AND' in legacy['description']
        assert 'For a simple plan with understood routes, tools and context, create directly' in current['description']
        assert 'Creation still validates the plan, initial context and reviewer independence' in current['description']
        assert 'Run only after successful creation' in current['description']
        assert 'Recovery needs positive max_repair_rounds' in current['description']
        restored['description'] = legacy['description']
    assert restored == legacy  # Exact same arguments, limits, effects and defaults.
