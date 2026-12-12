"""Immutable size reuse must preserve byte limits and full input validation."""
from dataclasses import FrozenInstanceError, replace
import json

import pytest

from agent_rocko.contract_spine import retained_agent as contracts
from agent_rocko.contract_spine.json_value import encoded_json_size
from agent_rocko.contract_spine.session import SessionIdentity
from agent_rocko.retained_agent_authority import (
    create_agent_mailbox, enqueue_agent_message, transition_agent_message,
)


def queued(payload):
    empty = create_agent_mailbox(SessionIdentity(1, 'agent_rocko', 'build', 'instance', 'session'), 'worker')
    result = enqueue_agent_message(
        empty, expected_revision=0, message_id='message', sender_agent_id='main',
        recipient_agent_id='worker', message_type='assignment', visibility='summary',
        created_at_ms=1, deadline_at_ms=None, payload=payload,
    )
    assert result.status == 'applied'
    return result.snapshot


def test_repeated_budget_reads_do_not_reencode_retained_messages(monkeypatch):
    box = queued({'nested': [{'text': 'é🙂' * 100}]})
    # A new immutable instance has no inherited cache, even when replaced.
    message = replace(box.messages[0])
    box = replace(box, messages=(message,))
    original = contracts.encoded_json_size
    calls = []

    def measured(value):
        calls.append(value)
        return original(value)

    monkeypatch.setattr(contracts, 'encoded_json_size', measured)
    expected = encoded_json_size(message.as_dict())
    for _ in range(20):
        assert message.encoded_bytes == box.encoded_bytes == expected
    # Message construction already validated and cached its normalized size; repeated reads add 0 encodes.
    assert len(calls) == 0
    # Public validation still examines all message bytes, even after caching.
    assert contracts.validate_agent_mailbox_snapshot(box) == ()
    assert len(calls) == 1


def test_state_transition_and_restoration_use_exact_new_utf8_sizes():
    source = {'nested': [{'text': 'é🙂'}]}
    before = queued(source)
    original_bytes = before.encoded_bytes
    original_wire = before.to_json()
    source['nested'][0]['text'] = 'changed'
    assert before.to_json() == original_wire
    with pytest.raises(FrozenInstanceError):
        before.messages[0].payload = {}
    with pytest.raises(TypeError):
        before.messages[0].payload['nested'][0]['text'] = 'changed'
    delivered = transition_agent_message(
        before, 'message', 'delivered', expected_revision=before.revision, observed_at_ms=2,
    )
    assert delivered.status == 'applied'
    after = delivered.snapshot
    assert after.encoded_bytes == original_bytes + len('delivered') - len('queued')
    assert before.encoded_bytes == original_bytes and before.to_json() == original_wire
    restored = contracts.AgentMailboxSnapshot.from_json(after.to_json())
    assert restored == after and restored.encoded_bytes == after.encoded_bytes
    assert restored.encoded_bytes == sum(encoded_json_size(m.as_dict()) for m in restored.messages)
    assert 'encoded_bytes' not in json.loads(restored.to_json())
    assert 'encoded_bytes' not in restored.messages[0].as_dict()


def test_cached_counts_cannot_be_supplied_by_serialized_input(monkeypatch):
    box = queued({'text': 'é🙂' * 100})
    size = box.encoded_bytes
    raw = box.as_dict()
    raw['messages'][0]['encoded_bytes'] = 0
    with pytest.raises(ValueError):
        contracts.AgentMailboxSnapshot.from_dict(raw)
    # A cached aggregate is not consulted by the public mailbox validator.
    monkeypatch.setattr(contracts, 'MAX_AGENT_MAILBOX_BYTES', size-1)
    assert any('encoded size exceeds' in issue for issue in contracts.validate_agent_mailbox_snapshot(box))
    with pytest.raises(ValueError, match='encoded size exceeds'):
        replace(box, revision=box.revision+1)
