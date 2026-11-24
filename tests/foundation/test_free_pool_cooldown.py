"""Controlled quota responses exercise the real pool and route selector."""
from types import SimpleNamespace

import pytest

from agent_rocko.endpoint_model_pool import _PoolExecutor
from agent_rocko.model_provider import ModelProviderError, ModelRoute
from agent_rocko.model_route_selection import select_model_route


def test_all_free_routes_cool_down_local_standby_and_free_route_reenters(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr('agent_rocko.endpoint_model_pool.time', SimpleNamespace(monotonic=lambda: clock[0]))
    executors, catalog, calls = {}, [], []
    for name, seconds, local, context in [('free-a', 10, False, 131072),
                                          ('free-b', 20, False, 65536),
                                          ('local', 0, True, 16384)]:
        def execute(request, *, name=name, local=local, **_):
            calls.append(name)
            if not local:
                raise ModelProviderError('upstream_status', 'Synthetic quota fixture', status_code=429)
            return 'local result'
        adapter = SimpleNamespace(route=ModelRoute('fixture.' + name,
            'http://127.0.0.1:18001/v1', name, 'local_only' if local else 'remote_allowed'),
            context_tokens=context, execute=execute,
            rate_limit_observation={'retry_after_seconds': seconds, 'limit_tokens': 8000})
        executors[name] = _PoolExecutor(adapter, 2 if local else 1)
        catalog.append({'route_ref': name, 'privacy': adapter.route.privacy,
                        'context_tokens': context, 'supported_roles': ['worker']})
    for name in ('free-a', 'free-b'):
        with pytest.raises(ModelProviderError):
            executors[name].execute(None)
    def choose(names):
        return select_model_route({'candidate_route_refs': names, 'role': 'worker',
            'minimum_context_tokens': 8192, 'privacy': 'remote_allowed'}, routes=catalog,
            statuses=[value.status(key) for key, value in executors.items()])
    unavailable = choose(['free-a', 'free-b'])
    assert unavailable['selected_route_ref'] is None
    assert all(c['reasons'] == ['rate_limited'] for c in unavailable['candidates'])
    selected = choose(['free-a', 'free-b', 'local'])
    assert selected['selected_route_ref'] == 'local'
    assert selected['candidates'][-1]['context_tokens'] == 16384
    assert executors['local'].execute(None) == 'local result'
    assert executors['local'].status('local')['available_capacity'] == 2
    with pytest.raises(ModelProviderError):
        executors['free-a'].execute(None)
    assert calls == ['free-a', 'free-b', 'local']
    clock[0] = 21.0
    recovered = choose(['free-a', 'free-b', 'local'])
    assert recovered['selected_route_ref'] == 'free-a'
    assert recovered['candidates'][0]['context_tokens'] == 131072
    assert recovered['candidates'][1]['reasons'] == ['rate_limited']
    assert calls == ['free-a', 'free-b', 'local']


def test_a_429_keeps_the_limits_the_route_reported():
    def execute(_request, **_options):
        raise ModelProviderError('upstream_status', 'provider returned HTTP 429', status_code=429)
    observed = {'observed_at_unix_ns': 1, 'source': 'response_headers', 'balance': None, 'limit_tokens': 8000,
                'remaining_tokens': 0, 'reset_tokens': '41s', 'retry_after_seconds': 41.0}
    adapter = SimpleNamespace(route=ModelRoute('fixture.free', 'http://127.0.0.1:18001/v1', 'free', 'remote_allowed'),
                              context_tokens=8192, execute=execute, rate_limit_observation=observed)
    with pytest.raises(ModelProviderError) as failed:
        _PoolExecutor(adapter, 1).execute(None)
    text = str(failed.value)
    assert text.startswith('provider returned HTTP 429; route reported ')
    assert 'limit_tokens=8000' in text and 'remaining_tokens=0' in text and 'retry_after_seconds=41.0' in text
    assert 'balance' not in text and 'observed_at' not in text


def test_a_metered_route_that_says_429_cools_too():
    def execute(_request, **_options):
        raise ModelProviderError('upstream_status', 'Synthetic quota fixture', status_code=429)
    adapter = SimpleNamespace(route=ModelRoute('fixture.paid', 'http://127.0.0.1:18001/v1', 'paid', 'remote_allowed'),
                              context_tokens=8192, execute=execute, rate_limit_observation={})
    route = _PoolExecutor(adapter, 1)
    with pytest.raises(ModelProviderError):
        route.execute(None)
    assert 0 < route.status('paid')['cooldown_seconds'] <= 30
