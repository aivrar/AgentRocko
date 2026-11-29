from __future__ import annotations

import pytest

from agent_rocko.context_checkpoint import (
    CheckpointAwareContextProjector, ContextCheckpointArtifact,
    ContextCheckpointIntegrityError, ContextCheckpointStore,
    build_verified_context_checkpoint,
)
from agent_rocko.harness_context import ContextCapacityError
from agent_rocko.harness_event_store import (
    HarnessEventSpec, HarnessEventStore, HarnessExecutionLeaseUnavailable, session_stream_id,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from .test_context_checkpoint import _append, _event_corpus, _session
from .test_model_harness_runtime import _runtime


def _accepted(store, request_id, prompt):
    return store.append_command(
        command_id=request_id, command={'request_id': request_id},
        stream_id=session_stream_id(_session()), stream_kind='session', session=_session(),
        operation_id=None, correlation_id=request_id,
        events=(HarnessEventSpec('chat.user.message', {'content': prompt}),
                HarnessEventSpec('model.execution.started', {'provider_id': 'fake'})))


def _store(tmp_path):
    events = HarnessEventStore(tmp_path / 'events.sqlite3')
    checkpoints = ContextCheckpointStore(events, ImmutableHarnessArtifactStore(tmp_path / 'artifacts'))
    return events, checkpoints


def _checkpoint(events, **updates):
    args = dict(checkpoint_id='manual-pin', capsule_id='rocko', operation_id=None,
                parent_checkpoint_id=None, created_at_ns=2_000_000_000,
                trigger='manual', summary='Verified exact retained context.', max_projected_bytes=1600)
    args.update(updates)
    return build_verified_context_checkpoint(events, **args)


def test_automatic_checkpoint_preserves_manual_pins_and_explicit_constraints(tmp_path):
    events, checkpoints = _store(tmp_path)
    corpus = _event_corpus(events)
    pinned = next(event for event in corpus if event.event_type == 'chat.user.message')
    manual = _checkpoint(corpus, required_event_ids=(pinned.event_id,))
    checkpoints.commit(manual, session=_session(), stream_kind='session', operation_id=None,
                       command_id='commit-manual-pin')
    for index in range(3):
        _accepted(events, f'intermediate-{index}', 'Recent exact request. ' + 'x' * 1000)
    current = _accepted(events, 'current', 'CURRENT exact request. ' + 'z' * 2000)[0]
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)
    projected = projector.project_chat(events.read_stream(session_stream_id(_session())),
                                      session=_session(), request_id='current')
    commits = [event for event in events.read_stream(session_stream_id(_session()))
               if event.event_type == 'context.checkpoint.committed']
    assert len(commits) == 2
    automatic = checkpoints.load(ContextCheckpointArtifact.from_dict({
        'checkpoint_id': commits[-1].payload['checkpoint_id'],
        'checkpoint_sha256': commits[-1].payload['checkpoint_sha256'],
        'artifact': commits[-1].payload['artifact']}))
    assert automatic.parent_checkpoint_id == manual.checkpoint_id
    assert pinned.event_id in automatic.required_event_ids
    assert current.event_id not in automatic.required_event_ids
    assert any(message.content == current.payload['content'] for message in projected.messages)
    assert any('MIDDLE EXACT CONSTRAINT' in message.content for message in projected.messages)
    assert set(event.event_id for event in corpus).issubset({
        event.event_id for event in events.read_stream(session_stream_id(_session()))})


def test_low_pressure_projection_does_not_repeat_the_canonical_read(tmp_path, monkeypatch):
    events, checkpoints = _store(tmp_path)
    _accepted(events, 'small', 'small prompt')
    corpus = events.read_stream(session_stream_id(_session()))
    def unexpected_read(*args, **kwargs):
        raise AssertionError('under-budget chat repeated a full canonical read')
    monkeypatch.setattr(events, 'read_stream', unexpected_read)
    projected = CheckpointAwareContextProjector(checkpoints, max_bytes=8192).project_chat(
        corpus, session=_session(), request_id='small')
    assert projected.messages[-1].content == 'small prompt'


def test_irreducible_current_request_fails_cleanly_without_checkpoint(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok'])
    runtime.context_projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store, max_bytes=1024)
    with pytest.raises(ContextCapacityError):
        runtime.chat(_session(), request_id='oversized', prompt='x' * 2000)
    events = runtime.store.read_stream(session_stream_id(_session()))
    assert events[-1].event_type == 'chat.turn.failed'
    assert not any(event.event_type == 'context.checkpoint.committed' for event in events)
    assert worker.requests == []
    runtime.context_projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store, max_bytes=8192)
    assert runtime.chat(_session(), request_id='recovered', prompt='next').status == 'completed'


@pytest.mark.parametrize('kind', ['closed', 'wrong-stream', 'foreign-store'])
def test_checkpoint_rejects_inapplicable_supplied_lease(tmp_path, kind):
    events, checkpoints = _store(tmp_path)
    checkpoint = _checkpoint(_event_corpus(events))
    stream = session_stream_id(_session())
    owner = HarnessEventStore(tmp_path / 'foreign' / 'events.sqlite3') if kind == 'foreign-store' else events
    lease = owner.acquire_execution_lease('different-stream' if kind == 'wrong-stream' else stream)
    try:
        if kind == 'closed':
            lease.close()
        with pytest.raises(ValueError):
            checkpoints.commit(checkpoint, session=_session(), stream_kind='session', operation_id=None,
                               command_id='invalid-lease', execution_lease=lease)
        assert not any(event.event_type == 'context.checkpoint.committed'
                       for event in events.read_stream(stream))
    finally:
        lease.close()


def test_checkpoint_keeps_callers_lease_exclusive_until_caller_closes_it(tmp_path):
    events, checkpoints = _store(tmp_path)
    checkpoint = _checkpoint(_event_corpus(events))
    stream = session_stream_id(_session())
    with events.acquire_execution_lease(stream) as lease:
        checkpoints.commit(checkpoint, session=_session(), stream_kind='session', operation_id=None,
                           command_id='held-lease', execution_lease=lease)
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            events.acquire_execution_lease(stream)
    with events.acquire_execution_lease(stream):
        pass


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_corrupt_checkpoint_is_not_automatically_replaced(tmp_path):
    events, checkpoints = _store(tmp_path)
    checkpoint = _checkpoint(_event_corpus(events))
    committed = checkpoints.commit(checkpoint, session=_session(), stream_kind='session', operation_id=None,
                                   command_id='original-checkpoint')
    artifact = checkpoints.artifact_store.root / committed.reference.artifact.relative_path
    artifact.write_bytes(b'corrupt fixture')
    _accepted(events, 'after-corruption', 'new prompt')
    corpus = events.read_stream(session_stream_id(_session()))
    with pytest.raises(ContextCheckpointIntegrityError):
        CheckpointAwareContextProjector(checkpoints, max_bytes=8192).project_chat(
            corpus, session=_session(), request_id='after-corruption')
    assert len(events.read_stream(session_stream_id(_session()))) == len(corpus)


def test_fallback_checkpoint_fits_required_context_larger_than_half_budget(tmp_path):
    events, checkpoints = _store(tmp_path)
    for index in range(3):
        _append(events, index=index + 1, event_type='operation.constraint.accepted',
                content=f'EXACT CONSTRAINT {index}: ' + 'c' * 49900)
    for index in range(60):
        _append(events, index=index + 4, event_type='chat.user.message', content='old ' + 'x' * 2000)
    current = _accepted(events, 'current', 'current ' + 'y' * 6000)[0]
    projection = CheckpointAwareContextProjector(checkpoints, max_bytes=256 * 1024).project_chat(
        events.read_stream(session_stream_id(_session())), session=_session(), request_id='current')
    assert projection.projected_bytes <= 256 * 1024 * 3 // 4
    assert current.event_id in projection.selected_event_ids
    assert sum('EXACT CONSTRAINT' in message.content for message in projection.messages) == 3
    assert sum(event.event_type == 'context.checkpoint.committed'
               for event in events.read_stream(session_stream_id(_session()))) == 1


def test_checkpoint_can_retain_a_maximum_canonical_constraint_with_its_prefix(tmp_path):
    events, _ = _store(tmp_path)
    content = 'c' * (64 * 1024 - 15)
    constraint = _append(events, index=1, event_type='operation.constraint.accepted', content=content)
    checkpoint = _checkpoint((constraint,), max_projected_bytes=100000)
    assert checkpoint.messages[0].content == 'Exact user constraint:\n' + content


def test_oversized_raw_message_is_rejected_by_canonical_store_before_checkpointing(tmp_path):
    events, _ = _store(tmp_path)
    with pytest.raises(ValueError):
        _append(events, index=1, event_type='chat.assistant.message', content='x' * (64 * 1024 + 1))


def test_mandatory_checkpoint_recovers_after_budget_shrink_and_optional_extra_pins(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok-init', 'ok-prior', 'ok-hard-ceiling', 'ok-dropped-extra'])
    stream = session_stream_id(_session())
    runtime.context_projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store, max_bytes=24 * 1024)
    assert runtime.chat(_session(), request_id='init-turn', prompt='init').status == 'completed'
    seeded = runtime.store.append_command(
        command_id='seed-prior-history', command={'seed': True},
        stream_id=stream, stream_kind='session', session=_session(),
        operation_id=None, correlation_id='seed-prior-history',
        events=(
            *(HarnessEventSpec('chat.user.message', {'content': f'prior-{index} ' + 'h' * 3500})
              for index in range(1, 6)),
            HarnessEventSpec('chat.work.saved', {'content': 'work-1 ' + 'w' * 650}),
            HarnessEventSpec('chat.runtime.result', {'content': 'result-1 ' + 'r' * 550}),
        ),
    )
    work, result = seeded[-2], seeded[-1]
    prior = runtime.chat(_session(), request_id='prior-large', prompt='prior-req ' + 'p' * 3000)
    assert prior.status == 'completed'
    assert prior.context.projected_bytes > 10_000

    runtime.context_projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store, max_bytes=10_000)
    hard_prompt = 'hard-ceiling ' + 'p' * 6500
    outcome = runtime.chat(_session(), request_id='shrunk-hard-ceiling', prompt=hard_prompt)
    assert outcome.status == 'completed'
    assert 10_000 - outcome.context.projected_bytes >= 1024
    assert {work.event_id, result.event_id} <= set(outcome.context.selected_event_ids)
    assert any(message.content == hard_prompt for message in worker.requests[-1].messages)

    runtime.store.append_command(
        command_id='extra-work-2', command={'index': 8},
        stream_id=stream, stream_kind='session', session=_session(),
        operation_id=None, correlation_id='extra-work-2',
        events=(
            HarnessEventSpec('chat.work.saved', {'content': 'work-2 ' + 'w' * 1400}),
            HarnessEventSpec('chat.runtime.result', {'content': 'result-2 ' + 'r' * 800}),
        ),
    )
    dropped_extra_prompt = 'drop-extra ' + 'q' * 6800
    outcome2 = runtime.chat(_session(), request_id='shrunk-drop-extra', prompt=dropped_extra_prompt)
    assert outcome2.status == 'completed'
    assert 10_000 - outcome2.context.projected_bytes >= 1024
    assert any(message.content == dropped_extra_prompt for message in worker.requests[-1].messages)


def test_irreducible_turn_after_budget_shrink_still_fails_closed(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok-init', 'ok-prior', 'should-not-run'])
    stream = session_stream_id(_session())
    runtime.context_projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store, max_bytes=24 * 1024)
    assert runtime.chat(_session(), request_id='init-turn', prompt='init').status == 'completed'
    runtime.store.append_command(
        command_id='seed-prior-history', command={'seed': True},
        stream_id=stream, stream_kind='session', session=_session(),
        operation_id=None, correlation_id='seed-prior-history',
        events=tuple(
            HarnessEventSpec('chat.user.message', {'content': f'prior-{index} ' + 'h' * 3500})
            for index in range(1, 6)
        ),
    )
    prior = runtime.chat(_session(), request_id='prior-large', prompt='prior-req ' + 'p' * 3000)
    assert prior.status == 'completed'
    assert prior.context.projected_bytes > 10_000
    commits_before = sum(
        1 for event in runtime.store.read_stream(stream)
        if event.event_type == 'context.checkpoint.committed'
    )
    dispatches_before = len(worker.requests)

    runtime.context_projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store, max_bytes=10_000)
    with pytest.raises(ContextCapacityError):
        runtime.chat(_session(), request_id='irreducible-shrunk', prompt='oversized ' + 'r' * 8800)
    events = runtime.store.read_stream(stream)
    assert events[-1].event_type == 'chat.turn.failed'
    assert sum(1 for event in events if event.event_type == 'context.checkpoint.committed') == commits_before
    assert len(worker.requests) == dispatches_before
