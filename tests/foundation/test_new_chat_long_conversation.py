"""Source251: a new chat on a long conversation still answers, and its routing receipt stays bounded and checkable."""
import hashlib
import json

from agent_rocko.harness_event_store import MAX_HARNESS_EVENT_PAYLOAD_BYTES
from agent_rocko.harness_context import HarnessContextProjection
from agent_rocko.model_harness_runtime import MAX_CONTEXT_RECEIPT_IDS, _context_receipt
from agent_rocko.session_context_status import session_context_status

from .test_conversation_branches import events, seed, setup
from .test_new_chat import sent, start

OLD = 2400  # About 41 bytes per listed id: listing them all passes the 64 KB event limit.


def _receipt(fabric):
    rows = [event for event in events(fabric, 'rocko') if event.event_type == 'model.execution.routing-bound']
    return rows[-1].payload['context_receipt'], len(json.dumps(rows[-1].payload))


def _ids_sha256(ids):
    return hashlib.sha256(json.dumps(ids, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _long(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    for batch in range(OLD // 32 + 1):  # A command holds at most 32 events.
        seed(fabric, [('chat.user.message', f'old {batch}-{n}') for n in range(32)], key=f'old-{batch}')
    return fabric, executor


def test_a_new_chat_after_thousands_of_events_still_answers_with_a_bounded_receipt(tmp_path):
    fabric, executor = _long(tmp_path)
    start(fabric, retain_recent=False)
    fabric.chat(capsule_id='rocko', request_id='after-new-chat', prompt='Hello again')
    assert 'Hello again' in sent(executor) and 'old 0-0' not in sent(executor)
    receipt, size = _receipt(fabric)
    assert size < MAX_HARNESS_EVENT_PAYLOAD_BYTES
    loss = receipt['loss_receipt']
    # Source270: the count and the full list's hash, not a sample of ids.
    assert loss['omitted_count'] >= OLD and 'omitted_event_ids' not in loss and len(loss['omitted_sha256']) == 64
    status = session_context_status(fabric, fabric._retained_capsule('rocko'))['last_chat_projection']
    assert status['omitted_events'] == loss['omitted_count']


def test_a_long_selected_list_keeps_the_newest_ids_and_hashes_them_all():
    ids = tuple(f'event-{n:032x}' for n in range(OLD))
    receipt = _context_receipt(HarnessContextProjection(messages=(), selected_event_ids=ids, source_heads={},
                                                        projected_bytes=0))
    assert receipt['selected_event_ids'] == list(ids[-MAX_CONTEXT_RECEIPT_IDS:])
    assert receipt['selected_event_count'] == OLD and receipt['selected_event_ids_sha256'] == _ids_sha256(list(ids))
    assert len(json.dumps(receipt)) < MAX_HARNESS_EVENT_PAYLOAD_BYTES // 4


def test_a_short_receipt_lists_every_id_and_its_hash_matches(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan'), ('chat.assistant.message', 'Old answer')])
    fabric.chat(capsule_id='rocko', request_id='short', prompt='Hello')
    receipt, _ = _receipt(fabric)
    ids = receipt['selected_event_ids']
    assert receipt['selected_event_count'] == len(ids) >= 2
    assert receipt['selected_event_ids_sha256'] == _ids_sha256(ids)
