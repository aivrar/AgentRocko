"""Native pool pressure stays distinct from the calling harness's own slots."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.browser_vision import BrowserVision
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.inference_fleet_status import _model_route_statuses
from agent_rocko.local_primary import LocalPrimaryExecutor
from .test_inference_model_fleet import _configuration


@pytest.mark.parametrize('mode', ['reduced', 'legacy', 'draining', 'changed', 'unpublished'])
@pytest.mark.parametrize('harness_capacity', [1, 4])
def test_primary_bridge_and_harness_keep_both_capacity_limits(mode, harness_capacity):
    config = replace(_configuration(18561), capacity=4)
    recovery = dict(basis='configured_ceiling_with_pressure_recovery', limit=2,
                    active_dispatches=2, available=0, reduced=True, requires_fresh_headroom=True)
    status = dict(configuration_sha256=config.semantic_sha256, state='ready', published=True,
                  active_health=None, worker_generation=7, active_invocation_count=2,
                  available_capacity=2, resource_admission=recovery)
    if mode == 'legacy':
        status.pop('resource_admission')
    elif mode == 'changed':
        status['configuration_sha256'] = 'f' * 64
    elif mode == 'unpublished':
        status.update(state='stopped', published=False, available_capacity=0)
        status['resource_admission'] = dict(recovery, available=0)
    observations = []

    def observe(instance_id, *, probe_health):
        assert instance_id == config.instance_id and probe_health is False
        observations.append(instance_id)
        return status

    executor = LocalPrimaryExecutor(SimpleNamespace(status=observe), config)
    direct = executor.primary_status()
    if mode not in ('legacy', 'changed'):
        assert direct['resource_admission'] == recovery
    if mode == 'changed':
        assert 'resource_admission' not in direct and not direct['published']
    runtime = SimpleNamespace(worker=executor, reviewer=None,
                              route_activity=lambda _: dict(active_invocation_count=0, accepting=mode != 'draining'))
    bootstrap = HarnessBootstrap(runtime, None, worker_capacity=harness_capacity)
    row = bootstrap.fixed_route_statuses()[0]
    projected = _model_route_statuses([row])['model-route:worker']
    expected = min(harness_capacity, 2) if mode == 'legacy' else 0
    assert projected['effective_available_capacity'] == expected
    assert projected['capacity'] == harness_capacity
    assert projected['active_invocation_count'] == 0  # This caller has no active turn.
    native = projected['local_model_admission']
    assert native['capacity'] == 4
    if mode != 'changed':
        assert native['active_invocation_count'] == 2
    assert len(observations) == 2


@pytest.mark.parametrize('legacy', [False, True])
def test_vision_listing_explains_reduced_availability_without_loading_or_probing(legacy):
    row = dict(route_ref='local.vision', served_model_id='vision', request_context_tokens=32768,
               available_capacity=2, published=True, projector={'runtime_vision_verified': True})
    recovery = dict(basis='configured_ceiling_with_pressure_recovery', limit=2,
                    active_dispatches=2, available=0, reduced=True, requires_fresh_headroom=True)
    if not legacy:
        row['resource_admission'] = recovery
    observations = []

    def statuses(*, probe_health):
        assert probe_health is False
        observations.append(True)
        return [row, dict(row, route_ref='hidden', published=False)]

    routes = BrowserVision(None, SimpleNamespace(list_status=statuses)).routes()
    assert len(routes) == 1 and routes[0]['available_capacity'] == 2
    assert routes[0]['effective_available_capacity'] == (2 if legacy else 0)
    if not legacy:
        assert routes[0]['resource_admission'] == recovery
    assert observations == [True]


def test_aggregate_uses_effective_capacity_and_refuses_a_false_ready_claim(tmp_path):
    from agent_rocko.inference_fleet_presets import InferenceFleetPresetCatalog
    from agent_rocko.inference_fleet_status import InferenceFleetStatusProjection, InferenceFleetStatusError
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from .test_inference_fleet_status import _route

    authority = OptionalComponentStateAuthority(tmp_path / 'components')
    projection = InferenceFleetStatusProjection(InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog))
    raw = dict(route_ref='model-route:worker', state='ready', published=True, active_health=True,
               worker_generation=1, capacity=1, active_invocation_count=0, available_capacity=1,
               effective_available_capacity=0, queued_invocation_count=0, queueing_enabled=False,
               capacity_state='available', local_model_admission=dict(
                   capacity=4, active_invocation_count=2, available_capacity=2,
                   resource_admission=dict(basis='configured_ceiling_with_pressure_recovery', limit=2,
                                           active_dispatches=2, available=0, reduced=True, requires_fresh_headroom=True)))
    arguments = dict(component_state=authority.observe(), model_routes=[dict(_route(), capacity=1)],
                     model_route_statuses=[raw])
    route = projection.project(**arguments)['configured_model_routes'][0]
    assert route['request_readiness_state'] == 'resource_recovery_wait'
    assert route['available_capacity'] == 1 and route['effective_available_capacity'] == 0
    raw['effective_available_capacity'] = 1
    with pytest.raises(InferenceFleetStatusError, match='effective availability'):
        projection.project(**arguments)
