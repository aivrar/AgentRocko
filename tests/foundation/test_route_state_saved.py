"""A login that ran out stays marked out across a restart, and two failures in a row cool it."""
import json
import time
from types import SimpleNamespace

import pytest

from agent_rocko import model_route_cooling as state
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError

LOGIN = 'xai.grok-cli'
ROUTES = [dict(route_ref='model-route:cli/grok', provider_id=LOGIN), dict(route_ref='endpoint:free', provider_id='hosted')]


def statuses():
    return [dict(route_ref=row['route_ref'], published=True, available_capacity=1, capacity_state='available') for row in ROUTES]


def failed(code, status=None):
    return ModelProviderError(code, 'x', status_code=status)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(state, '_rows', {})
    monkeypatch.setattr(state, '_last_failure', {})
    monkeypatch.setattr(state, '_path', None)


def test_a_cooling_login_is_still_cooling_after_a_restart(tmp_path):
    path = tmp_path / 'harness' / 'route-state.json'
    state.use_path(path)
    state.cool(LOGIN)
    state._rows.clear()
    state.use_path(path)
    assert 0 < state.left(LOGIN) <= state.DEFAULT_SECONDS
    assert state.overlay(statuses(), lambda: ROUTES)[0]['available_capacity'] == 0


def test_an_out_login_is_still_out_after_a_restart(tmp_path):
    path = tmp_path / 'route-state.json'
    state.use_path(path)
    state.note_call(LOGIN, failed('provider_account_unavailable'))
    state.use_path(path)
    row = state._rows[LOGIN]
    assert row['state'] == 'out' and row['reason'] == 'account'
    assert state.DEFAULT_SECONDS < state.left(LOGIN) <= state.OUT_SECONDS
    assert 'run out' in state.overlay(statuses(), lambda: ROUTES)[0]['cooldown_note']


def test_a_wait_that_ended_while_the_app_was_off_is_dropped(tmp_path):
    path = tmp_path / 'route-state.json'
    path.write_text(json.dumps({LOGIN: dict(state='out', reason='account', until=time.time() - 1, seen_at=1.0)}), encoding='utf-8')
    state.use_path(path)
    assert not state._rows


@pytest.mark.parametrize('body', ['not json', '[]', json.dumps({LOGIN: {'state': 'odd'}}), json.dumps({LOGIN: 5})])
def test_a_bad_file_means_nothing_is_held(tmp_path, body):
    path = tmp_path / 'route-state.json'
    path.write_text(body, encoding='utf-8')
    state.use_path(path)
    assert state.left(LOGIN) == 0.0


def test_a_save_that_fails_doesnt_fail_the_call(tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('x', encoding='utf-8')
    state.use_path(blocker / 'route-state.json')
    state.cool(LOGIN)
    assert state.left(LOGIN) > 0


def test_nothing_is_written_with_no_file_given():
    state.cool(LOGIN)
    assert state.left(LOGIN) > 0 and state._path is None


@pytest.mark.parametrize('error', [failed('provider_account_unavailable'), failed('upstream_status', 401),
                                   failed('upstream_status', 402), failed('upstream_status', 403)])
def test_what_marks_a_login_out(error):
    state.note_call(LOGIN, error)
    assert state._rows[LOGIN]['state'] == 'out'


def test_a_login_comes_back_alone_when_the_wait_ends():
    state.mark_out(LOGIN, seconds=0.01)
    time.sleep(0.02)
    assert state.left(LOGIN) == 0.0
    assert state.overlay(statuses(), lambda: ROUTES)[0]['available_capacity'] == 1


def test_a_rate_limit_doesnt_shorten_an_out_mark():
    state.mark_out(LOGIN)
    state.cool(LOGIN)
    assert state._rows[LOGIN]['state'] == 'out' and state.left(LOGIN) > state.DEFAULT_SECONDS


def test_a_shorter_wait_doesnt_shorten_a_longer_one():
    state.cool(LOGIN, seconds=600)
    state.cool(LOGIN, seconds=1)
    assert state.left(LOGIN) > 500


def test_two_failures_in_a_row_cool_the_login():
    state.note_call(LOGIN, failed('provider_failed'))
    assert state.left(LOGIN) == 0.0
    state.note_call(LOGIN, failed('timeout'))
    row = state._rows[LOGIN]
    assert row['state'] == 'cooling' and row['reason'] == 'repeated_failures'
    assert 0 < state.left(LOGIN) <= state.DEFAULT_SECONDS
    assert 'failed twice' in state.overlay(statuses(), lambda: ROUTES)[0]['cooldown_note']
    assert LOGIN not in state._last_failure


def test_a_success_between_them_clears_the_run():
    state.note_call(LOGIN, failed('provider_failed'))
    state.note_call(LOGIN, None)
    state.note_call(LOGIN, failed('provider_failed'))
    assert state.left(LOGIN) == 0.0


def test_failures_far_apart_arent_a_run(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(state.time, 'time', lambda: now[0])
    state.note_call(LOGIN, failed('provider_failed'))
    now[0] += state.REPEAT_WINDOW_SECONDS + 1
    state.note_call(LOGIN, failed('provider_failed'))
    assert not state._rows
    now[0] += 1
    state.note_call(LOGIN, failed('provider_failed'))
    assert state._rows[LOGIN]['reason'] == 'repeated_failures'


def test_each_login_keeps_its_own_run():
    state.note_call(LOGIN, failed('provider_failed'))
    state.note_call('hosted', failed('provider_failed'))
    assert not state._rows


@pytest.mark.parametrize('error', [ModelExecutionCancelled(), failed('capacity_exhausted'), failed('cli_start_busy'), failed('model_unloaded'),
                                   failed('model_configuration_changed'), failed('request_too_large'), failed('context_budget_exhausted'),
                                   failed('output_budget_exhausted'), failed('provider_rate_limited'),
                                   failed('task_timeout'), failed('privacy_violation'), failed('workflow_timeout'), failed('stale_resource_lease'),
                                   ValueError('not a provider failure')])
def test_what_says_nothing_about_the_login(error):
    state.note_call(LOGIN, error)
    state.note_call(LOGIN, error)
    assert not state._rows and not state._last_failure


def test_a_429_cools_the_login_in_the_saved_record():
    # Source332a (item 3): a 429 is the provider's own rate limit, so it now cools the login here (it said nothing).
    state.note_call(LOGIN, failed('upstream_status', 429))
    assert state._rows[LOGIN]['reason'] == 'rate_limited' and 0 < state.left(LOGIN) <= state.DEFAULT_SECONDS


def test_a_report_can_never_fail_a_call(monkeypatch):
    monkeypatch.setattr(state, 'mark_out', lambda *a: 1 / 0)
    state.note_call(LOGIN, failed('provider_account_unavailable'))


def test_a_mark_reaches_the_log():
    from agent_rocko import model_call_watch as watch
    rows = []
    original = watch._log
    watch.use_log(SimpleNamespace(emit=lambda **row: rows.append(row)))
    try:
        state.mark_out(LOGIN)
    finally:
        watch.use_log(original)
    assert rows[0]['event_type'] == 'model_route.marked' and rows[0]['outcome'] == 'out'
    assert rows[0]['correlation'] == {'provider_id': LOGIN} and rows[0]['durable'] is True  # Source332a review F10


def test_two_failed_cli_calls_cool_the_login(tmp_path, monkeypatch):
    from .test_model_call_watch import WatchLimits, _cli_request, grok
    value = grok(tmp_path, monkeypatch, "time.sleep(30)\n", limits=WatchLimits(0.3, 100, 200))
    for _ in range(2):
        with pytest.raises(ModelProviderError):
            value.execute(_cli_request(stream=False))
    assert state._rows[value.route.provider_id]['reason'] == 'repeated_failures'


def test_two_failed_hosted_calls_cool_the_login(monkeypatch):
    from agent_rocko.model_provider import OpenAICompatibleModelAdapter
    from .test_model_call_watch import DONE, WORD, RunningServer, WatchLimits, _hosted, _request, _route
    monkeypatch.setattr('agent_rocko.model_call_watch.LOCAL_LIMITS', WatchLimits(0.05, 0.05, 0.05))
    with RunningServer(_hosted((WORD, DONE), delay=1.0)) as server:
        route = _route(server)
        adapter = OpenAICompatibleModelAdapter(route, api_key='k')
        for _ in range(2):
            with pytest.raises(ModelProviderError):
                adapter.execute(_request())
    assert state._rows[route.provider_id]['reason'] == 'repeated_failures'


def test_the_app_hands_over_the_file_at_start():
    from pathlib import Path
    from agent_rocko import harness_bootstrap
    assert 'use_path(state_root / "harness" / "route-state.json")' in Path(harness_bootstrap.__file__).read_text(encoding='utf-8')


QUOTA = "print(json.dumps({'type':'error','message':'Insufficient quota'}),flush=True)\nraise SystemExit(1)\n"
PLAIN_EXIT = "raise SystemExit(1)\n"


def real_call(tmp_path, monkeypatch, program):
    """A real child process through `_execute_pinned`: the same path a Grok call takes."""
    from .test_model_call_watch import WatchLimits, _cli_request, grok
    value = grok(tmp_path, monkeypatch, program, limits=WatchLimits(30, 30, 200))
    return value, lambda: value.execute(_cli_request(stream=False))


def test_a_real_quota_exit_marks_the_login_out(tmp_path, monkeypatch):
    value, call = real_call(tmp_path, monkeypatch, QUOTA)
    with pytest.raises(ModelProviderError) as stopped:
        call()
    assert stopped.value.code == 'provider_account_unavailable'
    assert state._rows[value.route.provider_id]['state'] == 'out'


def test_two_real_plain_exits_cool_the_login(tmp_path, monkeypatch):
    value, call = real_call(tmp_path, monkeypatch, PLAIN_EXIT)
    with pytest.raises(ModelProviderError):
        call()
    assert value.route.provider_id in state._last_failure and not state._rows
    with pytest.raises(ModelProviderError):
        call()
    assert state._rows[value.route.provider_id]['reason'] == 'repeated_failures'


def test_a_real_exit_with_no_end_line_counts_as_a_failure(tmp_path, monkeypatch):
    from .test_model_call_watch import say
    value, call = real_call(tmp_path, monkeypatch, say('text', 'x'))
    with pytest.raises(ModelProviderError):
        call()
    assert value.route.provider_id in state._last_failure


def test_a_real_success_clears_the_run(tmp_path, monkeypatch):
    from .test_model_call_watch import FINISH, say
    value, call = real_call(tmp_path, monkeypatch, say('text', 'x') + FINISH)
    state.note_call(value.route.provider_id, failed('provider_failed'))
    assert call().content == 'x'
    assert value.route.provider_id not in state._last_failure


def test_a_real_failed_exit_shows_in_its_call_row(tmp_path, monkeypatch):
    from .test_model_call_watch import Log
    log = Log()
    monkeypatch.setattr('agent_rocko.model_call_watch._log', log)
    _, call = real_call(tmp_path, monkeypatch, PLAIN_EXIT)
    with pytest.raises(ModelProviderError):
        call()
    rows = [row for row in log.rows if row['event_type'] == 'model_call.watched']
    assert [row['details']['error_code'] for row in rows] == ['cli_exit_error']


def test_a_call_started_after_the_mark_clears_it():
    state.mark_out(LOGIN)
    state.note_call(LOGIN, None, started_at=time.time() + 1)
    assert not state._rows


def test_a_call_started_before_the_mark_leaves_it():
    started = time.time() - 1
    state.mark_out(LOGIN)
    state.note_call(LOGIN, None, started_at=started)
    state.note_call(LOGIN, None)
    assert state._rows[LOGIN]['state'] == 'out'


def test_a_second_process_cannot_erase_a_mark(tmp_path):
    path = tmp_path / 'route-state.json'
    state.use_path(path)
    other = dict(state='out', reason='account', until=time.time() + 900, seen_at=time.time())
    path.write_text(json.dumps({LOGIN: other}), encoding='utf-8')
    state.cool('hosted')
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved[LOGIN] == other and 'hosted' in saved


def test_the_later_wait_wins_in_the_file(tmp_path):
    path = tmp_path / 'route-state.json'
    state.use_path(path)
    other = dict(state='out', reason='account', until=time.time() + 9000, seen_at=time.time())
    path.write_text(json.dumps({LOGIN: other}), encoding='utf-8')
    state.cool(LOGIN)
    assert json.loads(path.read_text(encoding='utf-8'))[LOGIN] == other


def test_a_clear_reaches_memory_and_file(tmp_path):
    path = tmp_path / 'route-state.json'
    state.use_path(path)
    state.mark_out(LOGIN)
    state.clear(LOGIN)
    assert not state._rows and LOGIN not in json.loads(path.read_text(encoding='utf-8'))
    state.use_path(path)
    assert state.left(LOGIN) == 0.0


def routes_owner(tmp_path):
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes

    class Adapter:
        route = object()
        context_tokens = 32768
        process_group_recovery_supported = True

    return GatewayCliRoutes(tmp_path, installed=lambda transport: True, adapter_factory=lambda *args: Adapter())


def test_saving_a_changed_cli_route_clears_only_its_login(tmp_path):
    from agent_rocko.gateway_cli_routes import PROVIDERS, default_routes
    owner, rows = routes_owner(tmp_path), default_routes()
    changed, other = PROVIDERS[rows[0]['transport']], PROVIDERS[rows[1]['transport']]
    assert changed != other
    state.mark_out(changed)
    state.mark_out(other)
    owner.configure([dict(rows[0], model='replacement'), *rows[1:]])
    assert changed not in state._rows and other in state._rows


def test_a_capacity_change_alone_clears_nothing(tmp_path):
    from agent_rocko.gateway_cli_routes import PROVIDERS, default_routes
    owner, rows = routes_owner(tmp_path), default_routes()
    provider = PROVIDERS[rows[0]['transport']]
    state.mark_out(provider)
    owner.configure([dict(rows[0], capacity=2), *rows[1:]])  # Source276: the default capacity is automatic (null)
    assert provider in state._rows


def test_saving_a_changed_endpoint_clears_only_its_login(tmp_path):
    from agent_rocko.endpoint_configuration import EndpointConfigurationStore
    from .test_endpoint_configuration import route as saved_row
    store = EndpointConfigurationStore(tmp_path / 'endpoints.sqlite3')
    first = store.update(saved_row(), expected_revision=0, command_id='first', actor_id='user')
    state.mark_out('openrouter')
    state.mark_out('other')
    store.update(saved_row(model='test/other'), expected_revision=first['revision'], command_id='second', actor_id='user')
    assert 'openrouter' not in state._rows and 'other' in state._rows


def test_saving_one_endpoint_leaves_the_other_logins_mark(tmp_path):
    from agent_rocko.endpoint_configuration import EndpointConfigurationStore
    from .test_endpoint_configuration import route as saved_row
    store = EndpointConfigurationStore(tmp_path / 'endpoints.sqlite3')
    other = saved_row(route_ref='endpoint:other', provider_id='example', endpoint='https://example.test/v1', credential_ref='example:test')
    first = store.update(saved_row(), expected_revision=0, command_id='first', actor_id='user')
    second = store.update(other, expected_revision=first['revision'], command_id='second', actor_id='user')
    state.mark_out('openrouter')
    store.update(dict(other, model='test/other'), expected_revision=second['revision'], command_id='third', actor_id='user')
    assert 'openrouter' in state._rows


def test_a_passed_connection_check_clears_the_login(tmp_path, monkeypatch):
    from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
    from .test_endpoint_connection_check import context, payload, setup
    m, _ = setup(tmp_path, monkeypatch, inventory=[{'id': 'current', 'context_tokens': 8192}])
    state.mark_out('example')
    assert handle_endpoint_configuration(m, context(), payload())['verified']
    assert 'example' not in state._rows


def test_a_failed_connection_check_clears_nothing(tmp_path, monkeypatch):
    from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
    from .test_endpoint_connection_check import context, payload, setup
    m, _ = setup(tmp_path, monkeypatch, outputs=[failed('upstream_status', 401)], inventory=[{'id': 'current', 'context_tokens': 8192}])
    state.mark_out('example')
    assert not handle_endpoint_configuration(m, context(), payload())['verified']
    assert 'example' in state._rows
