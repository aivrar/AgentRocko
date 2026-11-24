import json
from types import SimpleNamespace

import pytest

from agent_rocko.endpoint_account_balance import observe_account_balance


def test_balance_is_bounded_same_origin_and_filters_untrusted_fields(monkeypatch):
    seen = []
    value = {'is_available': True, 'balance_infos': [{'currency': 'USD',
             'total_balance': '2.29', 'granted_balance': '0', 'topped_up_balance': '2.29',
             'untrusted': 'do not include'}], 'secret': 'synthetic-key'}
    _transport(monkeypatch, seen, value)
    result = observe_account_balance(_scope(), provider_id='deepseek',
                                    endpoint='https://api.deepseek.com/v1', secret='synthetic-key')
    assert result['balance_infos'][0]['total_balance'] == '2.29'
    assert result['is_available'] is True and result['observed_at_ns'] > 0
    assert 'synthetic-key' not in json.dumps(result) and 'untrusted' not in json.dumps(result)
    assert seen == [('api.deepseek.com', None, True), ('GET', '/user/balance'), 8193]


@pytest.mark.parametrize('provider,endpoint', [
    ('other', 'https://api.deepseek.com/v1'),
    ('deepseek', 'https://example.test/v1'),
    ('deepseek', 'https://api.deepseek.com/v1/other'),
])
def test_balance_never_probes_other_origins_or_undocumented_paths(monkeypatch, provider, endpoint):
    monkeypatch.setattr('agent_rocko.endpoint_account_balance.HTTPExecutionControl',
                        lambda *args: pytest.fail('Unexpected credential dispatch'))
    assert observe_account_balance(_scope(), provider_id=provider, endpoint=endpoint, secret='key') is None


@pytest.mark.parametrize('value,status', [
    ({}, 302), ({'is_available': 'yes', 'balance_infos': []}, 200),
    ({'is_available': True, 'balance_infos': [{'currency': 'USD', 'total_balance': 'NaN'}]}, 200),
    ({'padding': 'x' * 8192}, 200),
])
def test_failed_or_malformed_balance_stays_unknown(monkeypatch, value, status):
    _transport(monkeypatch, [], value, status=status)
    assert observe_account_balance(_scope(), provider_id='deepseek',
                                   endpoint='https://api.deepseek.com/v1', secret='key') is None


def _scope():
    return SimpleNamespace(is_set=lambda: False, remaining=lambda: 4)


def _transport(monkeypatch, seen, value, status=200):
    class Response:
        def read(self, size):
            seen.append(size)
            return json.dumps(value).encode()[:size]

        def close(self):
            pass

    Response.status = status

    class Connection:
        def request(self, method, path, *, headers):
            assert headers['Authorization'].startswith('Bearer ')
            seen.append((method, path))

        def getresponse(self):
            return Response()

        def close(self):
            pass

    class Control:
        def __init__(self, timeout, scope):
            assert 0 < timeout <= 3

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def connection(self, host, port, *, secure):
            seen.append((host, port, secure))
            return Connection()

        def check(self):
            pass

    monkeypatch.setattr('agent_rocko.endpoint_account_balance.HTTPExecutionControl', Control)
