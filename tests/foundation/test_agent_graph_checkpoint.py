import json
import sqlite3
from dataclasses import replace

import pytest

import agent_rocko.durable_agent_graph as graph_module
from agent_rocko.agent_graph_checkpoint import GRAPH_CHECKPOINT_EVENT
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority, DurableAgentGraphIntegrityError
from agent_rocko.harness_event_store import HarnessEventStore, HarnessEventSpec
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from tests.foundation.test_durable_agent_graph import _session, _root_and_child


def authority(path, *, checkpoints=True):
    return DurableAgentGraphAuthority(HarnessEventStore(path/'events.sqlite3'),
        session=_session('root-session'), graph_id='graph-1',
        artifact_store=ImmutableHarnessArtifactStore(path/'artifacts') if checkpoints else None)


@pytest.fixture
def saved(tmp_path, monkeypatch):
    monkeypatch.setattr(graph_module, 'GRAPH_CHECKPOINT_INTERVAL', 2)
    writer = authority(tmp_path)
    expected = _root_and_child(writer).snapshot
    assert writer.checkpoint_status()['state'] == 'captured'
    return writer, expected


def test_checkpoint_verifies_entire_chain_and_replays_only_new_graph_changes(tmp_path, saved):
    writer, expected = saved
    reader = authority(tmp_path)
    assert reader.snapshot() == expected
    assert reader.checkpoint_status() == dict(state='available', revision=2, restored=True,
                                              verified_events=3, replayed_events=0)
    updated = writer.transition_capsule('child-1', 'paused', expected_graph_revision=2,
        expected_capsule_revision=0, observed_at_ns=3_000_000_000, command_id='pause-child').snapshot
    restarted = authority(tmp_path)
    assert restarted.snapshot() == updated
    assert restarted.checkpoint_status()['verified_events'] == 4
    assert restarted.checkpoint_status()['replayed_events'] == 1
    # A previous reader without checkpoint support still reconstructs the same graph.
    assert authority(tmp_path, checkpoints=False).snapshot() == updated


def test_checkpoint_is_idempotent_and_does_not_claim_process_ownership(tmp_path, saved):
    writer, expected = saved
    assert writer.resource_broker is None
    for _ in range(3):
        writer.checkpoint_if_due()
    child = next(c for c in expected.capsules if c.capsule_id == 'child-1')
    assert authority(tmp_path).create_capsule(child, expected_graph_revision=1,
        command_id='create-child').snapshot == expected
    events = writer.event_store.read_stream(writer.stream_id)
    assert len([e for e in events if e.event_type == GRAPH_CHECKPOINT_EVENT]) == 1
    assert writer.snapshot() == expected


@pytest.mark.parametrize('damage', ['missing', 'corrupt'])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_missing_or_corrupt_checkpoint_falls_back_to_full_verified_replay(tmp_path, saved, damage):
    writer, expected = saved
    event = writer.event_store.read_stream_events_by_type(writer.stream_id, GRAPH_CHECKPOINT_EVENT)[0]
    target = tmp_path/'artifacts'/event.payload['archive']['relative_path']
    if damage == 'missing':
        target.unlink()
    else:
        raw = target.read_bytes()
        target.write_bytes(b'!' + raw[1:])
    reader = authority(tmp_path)
    assert reader.snapshot() == expected
    status = reader.checkpoint_status()
    assert status['state'] == 'unavailable' and status['restored'] is False
    assert status['verified_events'] == 3 and status['replayed_events'] == 2


def test_old_journal_corruption_is_not_hidden_by_a_valid_checkpoint(tmp_path, saved):
    writer, _ = saved
    with sqlite3.connect(tmp_path/'events.sqlite3') as db:
        db.execute("UPDATE harness_events SET payload_json='{}' WHERE stream_id=? AND sequence=1", (writer.stream_id,))
    with pytest.raises(DurableAgentGraphIntegrityError):
        authority(tmp_path).snapshot()


def test_checkpoint_with_wrong_source_anchor_is_rejected(tmp_path, saved):
    writer, _ = saved
    checkpoint = writer.event_store.read_stream_events_by_type(writer.stream_id, GRAPH_CHECKPOINT_EVENT)[0]
    payload = dict(checkpoint.payload)
    payload['source_head_hash'] = '0'*64
    writer.event_store.append_command(command_id='wrong-checkpoint', command=payload,
        stream_id=writer.stream_id, stream_kind='session', session=writer.session,
        operation_id=None, correlation_id='wrong-checkpoint',
        events=(HarnessEventSpec(GRAPH_CHECKPOINT_EVENT, payload),))
    with pytest.raises(DurableAgentGraphIntegrityError, match='source does not match'):
        authority(tmp_path).snapshot()


def test_interrupted_checkpoint_does_not_fail_or_undo_committed_graph_command(tmp_path, monkeypatch):
    monkeypatch.setattr(graph_module, 'GRAPH_CHECKPOINT_INTERVAL', 2)
    writer = authority(tmp_path)
    def unavailable(*args, **kwargs):
        raise OSError('simulated interrupted artifact write')
    original = writer._checkpoint_archive.save
    monkeypatch.setattr(writer._checkpoint_archive, 'save', unavailable)
    expected = _root_and_child(writer).snapshot
    assert writer.checkpoint_status()['state'] == 'write_failed'
    assert len(writer.event_store.read_stream(writer.stream_id)) == 2
    assert authority(tmp_path).snapshot() == expected
    monkeypatch.setattr(writer._checkpoint_archive, 'save', original)
    assert writer.checkpoint_if_due()['state'] == 'captured'
    assert authority(tmp_path).snapshot() == expected


def test_busy_graph_writer_defers_checkpoint_without_waiting_or_starting_threads(tmp_path, monkeypatch):
    monkeypatch.setattr(graph_module, 'GRAPH_CHECKPOINT_INTERVAL', 2)
    writer = authority(tmp_path, checkpoints=False)
    expected = _root_and_child(writer).snapshot
    reader = authority(tmp_path)
    with writer.event_store.acquire_execution_lease(writer.stream_id):
        assert reader.checkpoint_if_due()['state'] == 'busy'
    assert reader.checkpoint_if_due()['state'] == 'captured'
    assert authority(tmp_path).snapshot() == expected


def test_checkpoint_tracks_shared_stream_events_separately_from_graph_revision(tmp_path, saved, monkeypatch):
    writer, expected = saved
    writer.event_store.append_command(command_id='other-event', command={'kind': 'other'},
        stream_id=writer.stream_id, stream_kind='session', session=writer.session,
        operation_id=None, correlation_id='other-event',
        events=(HarnessEventSpec('other.event', {'unrelated': True}),))
    # No graph changes means no pointless new checkpoint for an unrelated event.
    assert writer.snapshot() == expected
    assert writer.checkpoint_if_due()['revision'] == 2
    reader = authority(tmp_path)
    assert reader.snapshot() == expected
    assert reader.checkpoint_status()['verified_events'] == 4
    assert reader.checkpoint_status()['replayed_events'] == 0


def test_checkpoint_cannot_relax_revision_type_validation(tmp_path):
    valid = authority(tmp_path/'valid', checkpoints=False)
    _root_and_child(valid)
    root = valid.event_store.read_stream(valid.stream_id)[0]
    reader = authority(tmp_path/'invalid')
    payload = {**root.payload, 'expected_graph_revision': False}
    event = reader.event_store.append_command(command_id='invalid-root', command=payload,
        stream_id=reader.stream_id, stream_kind='session', session=reader.session,
        operation_id=None, correlation_id='invalid-root',
        events=(HarnessEventSpec(root.event_type, payload),))[0]
    snapshot = graph_module._apply_event(graph_module.AgentGraphSnapshot.empty(reader.graph_id),
        event_type=root.event_type, payload=root.payload, event_hash=event.event_hash)
    reference = reader._checkpoint_archive.save(snapshot)
    checkpoint = dict(schema_version=1, graph_id=reader.graph_id, revision=1,
        source_sequence=event.sequence, source_head_hash=event.event_hash, archive=reference.as_dict())
    reader.event_store.append_command(command_id='invalid-prefix-checkpoint', command=checkpoint,
        stream_id=reader.stream_id, stream_kind='session', session=reader.session,
        operation_id=None, correlation_id='invalid-prefix-checkpoint',
        events=(HarnessEventSpec(GRAPH_CHECKPOINT_EVENT, checkpoint),))
    with pytest.raises(DurableAgentGraphIntegrityError, match='revision'):
        reader.snapshot()
    with pytest.raises(DurableAgentGraphIntegrityError, match='revision'):
        authority(tmp_path/'invalid', checkpoints=False).snapshot()
