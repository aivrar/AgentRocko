"""Route discovery needs no invented deployment-planner arguments."""
import pytest
from agent_rocko.mediated_application_services import _typed_request,application_service_tool_catalog,typed_application_payload,_available_routes_page
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_orchestrator_tool_route_catalog import _context
from .test_mediated_application_services import _specialist_service


def test_route_inventory_is_a_no_argument_read_on_the_existing_service(tmp_path):
    calls=[]
    services=_specialist_service('orchestrators.read',calls,result={'capsule_id':'rocko','routes':[]})
    catalog=application_service_tool_catalog(services,principal_id='capsule/rocko',discovery_version=87)
    registry=default_mediated_tool_registry(application_tool_catalog=catalog,discovery_version=87)
    tool=registry.resolve('application.models.available_routes','1.0.0')
    assert tool.definition.effect == 'read_only' and not tool.definition.approval_required
    tool.handler(_context(tmp_path),tool.definition.validate_arguments({}))
    assert calls[-1]['payload'] == {'action':'model_selection','capsule_id':'rocko'}
    with pytest.raises(ValueError):tool.definition.validate_arguments({'action':'team_apply'})


def test_historical_catalog_and_share_description_keep_their_exact_versions():
    assert _typed_request('application.models.available_routes',discovery_version=86) is None
    old=_typed_request('application.orchestrators.share_agent_with_user','capsule/rocko',discovery_version=86)
    new=_typed_request('application.orchestrators.share_agent_with_user','capsule/rocko',discovery_version=87)
    assert 'does not revoke' not in old['description']
    assert 'does not revoke' in new['description']


def test_compact_pages_cover_routes_without_private_or_duplicate_rows():
    import json
    rows=[dict(route_ref=f'endpoint:{index:03d}',model='large-name'*30,
        context_tokens=1048576,capacity=2,private_endpoint='private',credential_ref='secret') for index in range(70)]
    seen=[];after=''
    while True:
        page=_available_routes_page({'routes':rows,'capsule_id':'rocko'},after)
        assert len(json.dumps(page,ensure_ascii=False,separators=(',',':')).encode()) <= 8192
        assert 'private' not in json.dumps(page) and 'secret' not in json.dumps(page)
        seen.extend(row['route_ref'] for row in page['routes'])
        if not page['has_more']:break
        after=page['next_after_route_ref']
    assert seen == [row['route_ref'] for row in rows]


def test_repeated_route_reference_cannot_be_silently_skipped_by_cursor():
    rows=[{'route_ref':f'endpoint:{index:03d}','model':'same'} for index in range(33)]
    rows.append(dict(rows[31]))
    with pytest.raises(ValueError,match='repeat a route reference'):
        _available_routes_page({'routes':rows,'capsule_id':'rocko'})


def test_new_compact_inventory_shows_shared_busy_capacity_without_private_fields():
    row = {'route_ref':'model-route:cli/grok','model':'grok','capacity':1,'available_capacity':0,
           'capacity_state':'saturated','capacity_group':'cli-0123456789abcdef01234567','profile':'private'}
    old = _available_routes_page({'routes':[row], 'capsule_id':'rocko'})
    new = _available_routes_page({'routes':[row], 'capsule_id':'rocko', 'selected_route_ref':row['route_ref']}, capacity_snapshot=True)
    assert 'available_capacity' not in old['routes'][0]
    assert new['routes'][0]['available_capacity'] == 0
    assert new['routes'][0]['capacity_group'] == row['capacity_group']
    assert new['current_capacity_group'] == row['capacity_group'] and new['current_route_ref'] == row['route_ref']
    assert 'profile' not in new['routes'][0] and 'advisory' in new['availability']
    assert _typed_request('application.models.available_routes',discovery_version=87)['result_view'] == 'available_routes_v1'
    assert _typed_request('application.models.available_routes',discovery_version=88)['result_view'] == 'available_routes_v1'
    assert _typed_request('application.models.available_routes',discovery_version=89)['result_view'] == 'available_routes_v2'
    old_description = _typed_request('application.models.available_routes',discovery_version=89)['description']
    new = _typed_request('application.models.available_routes',discovery_version=90)
    assert 'includes your own active turn' in old_description
    assert 'your next model call competes' in new['description'].lower()
    assert new['result_view'] == 'available_routes_v2'


def test_capacity_inventory_v2_preserves_cooling_v1_unchanged():
    hold = dict(cooldown_seconds=30, cooldown_until=1800000000, cooldown_state='out', cooldown_reason='limit',
                cooldown_scope='this_model', cooldown_note='Wait', held_note='Until 12:00')
    value = {'routes': [dict(route_ref='endpoint:a', capacity_state='saturated', **hold)]}
    assert _available_routes_page(value)['routes'] == [{'route_ref': 'endpoint:a'}]
    assert hold.items() <= _available_routes_page(value, capacity_snapshot=True)['routes'][0].items()


def test_new_inventory_handler_exposes_live_snapshot_without_dispatch(tmp_path):
    calls = []
    row = {'route_ref':'model-route:cli/grok', 'model':'grok', 'capacity':1, 'display_name':'Grok \u00b7 model',
           'capacity_group':'cli-0123456789abcdef01234567', 'available_capacity':0,
           'capacity_state':'saturated', 'profile':'private'}
    services = _specialist_service('orchestrators.read', calls, result={'capsule_id':'rocko','routes':[row]})
    catalog = application_service_tool_catalog(services, principal_id='capsule/rocko', discovery_version=89)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=89)
    tool = registry.resolve('application.models.available_routes','1.0.0')
    result = tool.handler(_context(tmp_path), tool.validate_arguments({}))['result']
    assert result['routes'][0]['available_capacity'] == 0
    assert result['routes'][0]['capacity_state'] == 'saturated'
    assert result['routes'][0]['display_name'] == 'Grok \u00b7 model'
    assert 'profile' not in result['routes'][0]
    assert calls[-1]['payload'] == {'action':'model_selection','capsule_id':'rocko'}
