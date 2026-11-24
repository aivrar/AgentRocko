"""Real endpoint metadata must survive the fleet's strict catalog boundary."""
from types import SimpleNamespace
import pytest
from agent_rocko.endpoint_model_pool import EndpointModelPool
from agent_rocko.inference_team_specs import normalize_inference_model_routes,InferenceTeamPlanError
from .test_hosted_reasoning_controls import config


@pytest.mark.parametrize('effort',['none','low','high','max'])
def test_configured_endpoint_with_reasoning_does_not_break_fleet_status(effort):
    row={**config(),'reasoning_effort':effort}
    pool=EndpointModelPool([row],SimpleNamespace(),provider_limits={'deepseek':1})
    actual=pool.configured_model_routes()[0]
    assert actual['reasoning_effort']==effort
    base={k:v for k,v in actual.items() if k!='reasoning_effort'}
    assert normalize_inference_model_routes([actual])==normalize_inference_model_routes([base])


@pytest.mark.parametrize('effort',[None,True,1,'',' high','high ','x'*65])
def test_invalid_optional_reasoning_stays_a_catalog_error(effort):
    pool=EndpointModelPool([config()],SimpleNamespace(),provider_limits={'deepseek':1})
    row=pool.configured_model_routes()[0]
    with pytest.raises(InferenceTeamPlanError,match='reasoning effort'):
        normalize_inference_model_routes([{**row,'reasoning_effort':effort}])


def test_reasoning_support_does_not_open_the_catalog_to_private_owner_fields():
    pool=EndpointModelPool([{**config(),'reasoning_effort':'none'}],SimpleNamespace(),provider_limits={'deepseek':1})
    row=pool.configured_model_routes()[0]
    with pytest.raises(InferenceTeamPlanError,match='fields differ'):
        normalize_inference_model_routes([{**row,'credential_ref':'private-key-reference'}])


@pytest.mark.parametrize('effort', ['none', 'low', 'high', 'max'])
@pytest.mark.parametrize('needs_tools', [False, True])
def test_team_planning_checks_thinking_tools_before_adoption(effort, needs_tools):
    from agent_rocko.inference_team_specs import InferenceTeamSpecCatalog
    from .test_inference_team_specs import _team_catalog, _route

    _components, fleet, teams = _team_catalog()
    spec = next(row for row in teams['team_specs']
                if row['team_spec_id'] == 'general.quality-gated')
    worker = next(row for row in spec['roles'] if row['role_id'] == 'workers')
    assert worker['required_product_capabilities']
    if not needs_tools:
        worker['required_product_capabilities'] = []
    catalog = InferenceTeamSpecCatalog(fleet, catalog=teams)
    roles = [('conductor', 'orchestrator'), ('workers', 'worker'),
             ('verifier', 'verification'), ('reviewer', 'reviewer')]
    routes = [_route('route:' + rid, kind, capacity=4) for rid, kind in roles]
    routes[1].update(provider_id='deepseek', reasoning_effort=effort)
    args = dict(team_spec_ref='general.quality-gated@1.0.0', team_name='Tool compatibility',
                role_bindings=[{'role_id': rid, 'route_ref': 'route:' + rid} for rid, _ in roles])
    actual = catalog.plan(**args, model_routes=routes)
    if needs_tools and effort != 'none':
        assert actual['status'] == 'blocked'
        assert any('agent_tools_unsupported:route:workers' in blocker
                   for blocker in actual['blockers'])
    else:
        assert actual['status'] == 'review_ready'
        # Merely adding compatible selection metadata must not change a plan.
        without_metadata = [{k: v for k, v in row.items() if k != 'reasoning_effort'}
                            for row in routes]
        assert actual == catalog.plan(**args, model_routes=without_metadata)
