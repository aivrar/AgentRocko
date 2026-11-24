"""Mailbox transitions reuse frozen messages without weakening external validation."""
from dataclasses import replace

import pytest

from agent_rocko.contract_spine import retained_agent as contracts
from agent_rocko.retained_agent_authority import transition_agent_message

SESSION = dict(schema_version=1, service_id='agent_rocko', build_id='build',
               instance_id='instance', session_id='session')


def message(index, *, text='x' * 1024):
    return contracts.AgentMailboxMessage(
        schema_version=1, message_id=f'message-{index}', sender_agent_id='parent',
        recipient_agent_id='worker', message_type='assignment', visibility='read',
        state='queued', sequence=index+1, created_at_ms=1, deadline_at_ms=None,
        payload={'text': text}, artifact_refs=(),
    )


def mailbox(messages):
    return contracts.AgentMailboxSnapshot(
        schema_version=1, session=SESSION, owner_agent_id='worker', revision=0,
        next_sequence=len(messages)+1, messages=messages,
    )


def test_one_transition_does_not_encode_all_unchanged_payloads(monkeypatch):
    before = mailbox(tuple(message(index) for index in range(64)))
    calls = []
    original = contracts.encoded_json_size

    def measured(value):
        calls.append(value.get('message_id'))
        return original(value)

    monkeypatch.setattr(contracts, 'encoded_json_size', measured)
    result = transition_agent_message(before, 'message-0', 'delivered',
                                      expected_revision=0, observed_at_ms=2)
    assert result.status == 'applied'
    assert result.snapshot.messages[0].state == 'delivered'
    assert before.messages[0].state == 'queued'
    assert calls and set(calls) == {'message-0'}
    assert len(calls) <= 3
    assert contracts.AgentMailboxSnapshot.from_json(result.snapshot.to_json()) == result.snapshot
    calls.clear()
    assert contracts.validate_agent_mailbox_snapshot(result.snapshot) == ()
    assert len(calls) == 64  # Explicit validation checks every canonical message.


def test_constructor_keeps_message_validation_and_detaches_payloads():
    raw = message(0).as_dict()
    instance = mailbox((raw,))
    raw['payload']['text'] = 'changed later'
    assert instance.messages[0].payload['text'] == 'x' * 1024
    with pytest.raises(TypeError):
        instance.messages[0].payload['text'] = 'changed again'
    raw['state'] = 'invented'
    with pytest.raises(ValueError, match='unsupported message state'):
        mailbox((raw,))


def test_queue_relationships_and_byte_limit_still_apply_to_typed_messages():
    item = message(0)
    with pytest.raises(ValueError, match='duplicate message id'):
        mailbox((item, replace(item, sequence=2)))
    with pytest.raises(ValueError, match='must match mailbox owner'):
        mailbox((replace(item, recipient_agent_id='another'),))
    large = tuple(message(index, text='x' * 30000) for index in range(9))
    with pytest.raises(ValueError, match='encoded size exceeds'):
        mailbox(large)
    valid = mailbox(large[:8])
    # Explicit validation must not trust instance size caches, including a
    # deliberately corrupted object supplied by a caller in this test.
    for item in large:
        item.__dict__['encoded_bytes'] = 0
    object.__setattr__(valid, 'messages', large)
    object.__setattr__(valid, 'next_sequence', 10)
    assert any('encoded size exceeds' in error
               for error in contracts.validate_agent_mailbox_snapshot(valid))
