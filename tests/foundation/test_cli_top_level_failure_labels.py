import hashlib
import json
from agent_rocko.native_cli_diagnostics import exit_diagnostics


def test_top_level_public_code_and_status_are_retained_without_error_text():
    raw=json.dumps({'type':'error','error':'private-canary','code':'rate_limit_exceeded','status':429}).encode()
    result=exit_diagnostics(raw,b'',1)
    assert result['summaries']==[{'stream':'stdout','code':'rate_limit_exceeded','http_status':429}]
    assert 'private-canary' not in json.dumps(result) and result['provider_reported_only'] is True


def test_unknown_message_gets_only_a_fingerprint_and_never_becomes_a_retry_label():
    message='private-canary transport detail'
    result=exit_diagnostics(json.dumps({'type':'error','message':message}).encode(),b'',1)
    shape=result['summaries'][0]['unclassified_error_shape']
    assert shape['message_sha256']==hashlib.sha256(message.encode()).hexdigest()
    assert message not in json.dumps(result)
    assert len(json.dumps(result,separators=(',',':')).encode())<=4096
