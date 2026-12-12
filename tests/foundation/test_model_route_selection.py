"""Pre-dispatch choices must never infer, load, reserve or silently widen privacy."""
from types import SimpleNamespace

import pytest

from agent_rocko.model_route_selection import select_model_route


def criteria(**changes):
    return {"candidate_route_refs": ["local.one", "endpoint:remote"], "role": "worker",
            "minimum_context_tokens": 16384, "privacy": "local_only", **changes}


def inventory():
    routes = [dict(route_ref="local.one", provider_id="agent-rocko-local", model="local",
                   privacy="local", supported_roles=["worker"], context_tokens=65536),
              dict(route_ref="endpoint:remote", provider_id="hosted", model="remote",
                   privacy="remote_allowed", supported_roles=["worker", "reviewer"], context_tokens=32768)]
    statuses = [dict(route_ref=ref, published=True, available_capacity=1, active_health=None,
                     request_context_tokens=16384) for ref in ("local.one", "endpoint:remote")]
    return routes, statuses


def _full(status, queued):
    status.update(available_capacity=0, queueing_enabled=True, queued_invocation_count=queued)


def test_a_full_route_with_a_line_is_used_only_when_nothing_is_free():
    routes, statuses = inventory()
    _full(statuses[0], 0)
    result = select_model_route(criteria(privacy='remote_allowed'), routes=routes, statuses=statuses)
    assert result['selected_route_ref'] == 'endpoint:remote' and result['selected_waits_in_line'] is False
    assert result['candidates'][0]['eligible'] is True


def test_when_every_route_is_full_the_shortest_line_wins_and_ties_keep_preference_order():
    routes, statuses = inventory()
    _full(statuses[0], 3)
    _full(statuses[1], 1)
    options = criteria(privacy='remote_allowed')
    result = select_model_route(options, routes=routes, statuses=statuses)
    assert result['state'] == 'selected' and result['selected_waits_in_line'] is True
    assert result['selected_route_ref'] == 'endpoint:remote'
    assert result['candidates'][0]['queued_invocation_count'] == 3
    _full(statuses[1], 3)
    assert select_model_route(options, routes=routes, statuses=statuses)['selected_route_ref'] == 'local.one'


def test_a_rate_limited_or_refusing_full_route_is_not_a_line():
    routes, statuses = inventory()
    _full(statuses[0], 0)
    statuses[0]['cooldown_seconds'] = 5
    statuses[1].update(available_capacity=0, queueing_enabled=False)
    result = select_model_route(criteria(privacy='remote_allowed'), routes=routes, statuses=statuses)
    assert result['state'] == 'unavailable' and result['selected_waits_in_line'] is False
    assert result['candidates'][0]['reasons'] == ['rate_limited'] and result['candidates'][1]['reasons'] == ['busy']


def test_private_selection_uses_actual_per_slot_context_and_reports_remote_rejection():
    routes, statuses = inventory()
    result = select_model_route(criteria(), routes=routes, statuses=statuses)
    assert result['selected_route_ref'] == 'local.one'
    assert result['candidates'][0]['context_tokens'] == 16384
    assert result['candidates'][1]['reasons'] == ['remote_not_allowed']
    assert result['active_probes_performed'] is result['reservation_created'] is result['role_quality_assessed'] is False
    statuses[0]['request_context_tokens'] = 8192
    result = select_model_route(criteria(), routes=routes, statuses=statuses)
    assert result['state'] == 'unavailable' and result['selected_route_ref'] is None
    assert result['candidates'][0]['reasons'] == ['context_too_small']
    del statuses[0]['request_context_tokens']
    assert select_model_route(criteria(), routes=routes, statuses=statuses)['candidates'][0]['reasons'] == ['context_unknown']


@pytest.mark.parametrize('change,reason', [('busy','busy'), ('unpublished','not_published'),
    ('unhealthy','unhealthy'), ('unknown','availability_unknown'), ('excluded','excluded'), ('role','role_not_supported')])
def test_explicit_alternate_requires_permission_and_records_rejection(change, reason):
    routes, statuses = inventory()
    options = criteria(privacy='remote_allowed')
    if change == 'busy': statuses[0]['available_capacity'] = 0
    if change == 'unpublished': statuses[0]['published'] = False
    if change == 'unhealthy': statuses[0]['active_health'] = False
    if change == 'unknown': statuses.pop(0)
    if change == 'excluded': options['exclude_route_refs'] = ['local.one']
    if change == 'role': routes[0]['supported_roles'] = ['reviewer']
    result = select_model_route(options, routes=routes, statuses=statuses)
    assert result['selected_route_ref'] == 'endpoint:remote'
    assert reason in result['candidates'][0]['reasons']
    assert len(result['selection_sha256']) == 64


@pytest.mark.parametrize('changes', [{'candidate_route_refs': []}, {'candidate_route_refs':['x','x']},
    {'minimum_context_tokens':True}, {'privacy':'auto'}, {'role':'anything'},
    {'exclude_route_refs':['outside']}, {'unknown':1}])
def test_invalid_request_is_refused(changes):
    with pytest.raises(ValueError):
        select_model_route(criteria(**changes), routes=[], statuses=[])


def test_duplicate_inventory_is_not_silently_replaced():
    routes, statuses = inventory()
    with pytest.raises(ValueError, match='Duplicate'):
        select_model_route(criteria(), routes=routes+[routes[0]], statuses=statuses)


def test_team_plan_accepts_context_metadata_without_changing_existing_binding():
    from agent_rocko.inference_team_specs import normalize_inference_model_routes, InferenceTeamPlanError
    from .test_inference_team_specs import _route
    route = _route('model-route:worker', 'worker')
    before = normalize_inference_model_routes([route])
    assert normalize_inference_model_routes([{**route, 'context_tokens':16384}]) == before
    assert normalize_inference_model_routes([{**route, 'context_tokens':None}]) == before
    for changes in ({'context_tokens':True}, {'context_tokens':-1}, {'surprise':1}):
        with pytest.raises(InferenceTeamPlanError):
            normalize_inference_model_routes([{**route, **changes}])


def test_real_endpoint_selection_service_reads_occupancy_without_network(tmp_path):
    from agent_rocko.endpoint_model_pool import EndpointModelPool
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from .test_component_application_services import _catalog, _context
    pool = EndpointModelPool([dict(route_ref='endpoint:remote', provider_id='hosted',
        endpoint='https://example.test/v1', model='remote', privacy='remote_allowed',
        context_tokens=32768, capacity=1)], SimpleNamespace(), provider_limits={'hosted':1})
    def forbidden(*args, **kwargs):
        pytest.fail('Selection attempted inference or binding')
    pool._executors['endpoint:remote'].adapter.execute = forbidden
    resolver = ProductionModelRouteExecutionResolver(None,None)
    resolver.endpoint_pool = pool
    resolver.resolve = forbidden
    authority = OptionalComponentStateAuthority(tmp_path/'state', catalog=_catalog())
    binding = {b.capability_id:b for b in build_component_application_service_bindings(
        authority,model_route_resolver=resolver)}['models.fleet']
    selected = binding.handler(_context('models:read'), {'action':'routes','selection':criteria(
        candidate_route_refs=['endpoint:remote'], privacy='remote_allowed')})['selection']
    assert selected['selected_route_ref'] == 'endpoint:remote'
    assert selected['candidates'][0]['context_tokens'] == 32768
    pool._executors['endpoint:remote']._permits.active = 1
    busy = binding.handler(_context('models:read'), {'action':'routes','selection':criteria(
        candidate_route_refs=['endpoint:remote'], privacy='remote_allowed')})['selection']
    assert busy['selected_route_ref'] == 'endpoint:remote' and busy['selected_waits_in_line'] is True
    assert busy['candidates'][0]['reasons'] == [] and busy['candidates'][0]['queued_invocation_count'] == 0
    from agent_rocko.application_services import ApplicationServiceError
    resolver.configured_model_routes = forbidden
    resolver.route_statuses = forbidden
    with pytest.raises(ApplicationServiceError) as rejected:
        binding.handler(_context('models:read'), {'action':'routes','selection':criteria(privacy='auto')})
    assert rejected.value.status == 400
