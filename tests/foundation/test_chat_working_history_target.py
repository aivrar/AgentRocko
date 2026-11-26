"""Earlier exact checkpoints save history cost without shrinking the route."""
import pytest

from agent_rocko.context_checkpoint import CheckpointAwareContextProjector, ContextCheckpointArtifact
from agent_rocko.harness_context import ContextCapacityError
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from .test_context_checkpoint import _append, _session
from .test_priority_context_recovery import _accepted, _store


def _past_turns(events, count=27):
    for index in range(count):
        request = f'past-{index}'
        _accepted(events, request, f'Past question {index}: ' + 'u' * 3300)
        events.append_command(command_id=f'finish-{request}', command={'past':index},
            stream_id=session_stream_id(_session()), stream_kind='session',
            session=_session(), operation_id=None, correlation_id=request,
            events=(HarnessEventSpec('chat.assistant.message', {'content':f'Past answer {index}: ' + 'a' * 3300}),
                    HarnessEventSpec('model.execution.completed', {'fixture':True})))


def test_below_hard_watermark_history_compacts_earlier_and_keeps_exact_pins(tmp_path):
    events, checkpoints = _store(tmp_path)
    constraint = _append(events, index=1, event_type='operation.constraint.accepted',
        content='Never replace the source recording or delete its receipts.')
    _past_turns(events)
    current = _accepted(events, 'current-soft', 'Inspect only the saved failed turn.')[0]
    corpus = events.read_stream(session_stream_id(_session()))
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=256 * 1024)
    original = projector.project_chat(corpus, session=_session(), request_id='current-soft')
    assert 96 * 1024 < original.projected_bytes < 256 * 1024 * .75
    assert events.read_stream(session_stream_id(_session())) == corpus
    changed = projector.project_chat(corpus, session=_session(), request_id='current-soft',
        working_target_bytes=192 * 1024)
    assert projector.max_bytes == 256 * 1024
    assert changed.projected_bytes < 144 * 1024
    assert changed.projected_bytes < original.projected_bytes * .75
    assert constraint.event_id in changed.selected_event_ids
    assert current.event_id in changed.selected_event_ids
    assert any(message.content == current.payload['content'] for message in changed.messages)
    assert any(constraint.payload['content'] in message.content for message in changed.messages)
    after = events.read_stream(session_stream_id(_session()))
    assert after[:len(corpus)] == corpus
    assert [event.event_type for event in after[len(corpus):]] == ['context.checkpoint.committed']
    assert after[-1].payload['checkpoint_id'].startswith('auto-chat-working-')
    assert changed.loss_receipt is not None
    assert changed.loss_receipt.omitted_event_ids
    _accepted(events, 'next-small', 'A small follow-up.')
    followup = projector.project_chat(events.read_stream(session_stream_id(_session())),
        session=_session(), request_id='next-small', working_target_bytes=192 * 1024)
    assert followup.projected_bytes < 144 * 1024
    assert sum(e.event_type == 'context.checkpoint.committed'
               for e in events.read_stream(session_stream_id(_session()))) == 1


def test_required_content_that_exceeds_soft_target_keeps_the_valid_original(tmp_path):
    events, checkpoints = _store(tmp_path)
    constraint = _append(events, index=1, event_type='operation.constraint.accepted',
        content='EXACT REQUIRED CONSTRAINT ' + 'p' * 9000)
    _past_turns(events, count=2)
    current = _accepted(events, 'oversized-soft', 'EXACT CURRENT INPUT ' + 'n' * 3000)[0]
    corpus = events.read_stream(session_stream_id(_session()))
    calls = []
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=64 * 1024,
        summarize=lambda *args: calls.append('summary'))
    original = projector(corpus)
    result = projector.project_chat(corpus, session=_session(), request_id='oversized-soft',
        working_target_bytes=8 * 1024)
    assert result == original and calls == []
    assert {constraint.event_id, current.event_id} <= set(result.selected_event_ids)
    assert events.read_stream(session_stream_id(_session())) == corpus


def test_small_route_and_under_target_history_do_not_add_a_second_read(tmp_path, monkeypatch):
    events, checkpoints = _store(tmp_path)
    _accepted(events, 'small-route', 'A small current request.')
    corpus = events.read_stream(session_stream_id(_session()))
    def unexpected(*args, **kwargs):
        pytest.fail('under-target history must not start another canonical read')
    monkeypatch.setattr(events, 'read_stream', unexpected)
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)
    result = projector.project_chat(corpus, session=_session(), request_id='small-route',
        working_target_bytes=192 * 1024)
    assert result.messages[-1].content == 'A small current request.'
    assert projector.max_bytes == 8192


@pytest.mark.parametrize('target', [True, 0, -1, 1023, '98304'])
def test_invalid_soft_target_is_rejected_without_checkpoint(tmp_path, target):
    events, checkpoints = _store(tmp_path)
    _accepted(events, 'bad-target', 'Current request.')
    corpus = events.read_stream(session_stream_id(_session()))
    with pytest.raises(ValueError, match='working_target_bytes'):
        CheckpointAwareContextProjector(checkpoints, max_bytes=8192).project_chat(
            corpus, session=_session(), request_id='bad-target', working_target_bytes=target)
    assert events.read_stream(session_stream_id(_session())) == corpus


def test_runtime_passes_the_soft_history_target_without_reducing_hard_capacity(tmp_path, monkeypatch):
    from .test_model_harness_runtime import _runtime
    runtime, worker, _ = _runtime(tmp_path, ['A recorded answer.'])
    before = getattr(worker, 'context_tokens', None)
    observed = []
    project = CheckpointAwareContextProjector.project_chat
    def spy(self, *args, **kwargs):
        observed.append((self.max_bytes, kwargs.get('working_target_bytes')))
        return project(self, *args, **kwargs)
    monkeypatch.setattr(CheckpointAwareContextProjector, 'project_chat', spy)
    runtime.chat(_session(), request_id='runtime-soft', prompt='A short request.')
    assert observed and observed[0][1] == 192 * 1024
    assert observed[0][0] == runtime.context_projector.max_bytes
    assert getattr(worker, 'context_tokens', None) == before


def _tiny_history(store, exchanges, *, session=None, padding=0):
    session = _session() if session is None else session
    for first in range(0, exchanges, 16):
        messages = tuple(
            HarnessEventSpec(kind, {'content': f'{kind} {index}' + 'x' * padding})
            for index in range(first, min(first + 16, exchanges))
            for kind in ('chat.user.message', 'chat.assistant.message')
        )
        store.append_command(command_id=f'tiny-{first}', command={'first': first},
            stream_id=session_stream_id(session), stream_kind='session', session=session,
            operation_id=None, correlation_id=f'tiny-{first}', events=messages)


def test_chat_routes_after_eleven_hundred_short_history_messages(tmp_path):
    from .test_model_harness_runtime import _runtime

    runtime, worker, _ = _runtime(tmp_path, ['A recorded answer.'])
    session = _session()
    runtime._ensure_session(session)
    _tiny_history(runtime.store, 550)
    stream = session_stream_id(session)
    before = runtime.store.read_stream(stream)

    outcome = runtime.chat(session, request_id='long-chat', prompt='Keep going.')
    assert outcome.status == 'completed'
    assert 256 < len(worker.requests[0].messages) <= 847 * 3 // 4
    assert sum(message.role == 'system' for message in worker.requests[0].messages) == 1
    assert worker.requests[0].messages[-1].content == 'Keep going.'
    assert runtime.store.read_stream(stream)[:len(before)] == before
    replay = runtime.chat(session, request_id='long-chat', prompt='Keep going.')
    assert replay.replayed and replay.result == outcome.result
    assert len(worker.requests) == 1


def test_count_watermark_checkpoints_and_restores_without_extracting_quotes(tmp_path):
    events, checkpoints = _store(tmp_path)
    _tiny_history(events, 317)
    constraint = _append(events, index=1, event_type='operation.constraint.accepted',
        content='Preserve this exact constraint.')
    current = _accepted(events, 'current-count', 'Preserve this exact request.')[0]
    stream = session_stream_id(_session())
    corpus = events.read_stream(stream)

    def unexpected_summary(*args):
        pytest.fail('count-only compaction must not call the model for quotes')

    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=256 * 1024,
        summarize=unexpected_summary)
    original = projector(corpus)
    assert len(original.messages) == 636
    assert original.projected_bytes < 48 * 1024

    projected = projector.project_chat(corpus, session=_session(), request_id='current-count',
        working_target_bytes=192 * 1024)
    after = events.read_stream(stream)
    assert after[:-1] == corpus
    assert after[-1].event_type == 'context.checkpoint.committed'
    reference = ContextCheckpointArtifact.from_dict({key: after[-1].payload[key]
        for key in ('checkpoint_id', 'checkpoint_sha256', 'artifact')})
    assert checkpoints.restore(reference) == projected == projector(after)
    assert len(projected.messages) <= 477
    assert {current.event_id, constraint.event_id} <= set(projected.selected_event_ids)


def _required_rows(events, count):
    stream = session_stream_id(_session())
    for first in range(0, count, 32):
        constraints = tuple(HarnessEventSpec('operation.constraint.accepted', {'content': f'Exact constraint {index}.'})
                            for index in range(first, min(first + 32, count)))
        events.append_command(command_id=f'constraints-{first}', command={'first': first},
            stream_id=stream, stream_kind='session', session=_session(), operation_id=None,
            correlation_id='count-constraints', events=constraints)


def test_count_limit_names_required_messages_notice_and_cap(tmp_path):
    events, checkpoints = _store(tmp_path)
    _required_rows(events, 847)
    _accepted(events, 'over-count', 'Exact current request.')
    stream = session_stream_id(_session())
    corpus = events.read_stream(stream)
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=256 * 1024)

    with pytest.raises(ContextCapacityError, match=r'needs 849 messages including the checkpoint notice.*limit is 847'):
        projector.project_chat(corpus, session=_session(), request_id='over-count')
    assert events.read_stream(stream) == corpus


@pytest.mark.parametrize('deferred', [False, True])
def test_mixed_count_and_byte_watermarks_preserve_quote_extraction(tmp_path, deferred):
    from agent_rocko.model_harness_runtime import _DeferredQuoteMemory

    events, checkpoints = _store(tmp_path)
    _tiny_history(events, 318, padding=200)
    _accepted(events, 'mixed-pressure', 'Keep going.')
    calls = []
    queue = _DeferredQuoteMemory() if deferred else None
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=256 * 1024,
        summarize=lambda *args: calls.append(args), deferred_summary=queue)
    corpus = events.read_stream(session_stream_id(_session()))
    original = projector(corpus)
    assert len(original.messages) == 637
    assert 144 * 1024 <= original.projected_bytes < 192 * 1024
    result = projector.project_chat(corpus, session=_session(), request_id='mixed-pressure',
        working_target_bytes=192 * 1024)
    assert result.projected_bytes <= original.projected_bytes * 3 // 4
    if deferred:
        assert queue.job is not None and not calls
    else:
        assert len(calls) == 1


def test_count_fallback_keeps_recent_evidence_and_leaves_headroom(tmp_path):
    events, checkpoints = _store(tmp_path)
    _required_rows(events, 700)
    evidence = [_append(events, index=index, event_type=kind, content='Keep this work reference.')
                for index, kind in enumerate(('chat.work.saved', 'chat.runtime.result'), 1)]
    _tiny_history(events, 80)
    latest = _accepted(events, 'pinned-pressure', 'Keep going.')[0]
    stream = session_stream_id(_session())
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=256 * 1024)
    first = projector.project_chat(events.read_stream(stream), session=_session(), request_id='pinned-pressure')
    assert len(first.messages) == 704
    assert {event.event_id for event in (*evidence, latest)} <= set(first.selected_event_ids)
    _accepted(events, 'next-pinned', 'Next request.')
    before = events.read_stream(stream)
    projector.project_chat(before, session=_session(), request_id='next-pinned')
    assert events.read_stream(stream) == before


def test_manual_checkpoint_bounds_restored_history(tmp_path):
    from .test_orchestrator_fabric import _fabric

    fabric = _fabric(tmp_path)
    session = fabric._chat_capsule('rocko').session
    _tiny_history(fabric.event_store, 550, session=session)
    result = fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id='manual-count',
        trigger='manual', summary='Saved decisions.', max_projected_bytes=256 * 1024,
        observed_at_ns=None, command_id='commit-manual-count')
    restored = fabric.context_checkpoints.restore(ContextCheckpointArtifact.from_dict(result['checkpoint']))
    assert len(restored.messages) == 847
