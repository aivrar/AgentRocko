"""Source270: a stored turn's context receipt carries the omitted count and the full list's hash, not the ids; old
rows that still list ids read the same in the status."""
import hashlib
import json

from agent_rocko.harness_context import ContextLossReceipt, HarnessContextProjection
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.model_harness_runtime import _context_receipt
from agent_rocko.session_context_status import session_context_status

from .test_conversation_branches import events, seed, setup
from .test_new_chat import start


def _loss(count):
    ids = tuple(f'event-{n:032x}' for n in range(count))
    digest = hashlib.sha256(json.dumps(sorted(ids)).encode()).hexdigest()
    return ContextLossReceipt(omitted_event_ids=ids, omitted_sha256=digest, reason='checkpoint')


def test_the_receipt_keeps_the_count_reason_and_hash_and_no_ids():
    loss = _loss(3000)
    receipt = _context_receipt(HarnessContextProjection(messages=(), selected_event_ids=('a',), source_heads={},
                                                        projected_bytes=0, loss_receipt=loss))
    assert receipt['loss_receipt'] == {'omitted_sha256': loss.omitted_sha256, 'reason': 'checkpoint',
                                       'omitted_count': 3000}
    assert len(json.dumps(receipt)) < 1024


def test_no_loss_stays_none():
    receipt = _context_receipt(HarnessContextProjection(messages=(), selected_event_ids=('a',), source_heads={},
                                                        projected_bytes=0))
    assert receipt['loss_receipt'] is None


def _routing_rows(fabric):
    return [event for event in events(fabric, 'rocko') if event.event_type == 'model.execution.routing-bound']


def test_a_real_turn_after_a_new_chat_stores_the_count_and_the_status_reads_it(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    for batch in range(10):  # A command holds at most 32 events.
        seed(fabric, [('chat.user.message', f'old {batch}-{n}') for n in range(30)], key=f'old-{batch}')
    start(fabric, retain_recent=False)
    fabric.chat(capsule_id='rocko', request_id='after', prompt='Hello again')
    row = _routing_rows(fabric)[-1]
    loss = row.payload['context_receipt']['loss_receipt']
    assert 'omitted_event_ids' not in loss and loss['omitted_count'] >= 300
    status = session_context_status(fabric, fabric._retained_capsule('rocko'))['last_chat_projection']
    assert status['omitted_events'] == loss['omitted_count']


def test_an_old_row_that_lists_ids_reads_the_same_in_the_status(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    fabric.chat(capsule_id='rocko', request_id='turn', prompt='Hello')
    session = fabric._capsule_session('rocko')
    old = {'context_receipt': {'selected_event_ids': ['a'], 'projected_bytes': 10,
                               'loss_receipt': {'omitted_event_ids': ['x', 'y', 'z'], 'omitted_sha256': '0' * 64,
                                                'reason': 'checkpoint'}},
           'max_output_tokens': 64}
    fabric.event_store.append_command(command_id='old-row', command={'key': 'old-row'},
        stream_id=session_stream_id(session), stream_kind='session', session=session, operation_id=None,
        correlation_id='old-row', events=(HarnessEventSpec('model.execution.routing-bound', old),))
    status = session_context_status(fabric, fabric._retained_capsule('rocko'))['last_chat_projection']
    assert status['omitted_events'] == 3 and status['request_id'] == 'old-row'
