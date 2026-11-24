"""A shared group hint is a configuration fact, never a reservation."""
import json
from agent_rocko.mediated_application_services import _available_routes_page, _typed_request


def test_shared_group_hint_only_when_both_groups_are_known():
    rows = [
        {'route_ref':'cli:own', 'capacity_group':'cli-a', 'capacity':1},
        {'route_ref':'cli:same', 'capacity_group':'cli-a', 'capacity':1},
        {'route_ref':'cli:other', 'capacity_group':'cli-b', 'capacity':1},
        {'route_ref':'endpoint:missing', 'capacity':1},
        {'route_ref':'endpoint:null', 'capacity_group':None, 'capacity':1},
    ]
    value = {'capsule_id':'fixture','selected_route_ref':'cli:own','routes':rows}
    out = _available_routes_page(value, capacity_snapshot=True)
    by_ref = {row['route_ref']:row for row in out['routes']}
    assert by_ref['cli:own']['shares_your_capacity_group'] is True
    assert by_ref['cli:same']['shares_your_capacity_group'] is True
    assert by_ref['cli:other']['shares_your_capacity_group'] is False
    assert by_ref['endpoint:missing']['shares_your_capacity_group'] is None
    assert by_ref['endpoint:null']['shares_your_capacity_group'] is None
    assert 'null means unknown' in out['capacity_group_note']
    assert 'advisory' in out['availability']
    for ref in ('endpoint:missing','endpoint:null','not-present'):
        unknown = _available_routes_page({**value, 'selected_route_ref':ref}, capacity_snapshot=True)
        assert all(row['shares_your_capacity_group'] is None for row in unknown['routes'])
    old = _available_routes_page(value, capacity_snapshot=False)
    assert 'capacity_group_note' not in old
    assert all('shares_your_capacity_group' not in row and 'capacity_group' not in row for row in old['routes'])


def test_shared_group_hint_preserves_page_bound_and_cursor_coverage():
    rows = [{'route_ref':f'cli:{i:03}', 'capacity_group':'a' if i%2 else 'b',
             'model':'m'*180, 'capacity':1} for i in range(70)]
    value={'capsule_id':'fixture','selected_route_ref':'cli:001','routes':rows}
    found=[];after=''
    while True:
        page=_available_routes_page(value, after, capacity_snapshot=True)
        assert len(page['routes']) <= 32
        assert len(json.dumps(page,ensure_ascii=False,separators=(',',':')).encode()) <= 8192
        found.extend(row['route_ref'] for row in page['routes'])
        if not page['has_more']:break
        after=page['next_after_route_ref']
    assert found == [row['route_ref'] for row in rows]


def test_existing_tool_descriptions_remain_versioned_and_unchanged():
    assert _typed_request('application.models.available_routes',discovery_version=89)['result_view']=='available_routes_v2'
    assert 'your next model call competes' in _typed_request('application.models.available_routes',discovery_version=90)['description'].lower()


def test_current_tool_text_says_a_full_route_means_waiting_in_line():
    current = _typed_request('application.models.available_routes',discovery_version=92)['description']
    assert 'waits in line' in current and 'shortest line' in current
    assert 'Prefer another group' not in current
    assert 'Prefer another group' in _typed_request('application.models.available_routes',discovery_version=91)['description']


def test_page_size_scales_only_for_a_known_larger_current_context():
    rows = [{'route_ref':f'cli:{i:03}', 'model':'m'*450, 'context_tokens':32768} for i in range(24)]
    value = {'capsule_id':'fixture', 'selected_route_ref':'cli:000', 'routes':rows}
    large = _available_routes_page(value, capacity_snapshot=True)
    assert len(json.dumps(large,ensure_ascii=False,separators=(',',':')).encode()) > 8192
    assert len(json.dumps(large,ensure_ascii=False,separators=(',',':')).encode()) <= 16384
    assert not large['has_more'] and len(large['routes']) == 24
    for context in (8192, 32767, None, True):
        small = {**value, 'routes':[{**row, 'context_tokens':context} for row in rows]}
        page = _available_routes_page(small, capacity_snapshot=True)
        assert len(json.dumps(page,ensure_ascii=False,separators=(',',':')).encode()) <= 8192
        assert page['has_more']
    no_selected = _available_routes_page({**value, 'selected_route_ref':'unknown'}, capacity_snapshot=True)
    assert len(json.dumps(no_selected,ensure_ascii=False,separators=(',',':')).encode()) <= 8192
    old = _available_routes_page(value)
    assert len(json.dumps(old,ensure_ascii=False,separators=(',',':')).encode()) <= 8192


def test_cursor_preserves_all_routes_when_page_limit_changes_between_reads():
    rows = [{'route_ref':f'cli:{i:03}', 'model':'m'*450, 'context_tokens':8192} for i in range(50)]
    small = {'capsule_id':'fixture', 'selected_route_ref':'cli:000', 'routes':rows}
    first = _available_routes_page(small, capacity_snapshot=True)
    assert first['has_more']
    large = {**small, 'routes':[{**row, 'context_tokens':131072} for row in rows]}
    cursor = first['next_after_route_ref']
    seen = [row['route_ref'] for row in first['routes']]
    while cursor:
        page = _available_routes_page(large, cursor, capacity_snapshot=True)
        assert len(page['routes']) <= 32
        assert len(json.dumps(page,ensure_ascii=False,separators=(',',':')).encode()) <= 16384
        seen.extend(row['route_ref'] for row in page['routes'])
        cursor = page['next_after_route_ref']
    assert seen == [row['route_ref'] for row in rows]
