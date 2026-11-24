"""Observed request/token limits, never an inferred monetary balance."""
import re
import time

def response_limits(response):
    result = {'observed_at_unix_ns': time.time_ns(), 'source':'response_headers', 'balance':None}
    for name in ('requests', 'tokens'):
        for kind in ('limit', 'remaining'):
            value = response.getheader(f'x-ratelimit-{kind}-{name}')
            if isinstance(value,str) and re.fullmatch(r'[0-9]{1,15}',value):
                result[f'{kind}_{name}']=int(value)
        value = response.getheader(f'x-ratelimit-reset-{name}')
        if isinstance(value,str) and re.fullmatch(r'[0-9.msdh]{1,48}',value):
            result[f'reset_{name}']=value
    value = response.getheader('x-ratelimit-reset')  # Source332a: the plain form some providers send.
    if isinstance(value,str) and re.fullmatch(r'[0-9.msdh]{1,48}',value):
        result['reset']=value
    value=response.getheader('Retry-After')
    if isinstance(value,str) and re.fullmatch(r'[0-9]{1,5}(?:\.[0-9]{1,3})?',value):
        result['retry_after_seconds']=min(86400,float(value))
    elif isinstance(value,str) and len(value)<=128:
        from email.utils import parsedate_to_datetime
        try:
            result['retry_after_seconds']=min(86400,max(0,parsedate_to_datetime(value).timestamp()-time.time()))
        except (TypeError,ValueError,OverflowError):
            pass
    return result


_UNITS = {'ms': 0.001, 's': 1.0, 'm': 60.0, 'h': 3600.0, 'd': 86400.0}


def _seconds(text, now):
    """Source332a: a reset header as seconds from now: a duration ('6m0s', '1.5s', '17ms', '30'), or a Unix time
    (a plain number above 1e9; review F6: above 1e12, in milliseconds). None when it can't be read, and (F6) for a
    time already past: that is no reset known, not a reset now."""
    if re.fullmatch(r'[0-9]{1,15}(?:\.[0-9]{1,6})?', text):
        value = float(text)
        if value > 1e12:
            value = value / 1000.0
        if value > 1e9:
            return value - now if value > now else None
        return value if value > 0 else None
    parts = re.findall(r'([0-9]{1,9}(?:\.[0-9]{1,6})?)(ms|s|m|h|d)', text)
    if not parts or ''.join(number + unit for number, unit in parts) != text:
        return None
    total = sum(float(number) * _UNITS[unit] for number, unit in parts)
    return total if total > 0 else None


def reset_seconds(observation, now=None):
    """Source332a (item 3): how long until a refused call can pass, from one reply's headers (response_limits):
    Retry-After when given; else the reset of the kind that ran out (remaining 0), else the latest reset named.
    None when the reply named none."""
    if not isinstance(observation, dict):
        return None
    if type(observation.get('retry_after_seconds')) in (int, float) and observation['retry_after_seconds'] > 0:
        return float(observation['retry_after_seconds'])  # Review F6: a Retry-After of 0 or past is none known.
    now = time.time() if now is None else now
    found = {}
    for name in ('requests', 'tokens', None):
        value = observation.get('reset' if name is None else f'reset_{name}')
        seconds = _seconds(value, now) if isinstance(value, str) else None
        if seconds is not None:
            found[name] = seconds
    if not found:
        return None
    ran_out = [seconds for name, seconds in found.items() if name and observation.get(f'remaining_{name}') == 0]
    return max(ran_out or found.values())
