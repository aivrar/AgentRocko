"""Earlier exact checkpoints save history cost without shrinking the route."""
import pytest

from agent_rocko.context_checkpoint import CheckpointAwareContextProjector
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from .test_context_checkpoint import _append, _session
from .test_priority_context_recovery import _accepted, _store


def _past_turns(events, count=47):
    for index in range(count):
        request = f'past-{index}'
        _accepted(events, request, f'Past question {index}: ' + 'u' * 1900)
        events.append_command(command_id=f'finish-{request}', command={'past':index},
            stream_id=session_stream_id(_session()), stream_kind='session',
            session=_session(), operation_id=None, correlation_id=request,
            events=(HarnessEventSpec('chat.assistant.message', {'content':f'Past answer {index}: ' + 'a' * 1900}),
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
