"""Optional quote failures must not repeatedly spend calls or weaken checkpoints."""
import pytest

from agent_rocko.context_checkpoint import AUTOMATIC_CHECKPOINT_NOTICE
from agent_rocko.context_semantic_memory import memory_rows
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError
from agent_rocko.optional_summary_retry import OptionalSummaryRetry
from .test_context_semantic_memory import prepare, latest
from .test_conversation_branches import seed


def test_repeated_bad_quotes_skip_two_real_compactions_then_retry(tmp_path):
    fabric, executor, _, _, _ = prepare(tmp_path, invalid=True)
    now = [100.0]
    fabric.harness.runtime._summary_retry = OptionalSummaryRetry(clock=lambda: now[0])
    progress = []
    checkpoints = []
    for index in range(4):
        if index:
            seed(fabric, [('chat.user.message', 'New unpinned discussion ' + 'z' * 6000)],
                 key='more-discussion-' + str(index))
        fabric.chat(capsule_id='rocko', request_id='cooldown-' + str(index),
                    prompt='Continue.', on_stream_event=progress.append)
        reference, checkpoint = latest(fabric)
        checkpoints.append(reference.checkpoint_id)
        assert checkpoint.summary == AUTOMATIC_CHECKPOINT_NOTICE
        assert memory_rows(checkpoint.summary) is None
        fabric.context_checkpoints.restore(reference)
        assert fabric.resource_broker.snapshot()['active_count'] == 0
    assert len(set(checkpoints)) == 4
    assert sum(r.request_id.startswith('compact-') for r in executor.requests) == 2
    assert sum(bool(e.activity and 'cooling down' in e.activity.get('label', ''))
               for e in progress) == 1
    now[0] += 1801
    seed(fabric, [('chat.user.message', 'Another discussion ' + 'y' * 6000)], key='after-cooldown')
    fabric.chat(capsule_id='rocko', request_id='retry-after-cooldown', prompt='Continue.')
    assert sum(r.request_id.startswith('compact-') for r in executor.requests) == 3
    assert latest(fabric)[1].summary == AUTOMATIC_CHECKPOINT_NOTICE


def test_route_context_success_and_stale_result_reset_only_their_state():
    now = [1.0]
    gate = OptionalSummaryRetry(clock=lambda: now[0])
    key = ('route-a', 8192)
    first, _ = gate.begin('a', key)
    gate.failed(first)
    gate.failed(gate.begin('a', key)[0])
    assert gate.begin('a', key) == (None, True)
    assert gate.begin('a', key) == (None, False)
    # Another session and a genuinely different route/context are independent.
    assert gate.begin('b', key)[0] is not None
    changed, _ = gate.begin('a', ('route-a', 16384))
    assert changed is not None
    gate.failed(first)  # A late old-route completion cannot poison the new one.
    gate.failed(changed)
    gate.succeeded(changed)
    fresh, _ = gate.begin('a', ('route-a', 16384))
    assert fresh is not changed and fresh.failures == 0
    gate.failed(fresh)
    gate.failed(fresh)
    now[0] += 1801
    assert gate.begin('a', ('route-a', 16384))[0] is not None
    for index in range(300):
        gate.begin('session-' + str(index), key)
    assert len(gate._sessions) == 256


@pytest.mark.parametrize('reason,code', [('cancelled', 'cancelled'),
    ('host_stopping', 'cancelled'), ('application_deadline', 'task_timeout')])
def test_cooldown_never_swallows_an_existing_stop(tmp_path, reason, code):
    fabric, executor, _, _, _ = prepare(tmp_path)
    runtime = fabric.harness.runtime
    session = fabric._capsule_session('rocko')
    key = (executor.route, executor.context_tokens)
    attempt, _ = runtime._summary_retry.begin(session.session_id, key)
    runtime._summary_retry.failed(attempt)
    runtime._summary_retry.failed(attempt)
    class Signal:
        def is_set(self):
            return True
    signal = Signal()
    signal.reason = reason
    summarize = runtime._checkpoint_summarizer(executor, session, 'stopped-summary', signal, None)
    with pytest.raises(ModelProviderError) as caught:
        summarize([], None, 2048)
    assert caught.value.code == code
    if reason == 'host_stopping':
        assert isinstance(caught.value, ModelExecutionCancelled)
        assert caught.value.cancellation_reason == reason
    assert executor.requests == []
