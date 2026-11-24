"""Planning inventory stays small without claiming availability or changing owners."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.optional_components import OptionalComponentStateAuthority
from .test_component_application_services import _catalog, _context


def setup(tmp_path):
    routes = [
        {"route_ref": "local.current", "provider_id": "agent-rocko-local", "model": "local",
         "capacity": 4, "privacy": "local", "supported_roles": ["worker"]},
        {"route_ref": "endpoint:review", "provider_id": "generic-api", "model": "review",
         "capacity": 1, "context_tokens": 65536, "privacy": "remote_allowed", "supported_roles": ["reviewer"]},
    ]
    statuses = [
        {"route_ref": "local.current", "published": True, "state": "ready", "active_health": None,
         "context_tokens": 65536, "request_context_tokens": 16384, "available_capacity": 4,
         "resource_admission": {"available": 0, "limit": 4, "reduced": True}},
        {"route_ref": "local.old", "published": False, "state": "stopped", "available_capacity": 0},
    ]
    calls = []

    def observe(kind, result, **details):
        calls.append((kind, details))
        return deepcopy(result)

    def forbidden(*args, **kwargs):
        pytest.fail("Discovery attempted model execution, lifecycle work, or a route probe")

    manager = SimpleNamespace(
        configured_model_routes=lambda: deepcopy(routes[:1]),
        list_status=lambda **kwargs: observe("full", statuses, **kwargs),
        plan_load=forbidden, load=forbidden, status=forbidden, release=forbidden,
    )
    resolver = SimpleNamespace(
        configured_model_routes=lambda: observe("catalog", routes),
        route_statuses=lambda: observe("snapshots", statuses), resolve=forbidden,
        endpoint_pool_error=None,
    )
    binding = {item.capability_id: item for item in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog()),
        model_fleet_manager=manager, model_route_resolver=resolver)}["models.fleet"]
    return binding, routes, statuses, calls


@pytest.mark.parametrize("stopped", [False, True])
def test_planning_view_retains_exact_context_pressure_and_unknown_status(tmp_path, stopped):
    binding, routes, statuses, calls = setup(tmp_path)
    if stopped:
        # The route may stop between catalog and status observations.
        statuses[0].update(state="stopped", published=False, available_capacity=0)
    result = binding.handler(_context("models:read"), {"action": "routes", "view": "planning"})
    assert result["configured_routes"] == routes
    assert result["route_statuses"] == statuses[:1]
    assert result["omitted_unconfigured_status_count"] == 1
    assert result["reservation_created"] is False and result["active_probes_performed"] is False
    assert result["private_endpoints_exposed"] is False
    assert "unknown" in result["guidance"]
    assert calls == [("catalog", {}), ("snapshots", {})]
    # The result is detached; observation grants no authority or owner mutation.
    result["route_statuses"][0]["resource_admission"]["available"] = 4
    assert statuses[0]["resource_admission"]["available"] == 0


def test_default_inventory_and_selection_contract_remain_explicit(tmp_path):
    binding, routes, statuses, calls = setup(tmp_path)
    payload = {"action": "routes"}
    before = binding.handler(_context("models:read"), payload)
    assert before == {"schema_version": 1, "routes": statuses, "configured_routes": routes,
                      "lmstudio_routes": [], "configuration_error": None, "private_endpoints_exposed": False}
    assert binding.handler(_context("models:read"), {**payload, "view": "full"}) == before
    assert payload == {"action": "routes"}
    capabilities = binding.handler(_context("models:read"), {"action": "capabilities"})
    assert capabilities["route_discovery"]["planning_query"] == {"action": "routes", "view": "planning"}


@pytest.mark.parametrize("extra", [
    {"view": None}, {"view": "ready_only"}, {"view": {}},
    {"view": "planning", "selection": {}},
])
def test_invalid_or_ambiguous_view_refuses_before_observations(tmp_path, extra):
    binding, _, _, calls = setup(tmp_path)
    with pytest.raises(ApplicationServiceError) as error:
        binding.handler(_context("models:read"), {"action": "routes", **extra})
    assert error.value.code == "models.fleet.invalid_request"
    assert calls == []
