"""Completion synthesis guidance stays bounded and preserves accepted replies."""
import pytest

from agent_rocko.harness_routing import MAX_ROUTED_PROMPT_BYTES
from .test_fabric_workflow_notification import _notify, _terminal
from .test_notification_model_admission import env
from .test_notification_round_history import _host


MARKER = '\nFinal response: '


def test_completion_dispatch_carries_evidence_limits_and_replays_once(env):
    host = _host(env, 2)
    context = host.fabric._chat_request_system_context(
        host.capsule, host.notice.request_id, notice=host.notice)
    assert MARKER in context
    assert 'preserve qualifiers and evidence limits' in context
    assert 'unknown, not proof of absence or shared behavior' in context
    assert 'Approval covers the exact reviewed outputs' in context
    assert 'requested format and level of detail' in context
    assert host.notice.as_dict()['completion']['reason'] not in context
    first = _notify(host)
    assert first['status'] == 'completed'
    assert any(context in message.content for message in env.provider.requests[0].messages)
    before = host.prior()
    replay = _notify(host)
    assert replay['replayed'] and replay['result'] == first['result']
    assert host.prior() == before and len(env.provider.requests) == 1
    _terminal(host, env.broker, expected_quota_records=1)


@pytest.mark.parametrize('rounds', [1, 2, 5])
def test_accepted_pre_synthesis_context_remains_byte_exact(env, monkeypatch, rounds):
    host = _host(env, rounds)
    build = host.fabric._chat_request_system_context
    current = build(host.capsule, host.notice.request_id, notice=host.notice)
    # Remove only the new final paragraph to recreate the pre-change context.
    legacy = current.split(MARKER, 1)[0]
    with monkeypatch.context() as patch:
        patch.setattr(host.fabric, '_chat_request_system_context', lambda *args, **kwargs: legacy)
        first = _notify(host)
    before = host.prior()
    assert build(host.capsule, host.notice.request_id, notice=host.notice) == legacy
    assert build(host.capsule, host.notice.request_id) == legacy
    replay = _notify(host)
    assert replay['replayed'] and replay['result'] == first['result']
    assert host.prior() == before and len(env.provider.requests) == 1
    _terminal(host, env.broker, expected_quota_records=1)


def test_optional_synthesis_never_pushes_an_existing_core_over_its_limit(env, monkeypatch):
    host = _host(env, 2)
    fabric = host.fabric
    base = fabric._capsule_system_context(host.capsule)
    current = fabric._chat_request_system_context(
        host.capsule, host.notice.request_id, notice=host.notice)
    legacy = current.split(MARKER, 1)[0]
    # retfix1: the bound that binds is the runtime's 32 KiB system_context; the core keeps bind()'s own bound.
    remaining = 32 * 1024 - len(legacy.encode('utf8'))
    assert remaining > 0
    padded_base = base + (' ' * remaining)
    monkeypatch.setattr(fabric, '_capsule_system_context', lambda _: padded_base)
    bounded = fabric._chat_request_system_context(
        host.capsule, host.notice.request_id, notice=host.notice)
    assert bounded == padded_base + legacy[len(base):]
    assert MARKER not in bounded
    assert len((host.runtime.system_prompt + '\n\n' + bounded).encode('utf8')) <= MAX_ROUTED_PROMPT_BYTES
    assert len(bounded.encode('utf8')) == 32 * 1024
    assert env.provider.requests == []
