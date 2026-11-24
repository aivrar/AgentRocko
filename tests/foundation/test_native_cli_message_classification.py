"""Recognize fixed provider error phrases without retaining arbitrary text."""
import json
import pytest
from agent_rocko.native_cli_diagnostics import exit_diagnostics


@pytest.mark.parametrize('message,expected', [
    ('Maximum context length exceeded for private-prompt-canary','context_length_exceeded'),
    ('Rate limit exceeded: private-prompt-canary','rate_limit_exceeded'),
    ('Invalid API key private-prompt-canary','invalid_api_key'),
    ('Insufficient quota private-prompt-canary','insufficient_quota'),
    ('Internal error: {"message": "API error (status 402 Payment Required): Grok Build usage balance exhausted '
     'private-prompt-canary", "http_status": 402}','insufficient_quota'),
    ('Internal server error private-prompt-canary','internal_server_error'),
    ('request failed ECONNRESET private-prompt-canary','transport_error')])
def test_message_classification_is_fixed_and_content_free(message,expected):
    details=exit_diagnostics(json.dumps({'type':'error','message':message}).encode(),b'',1)
    assert details['summaries'][0]['message_code'] == expected
    assert 'private-prompt-canary' not in json.dumps(details)


def test_ordinary_content_cannot_supply_a_provider_failure():
    details=exit_diagnostics(b'{"type":"message","message":"Rate limit exceeded"}',b'',1)
    assert details['summaries'] == []


def test_a_grok_rate_limit_cools_the_login(monkeypatch):
    from types import SimpleNamespace
    from agent_rocko import model_route_cooling as cooling
    from agent_rocko.native_cli_provider import NativeCliModelAdapter
    from agent_rocko.model_provider import ModelProviderError,ModelRequest,ModelMessage
    monkeypatch.setattr(cooling, '_rows', {})
    process=SimpleNamespace(stdout=json.dumps({'type':'error','message':'Rate limit exceeded: private-canary'}).encode(),
        stderr=b'',returncode=1,stdout_lines=(),started_monotonic_ns=1,completed_monotonic_ns=2)
    adapter=SimpleNamespace(provider_name='grok',operation_log=None)
    error=ModelProviderError('cli_exit_error','native CLI failed')
    NativeCliModelAdapter._record_response_failure(adapter,error,process,
        ModelRequest('request',(ModelMessage('user','Synthetic task'),)),event_type='native_cli.exit_error',message='Failed')
    assert error.code=='provider_rate_limited'
    assert cooling.left('xai.grok-cli') > 0


def _exit(provider, document):
    from types import SimpleNamespace
    from agent_rocko.native_cli_provider import NativeCliModelAdapter
    from agent_rocko.model_provider import ModelProviderError,ModelRequest,ModelMessage
    process=SimpleNamespace(stdout=json.dumps(document).encode(),
        stderr=b'',returncode=1,stdout_lines=(),started_monotonic_ns=1,completed_monotonic_ns=2)
    error=ModelProviderError('cli_exit_error','native CLI failed')
    NativeCliModelAdapter._record_response_failure(SimpleNamespace(provider_name=provider,operation_log=None),error,process,
        ModelRequest('request',(ModelMessage('user','Synthetic task'),)),event_type='native_cli.exit_error',message='Failed')
    return error


def test_grok_out_of_its_weekly_balance_marks_the_login_out(monkeypatch):
    from agent_rocko import model_route_cooling as cooling
    monkeypatch.setattr(cooling, '_rows', {})
    monkeypatch.setattr(cooling, '_save', lambda cleared=None: None)
    message=('Internal error: {\n  "message": "API error (status 402 Payment Required): Grok Build usage balance '
             'exhausted",\n  "http_status": 402\n}')
    error=_exit('grok', {'type':'error','message':message})
    assert error.code=='provider_account_unavailable'
    cooling.note_call('xai.grok-cli', error)
    assert cooling._rows['xai.grok-cli']['state']=='out'


@pytest.mark.parametrize('document,code', [
    ({'type':'error','message':'Rate limit exceeded: private-canary'},'provider_rate_limited'),
    ({'type':'turn.failed','error':{'code':'insufficient_quota','message':'private-canary'}},'provider_account_unavailable'),
    ({'type':'error','message':'Maximum context length exceeded private-canary'},'context_budget_exhausted')])
def test_codex_exits_get_the_same_typed_codes_and_its_own_cooling(monkeypatch,document,code):
    from agent_rocko import model_route_cooling as cooling
    monkeypatch.setattr(cooling, '_rows', {})
    monkeypatch.setattr(cooling, '_save', lambda cleared=None: None)
    error=_exit('codex', document)
    assert error.code==code and 'private-canary' not in str(error)
    assert (cooling.left('openai.codex-cli') > 0) == (code=='provider_rate_limited')
    assert cooling.left('xai.grok-cli') == 0


@pytest.mark.parametrize('message,code', [
    ('Maximum context length exceeded private-canary','context_budget_exhausted'),
    ('Internal server error private-canary','provider_unavailable'),
    ('request failed ECONNRESET private-canary','provider_unavailable')])
def test_grok_fixed_message_code_reaches_the_persistable_fallback_type(message,code):
    from types import SimpleNamespace
    from agent_rocko.native_cli_provider import NativeCliModelAdapter
    from agent_rocko.model_provider import ModelProviderError,ModelRequest,ModelMessage
    from agent_rocko.provider_failure_receipts import capture_provider_failure
    process=SimpleNamespace(stdout=json.dumps({'type':'error','message':message}).encode(),
        stderr=b'',returncode=1,stdout_lines=(),started_monotonic_ns=1,completed_monotonic_ns=2)
    adapter=SimpleNamespace(provider_name='grok',operation_log=None)
    error=ModelProviderError('cli_exit_error','native CLI failed')
    NativeCliModelAdapter._record_response_failure(adapter,error,process,
        ModelRequest('request',(ModelMessage('user','Synthetic task'),)),event_type='native_cli.exit_error',message='Failed')
    assert error.code==code
    facts=capture_provider_failure(error)
    assert facts['code']==code
    from agent_rocko.workflow_failure_recovery import failure_action
    assert failure_action(facts)=='fallback'
    assert 'private-canary' not in str(error)
