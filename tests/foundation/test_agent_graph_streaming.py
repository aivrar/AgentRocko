"""Large valid graphs retain canonical identity without an unbounded document."""
import hashlib
import json
from dataclasses import replace

import pytest

from agent_rocko.agent_graph_contracts import (
    AGENT_GRAPH_JSON_CHUNK_BYTES,
    MAX_AGENT_GRAPH_JSON_BYTES,
    AgentCapsule,
    AgentGraphSnapshot,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.contract_spine.retained_agent import AgentMailboxSnapshot


def graph(count, objective):
    capsules, mailboxes = [], []
    for index in range(count):
        identity = f"agent-{index:04}"
        session = SessionIdentity(1, "agent_rocko", "build-1", "instance-1", identity)
        capsules.append(AgentCapsule(
            1, "graph-1", identity, session,
            "master_orchestrator" if index == 0 else "worker",
            "system" if index == 0 else "delegated",
            None if index == 0 else "agent-0000", identity, objective,
            "active", "logical", 0, 1, 1, None, (), (), index == 0,
            1 if index == 0 else 0,
        ))
        mailboxes.append(AgentMailboxSnapshot(1, session, identity, 0, 1))
    return replace(AgentGraphSnapshot.empty("graph-1"),
                   capsules=tuple(capsules), mailboxes=tuple(mailboxes))


def canonical(snapshot):
    return json.dumps(snapshot.as_dict(), ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode("utf-8")


@pytest.mark.parametrize('count,objective', [
    (0, "unused"), (2, 'Unicode 雪 🎵, quotes " and backslash \\'),
    (1, '\x00' * 16384), (8, '雪' * 5461),
], ids=['empty', 'unicode', 'escaped-controls', 'wide-unicode'])
def test_stream_is_identical_to_existing_canonical_document(count, objective):
    snapshot = graph(count, objective)
    chunks = list(snapshot.iter_json())
    expected = canonical(snapshot)
    assert chunks and all(isinstance(chunk, bytes) and 0 < len(chunk) <= AGENT_GRAPH_JSON_CHUNK_BYTES for chunk in chunks)
    assert all(len(chunk) == AGENT_GRAPH_JSON_CHUNK_BYTES for chunk in chunks[:-1])
    assert b''.join(chunks) == snapshot.to_json() == expected
    assert snapshot.sha256() == hashlib.sha256(expected).hexdigest()
    assert AgentGraphSnapshot.from_json(expected) == snapshot


def test_valid_large_graph_exports_and_hashes_without_relaxing_document_limits():
    snapshot = graph(128, 'x' * 16384)
    expected = canonical(snapshot)
    assert len(expected) > MAX_AGENT_GRAPH_JSON_BYTES
    assert b''.join(snapshot.iter_json()) == expected
    assert snapshot.sha256() == hashlib.sha256(expected).hexdigest()
    with pytest.raises(ValueError, match='persistence limit'):
        snapshot.to_json()
    with pytest.raises(ValueError):
        AgentGraphSnapshot.from_json(expected)
    assert replace(snapshot, revision=1).sha256() != snapshot.sha256()


def test_stream_can_be_closed_early_without_changing_snapshot():
    snapshot = graph(8, 'x' * 16384)
    stream = snapshot.iter_json()
    assert len(next(stream)) == AGENT_GRAPH_JSON_CHUNK_BYTES
    stream.close()
    assert b''.join(snapshot.iter_json()) == canonical(snapshot)
