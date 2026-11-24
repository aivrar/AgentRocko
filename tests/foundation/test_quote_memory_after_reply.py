"""Source208: optional quote memory runs after the reply, never in front of it, and the next turn has the quotes."""
from agent_rocko.context_checkpoint import AUTOMATIC_CHECKPOINT_NOTICE, ContextCheckpointArtifact
from agent_rocko.context_semantic_memory import memory_rows
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_provider import ModelProviderCleanupError
from .test_context_semantic_memory import DECISION, latest, prepare


def _kinds(executor):
    return ['summary' if r.request_id.startswith('compact-') else 'chat' for r in executor.requests]


def _commits(fabric):
    stream = session_stream_id(fabric._capsule_session('rocko'))
    rows = [e for e in fabric.event_store.read_stream(stream) if e.event_type == 'context.checkpoint.committed']
    return [fabric.context_checkpoints.load(ContextCheckpointArtifact.from_dict(
        {k: e.payload[k] for k in ('checkpoint_id', 'checkpoint_sha256', 'artifact')})) for e in rows]


def test_the_first_chat_call_starts_with_no_summarizer_call_ahead_of_it(tmp_path, monkeypatch):
    monkeypatch.delenv('AR_HARNESS_QUOTE_MEMORY_AFTER_REPLY', raising=False)
    fabric, executor, _, _, decision = prepare(tmp_path)
    fabric.chat(capsule_id='rocko', request_id='first-turn', prompt='Continue the export task.')
    assert _kinds(executor) == ['chat', 'summary']  # The reply first, then the optional summary.
    first, quotes = _commits(fabric)
    assert first.summary == AUTOMATIC_CHECKPOINT_NOTICE and decision.event_id in first.omitted_event_ids
    # The quotes land as the first checkpoint's child, with the same exact messages kept.
    assert quotes.parent_checkpoint_id == first.checkpoint_id
    assert [m.source_event_id for m in quotes.messages] == [m.source_event_id for m in first.messages]
    assert memory_rows(quotes.summary) == [{'event_id': decision.event_id, 'event_hash': decision.event_hash,
                                            'role': 'user', 'quote': DECISION}]
    assert fabric.resource_broker.snapshot()['active_count'] == 0
    # The next turn restores them with no summary call, and the model sees the quote.
    fabric.chat(capsule_id='rocko', request_id='second-turn', prompt='Continue.')
    assert _kinds(executor) == ['chat', 'summary', 'chat']
    assert latest(fabric)[1].checkpoint_id == quotes.checkpoint_id
    assert any(DECISION in message.content for message in executor.requests[-1].messages)


def test_before_the_reply_keeps_the_quote_on_the_first_turn(tmp_path, monkeypatch):
    monkeypatch.setenv('AR_HARNESS_QUOTE_MEMORY_AFTER_REPLY', '0')  # The person chose before the reply.
    fabric, executor, _, _, decision = prepare(tmp_path)
    fabric.chat(capsule_id='rocko', request_id='first-turn', prompt='Continue the export task.')
    assert _kinds(executor) == ['summary', 'chat']
    [checkpoint] = _commits(fabric)
    assert memory_rows(checkpoint.summary)[0]['quote'] == DECISION


def test_a_summary_stopped_after_the_reply_leaves_the_reply_and_the_next_turn_working(tmp_path, monkeypatch):
    monkeypatch.delenv('AR_HARNESS_QUOTE_MEMORY_AFTER_REPLY', raising=False)
    fabric, executor, _, _, _ = prepare(tmp_path)
    runtime = fabric.harness.runtime

    def stopped(*args, **kwargs):
        def summarize(events, parent, budget):
            raise ModelProviderCleanupError('cli_cleanup_failed')
        return summarize
    monkeypatch.setattr(runtime, '_checkpoint_summarizer', stopped)
    fabric.chat(capsule_id='rocko', request_id='first-turn', prompt='Continue the export task.')  # No raise.
    [checkpoint] = _commits(fabric)
    assert checkpoint.summary == AUTOMATIC_CHECKPOINT_NOTICE and runtime._quote_memory_jobs == {}
    fabric.chat(capsule_id='rocko', request_id='second-turn', prompt='Continue.')
    assert _kinds(executor) == ['chat', 'chat']
