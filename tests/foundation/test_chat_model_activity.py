from types import SimpleNamespace

import pytest

from agent_rocko.chat_activity import model_activity_identity, reply_reasoning


def test_reasoning_identity_is_available_before_any_response_and_hides_secrets():
    grok = SimpleNamespace(route=SimpleNamespace(model='grok-4.7', provider_id='xai.grok-cli'),
        _reasoning_effort='medium', environment={'API_KEY': 'not-for-progress'})
    assert model_activity_identity(grok) == {
        'model': 'grok-4.7', 'reasoning_effort': 'medium', 'reasoning_source': 'configured',
        'provider_id': 'xai.grok-cli'}
    grok._reasoning_effort = None
    assert model_activity_identity(grok)['reasoning_source'] == 'cli_default'


def test_different_observed_backup_model_never_inherits_primary_reasoning():
    executor = SimpleNamespace(route=SimpleNamespace(model='primary', provider_id='xai.grok-cli'),
        _reasoning_effort='xhigh')
    assert model_activity_identity(executor, observed_model='backup') == {
        'model': 'backup', 'reasoning_effort': None, 'reasoning_source': 'not_reported',
        'provider_id': 'xai.grok-cli'}


def _executor(provider, model, **effort):
    return SimpleNamespace(route=SimpleNamespace(model=model, provider_id=provider), **effort)


@pytest.mark.parametrize('executor, reply, saved', [
    (_executor('openai.codex-cli', 'gpt-6.1-terra', reasoning_effort='medium'),
     ('openai.codex-cli', 'gpt-6.1-terra'), ('medium', 'configured')),
    (_executor('anthropic.claude-sdk', 'sonnet', reasoning_effort='medium'),
     ('anthropic.claude-sdk', 'claude-sonnet-5-5'), ('medium', 'configured')),
    (_executor('xai.grok-cli', 'grok-4.7', _reasoning_effort=None),
     ('xai.grok-cli', 'grok-4.7-0709'), (None, 'cli_default')),
    (_executor('deepseek', 'deepseek-v4-flash', reasoning_effort='high'),
     ('deepseek', 'deepseek-v4-flash'), ('high', 'configured')),
    (_executor('deepseek', 'deepseek-v4-flash', reasoning_effort=None),
     ('deepseek', 'deepseek-v4-flash'), (None, 'default')),
    (_executor('agent-rocko-local', 'qwen-local'),
     ('agent-rocko-local', 'qwen-local'), (None, 'default')),
    (_executor('deepseek', 'deepseek-v4-flash', reasoning_effort='high'),
     ('deepseek', 'other-model'), (None, 'not_reported')),
    (_executor('anthropic.claude-sdk', 'sonnet', reasoning_effort='high'),
     ('deepseek', 'deepseek-v4-flash'), (None, 'not_reported')),
    (_executor('openai.codex-cli', 'gpt-6.1-terra', reasoning_effort='high'),
     ('openai', 'gpt-6.1-terra'), (None, 'not_reported')),
], ids=['codex', 'claude-alias', 'grok-default', 'hosted-set', 'hosted-default', 'local', 'hosted-other-model',
        'another-provider', 'another-provider-same-name'])
def test_a_reply_saves_the_reasoning_its_call_ran_with_on_every_route_kind(executor, reply, saved):
    result = SimpleNamespace(provider_id=reply[0], observed_model=reply[1])
    assert reply_reasoning(executor, result) == {'reasoning_effort': saved[0], 'reasoning_source': saved[1]}
