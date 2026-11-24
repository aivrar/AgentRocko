"""Limits O7: the pool's in-memory hold after a 429 uses the same wait as the saved cooling mark."""
import time
from types import SimpleNamespace

import pytest

from agent_rocko.endpoint_model_pool import _PoolExecutor, _rate_limit_wait
from agent_rocko.model_provider import ModelProviderError, ModelRoute


def _refused_route(observed):
    def execute(_request, **_options):
        raise ModelProviderError('upstream_status', 'provider returned HTTP 429', status_code=429)
    adapter = SimpleNamespace(route=ModelRoute('fixture.paid', 'http://127.0.0.1:18001/v1', 'paid', 'remote_allowed'),
                              context_tokens=8192, execute=execute, rate_limit_observation=observed)
    route = _PoolExecutor(adapter, 1)
    with pytest.raises(ModelProviderError):
        route.execute(None)
    return route.status('paid')['cooldown_seconds']


def test_a_reset_header_without_retry_after_holds_until_the_reset():
    # Before: 30 s whatever the reset said.
    held = _refused_route({'remaining_tokens': 0, 'reset_tokens': '6m0s'})
    assert 355 < held <= 360


def test_retry_after_still_wins():
    assert 40 < _refused_route({'retry_after_seconds': 41.0, 'reset_tokens': '6m0s', 'remaining_tokens': 0}) <= 41


def test_no_reset_uses_the_first_wait_setting(monkeypatch):
    monkeypatch.setenv('AR_HARNESS_RATE_WAIT_FIRST_SECONDS', '90')
    assert 85 < _refused_route({}) <= 90
    monkeypatch.delenv('AR_HARNESS_RATE_WAIT_FIRST_SECONDS')
    assert 25 < _refused_route({}) <= 30


def test_a_far_reset_is_cut_to_the_reset_cap(monkeypatch):
    monkeypatch.setenv('AR_HARNESS_RESET_CAP_DAYS', '1')
    far = str(int(time.time()) + 10 * 86400)
    assert _rate_limit_wait({'reset_requests': far, 'remaining_requests': 0}) == 86400.0


def test_same_number_as_the_saved_mark_reset():
    from agent_rocko.endpoint_quota import reset_seconds
    observed = {'remaining_requests': 0, 'reset_requests': '2m30s', 'reset_tokens': '10s'}
    assert _rate_limit_wait(observed) == reset_seconds(observed) == 150.0


def test_an_unreadable_observation_falls_back():
    assert _rate_limit_wait(None) == 30.0
