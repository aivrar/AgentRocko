"""Resource refusals expose numeric local facts without arbitrary text."""
import json
from agent_rocko.global_resource_broker import GlobalResourceBroker


def test_local_numeric_shortfall_is_retained_but_identifiers_and_text_are_not():
    value = json.dumps(dict(code='insufficient_resources', shortfalls=[
        'cpu_millicores: requested=1080, available=0',
        "provider['private-profile']: requested=1, available=0",
        'private/path: requested=1, available=0', 'untrusted message']))
    result = GlobalResourceBroker._admission_reason(value)
    assert result == ('insufficient_resources: cpu_millicores requested=1080 available=0; '
                      'provider requested=1 available=0')
    assert 'private' not in result and 'untrusted' not in result


def test_malformed_shortfalls_cannot_break_rejection_or_expand_its_bound():
    assert GlobalResourceBroker._admission_reason(json.dumps(
        dict(code='insufficient_resources', shortfalls=None))) == 'insufficient_resources'
    result = GlobalResourceBroker._admission_reason(json.dumps(dict(
        code='insufficient_resources', shortfalls=[
            'ram_bytes: requested=99999999999999999999, available=0']*100)))
    assert len(result) <= 480
    assert result.endswith('available=0')
