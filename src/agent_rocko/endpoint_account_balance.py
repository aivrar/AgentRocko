"""Optional account observation on a documented, credential-bound origin."""
import http.client
import re
import time

from .bounded_json import loads_bounded_json
from .model_http_control import HTTPExecutionControl, HTTPExecutionStopped

MAX_BALANCE_BYTES = 8192


def observe_account_balance(scope, *, provider_id, endpoint, secret):
    return read_account_balance(scope, provider_id=provider_id, endpoint=endpoint, secret=secret)[0]


def read_account_balance(scope, *, provider_id, endpoint, secret):
    """(reading, None), or (None, why) for a failed read. Source335a X2: why is a kind only (not_asked, stopped,
    timed_out, connect_failed, status_NNN, too_large, unknown_shape), never a value, a header or response text."""
    # Other providers expose dashboards or rate headers, not this API. Never
    # infer money from a model list, or try account paths on arbitrary hosts.
    if (provider_id != 'deepseek' or not secret
            or endpoint not in {'https://api.deepseek.com', 'https://api.deepseek.com/v1'}):
        return None, 'not_asked'
    if scope.is_set() or scope.remaining() < 0.1:
        return None, _stopped(scope)
    try:
        with HTTPExecutionControl(min(3.0, scope.remaining()), scope) as control:
            connection = control.connection('api.deepseek.com', None, secure=True)
            response = None
            try:
                connection.request('GET', '/user/balance', headers={
                    'Accept': 'application/json', 'Authorization': 'Bearer ' + secret,
                })
                response = connection.getresponse()
                # No redirects, response text or header values enter history.
                if response.status != 200:
                    return None, 'status_%d' % response.status
                body = response.read(MAX_BALANCE_BYTES + 1)
                control.check()
                if len(body) > MAX_BALANCE_BYTES:
                    return None, 'too_large'
                value = loads_bounded_json(body, max_bytes=MAX_BALANCE_BYTES)
            finally:
                if response is not None:
                    response.close()
                connection.close()
        if not isinstance(value, dict) or type(value.get('is_available')) is not bool:
            return None, 'unknown_shape'
        rows = value.get('balance_infos')
        if not isinstance(rows, list) or not 1 <= len(rows) <= 4:
            return None, 'unknown_shape'
        clean = []
        for row in rows:
            if not isinstance(row, dict) or not re.fullmatch('[A-Z]{3}', str(row.get('currency', ''))):
                return None, 'unknown_shape'
            numbers = {key: row.get(key) for key in (
                'total_balance', 'granted_balance', 'topped_up_balance')}
            if any(not isinstance(number, str) or not re.fullmatch(r'-?\d{1,12}(?:\.\d{1,12})?', number)
                   for number in numbers.values()):
                return None, 'unknown_shape'
            clean.append({'currency': row['currency'], **numbers})
        return {'source': 'provider_api', 'observed_at_ns': time.time_ns(),
                'is_available': value['is_available'], 'balance_infos': clean,
                'note': 'Point-in-time credit; not a price quote or spending reservation.'}, None
    except HTTPExecutionStopped as stopped:
        return None, 'timed_out' if stopped.reason == 'timeout' else _stopped(scope)
    except TimeoutError:
        return None, 'timed_out'
    except (OSError, http.client.HTTPException):
        return None, 'connect_failed'
    except (ValueError, UnicodeError, RecursionError):
        return None, 'unknown_shape'


def _stopped(scope):
    """A scope is also set when its time runs out (the balance check's own 3 s): no time left is a time-out."""
    return 'timed_out' if scope.remaining() < 0.1 else 'stopped'
