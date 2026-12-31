"""A login that reports a rate limit leaves the list until the wait ends."""
import time
from types import SimpleNamespace

import pytest

from agent_rocko import model_route_cooling as cooling
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
from agent_rocko.inference_fleet_status import InferenceFleetStatusError, _model_route_statuses
from agent_rocko.model_route_selection import select_model_route

ROUTES = [dict(route_ref=ref, provider_id=provider, model='m', privacy='remote_allowed', supported_roles=['worker'],
               context_tokens=65536)
          for ref, provider in (('model-route:worker', 'anthropic.claude-sdk'), ('model-route:cli/claude', 'anthropic.claude-sdk'),
                                ('endpoint:free', 'hosted'))]


def statuses():
    return [dict(route_ref=row['route_ref'], published=True, available_capacity=1, active_health=None,
                 capacity_state='available', request_context_tokens=16384) for row in ROUTES]


def status_row(**changes):
    return {'route_ref': 'endpoint:free', 'status_kind': 'endpoint_pool', 'state': 'ready', 'published': True, 'capacity': 8,
            'active_invocation_count': 0, 'available_capacity': 8, 'queued_invocation_count': 0, 'queueing_enabled': True,
            'capacity_state': 'available', **changes}


COOLING = dict(available_capacity=0, capacity_state='saturated', cooldown_seconds=30.0)


def test_fleet_status_takes_a_cooling_route():
    assert _model_route_statuses([status_row(**COOLING)])['endpoint:free']['available_capacity'] == 0


def test_a_cooling_route_with_calls_still_running_is_fine():
    assert _model_route_statuses([status_row(active_invocation_count=2, **COOLING)])


def test_missing_slots_with_no_cooldown_are_still_refused():
    with pytest.raises(InferenceFleetStatusError, match='every capacity slot'):
        _model_route_statuses([status_row(available_capacity=3)])


def test_a_saturated_route_with_no_cooldown_is_still_refused():
    with pytest.raises(InferenceFleetStatusError):
        _model_route_statuses([status_row(available_capacity=0, capacity_state='saturated')])


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(cooling, '_rows', {})


def test_a_cooling_login_covers_all_its_routes_and_no_other():
    cooling.cool('anthropic.claude-sdk')
    rows = cooling.overlay(statuses(), lambda: ROUTES)
    assert [row['available_capacity'] for row in rows] == [0, 0, 1]
    assert rows[0]['capacity_state'] == 'saturated' and rows[0]['cooldown_seconds'] > 0
    assert 'cooldown_seconds' not in rows[2]


def test_selection_passes_over_a_cooling_login():
    cooling.cool('anthropic.claude-sdk')
    result = select_model_route({'candidate_route_refs': ['model-route:worker', 'endpoint:free'], 'role': 'worker',
                                 'minimum_context_tokens': 16384, 'privacy': 'remote_allowed'},
                                routes=ROUTES, statuses=cooling.overlay(statuses(), lambda: ROUTES))
    assert result['selected_route_ref'] == 'endpoint:free'
    assert result['candidates'][0]['reasons'] == ['rate_limited']


def test_the_resolver_shows_cooling():
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.cli_routes = SimpleNamespace(route_statuses=lambda: statuses()[1:2], configured_model_routes=lambda: ROUTES[1:2])
    cooling.cool('anthropic.claude-sdk')
    assert resolver.route_statuses()[0]['cooldown_seconds'] > 0


def test_the_wait_ends():
    cooling.cool('anthropic.claude-sdk', seconds=0.01)
    time.sleep(0.02)
    assert cooling.left('anthropic.claude-sdk') == 0.0
    assert cooling.overlay(statuses(), lambda: ROUTES)[0]['available_capacity'] == 1


def test_nothing_cooling_leaves_the_rows_alone():
    rows = statuses()
    assert cooling.overlay(rows, lambda: pytest.fail('no need to read routes')) is rows


def test_overlay_preserves_exact_cooling_reason_state_and_deadline(monkeypatch):
    monkeypatch.setattr(time, 'time', lambda: 1000)
    cooling._rows['hosted'] = dict(until=1300.125, state='cooling', reason='repeated_failures')
    row = cooling.overlay([status_row()], lambda: ROUTES)[0]
    assert row['available_capacity'] == 0 and row['capacity_state'] == 'saturated'
    assert row['cooldown_until'] == 1300.125 and row['cooldown_seconds'] == 300.125
    assert row['cooldown_state'] == 'cooling' and row['cooldown_reason'] == 'repeated_failures'
    assert row['cooldown_scope'] == 'this_login' and row['held_note'] == cooling.held_note('hosted')
    assert row['cooldown_note'] == cooling._NOTES['repeated_failures']


def test_overlay_uses_longest_matching_mark_and_its_own_reason(monkeypatch):
    monkeypatch.setattr(time, 'time', lambda: 1000)
    cooling._rows['hosted'] = dict(until=1030, state='cooling', reason='rate_limited')
    cooling._rows[cooling._model_key('hosted', None, 'wire')] = dict(until=1090, state='out', reason='limit')
    row = cooling.overlay([status_row(wire_model='wire', resolved_model='other')], lambda: ROUTES)[0]
    assert row['cooldown_scope'] == 'this_model' and row['cooldown_reason'] == 'limit'
    assert row['cooldown_state'] == 'out' and row['cooldown_until'] == 1090 and row['cooldown_seconds'] == 90


def test_expired_mark_with_strikes_has_no_cooling_telemetry():
    cooling._rows['hosted'] = dict(until=1, state='cooling', reason='rate_limited', strikes=2)
    assert cooling.overlay([status_row()], lambda: ROUTES) == [status_row()]
    assert cooling._rows['hosted']['strikes'] == 2


def test_submillisecond_live_hold_remains_valid_for_fleet(monkeypatch):
    monkeypatch.setattr(time, 'time', lambda: 1000)
    cooling._rows['hosted'] = dict(until=1000.0002, state='cooling', reason='rate_limited')
    rows = cooling.overlay([status_row()], lambda: ROUTES)
    assert rows[0]['cooldown_seconds'] == 0.001
    assert _model_route_statuses(rows)['endpoint:free']['available_capacity'] == 0
