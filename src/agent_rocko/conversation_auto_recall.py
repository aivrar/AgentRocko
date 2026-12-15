"""Small same-conversation FTS recall captured once with the accepted request."""
import json
import re
import sqlite3
import time

from .harness_event_store import HarnessEventSpec, session_stream_id
from .historical_archive import HistoricalRecallAuthority, default_chat_history_binding


_STOP = frozenset('a an and are as at be been but by can could did do does for from '
    'had has have how i if in into is it its me my of on or our please remember '
    'said tell than that the their them then there these they this those to us '
    'was we were what when where which who why will with would you your '
    # Wave 16: filler and time words match nearly every message and crowd out the real topic.
    'about after again also already always any anything before being between check doing done earlier '
    'everything going got happened here just know last let like look make more most much need next '
    'nothing now only other over really right same should show some something still sure take thing '
    'things think time today very want well work yesterday yes'.split())
_QUERY_WORDS = 8  # Wave 16: one any-word bm25 search over the most specific words.
_EXCERPTS = 3


def mark_new_chat(fabric, capsule, checkpoint, command_id):
    """Recall and later checkpoints stay after this point. Saved messages and asked-for searches are untouched."""
    from .context_checkpoint import NEW_CHAT_EVENT
    stream = session_stream_id(capsule.session)
    through = next(source.last_sequence for source in checkpoint.sources if source.stream_id == stream)
    payload = {'schema_version': 1, 'capsule_id': capsule.capsule_id, 'through_sequence': through}
    fabric.event_store.append_command(command_id='chat-new-chat-' + command_id, command=payload, stream_id=stream,
        stream_kind='session', session=capsule.session, operation_id=None, correlation_id=command_id,
        events=(HarnessEventSpec(NEW_CHAT_EVENT, payload),))


def recall_conversation(fabric, capsule, prompt, snapshot, check):
    """One any-word bm25 query over up to eight literal keywords, up to three exact excerpts, at most 4KiB with notes.

    Never search siblings implicitly. Recent messages are already working input;
    this supplements older records. Sterile/role decisions belong to the caller.
    """
    words = list(dict.fromkeys(word.casefold() for word in
        re.findall(r'[^\W_]{3,64}', prompt[:2048], flags=re.UNICODE)
        if word.casefold() not in _STOP))
    if not words:
        return snapshot
    check()
    stream = session_stream_id(capsule.session)
    commits = fabric.event_store.read_stream_events_by_type(stream,
        'context.checkpoint.committed', newest=True, limit=1)
    retained = ()
    if commits:
        from .context_checkpoint import ContextCheckpointArtifact
        commit = commits[0]
        reference = ContextCheckpointArtifact.from_dict({key: commit.payload[key]
            for key in ('checkpoint_id', 'checkpoint_sha256', 'artifact')})
        checkpoint = fabric.context_checkpoints.load(reference)
        if checkpoint.capsule_id != capsule.capsule_id or not any(source.stream_id == stream for source in checkpoint.sources):
            raise ValueError('Recall checkpoint belongs to another conversation')
        retained = tuple(message.source_event_hash for message in checkpoint.messages)
        cutoff = next(source.last_sequence for source in checkpoint.sources if source.stream_id == stream) + 1
    else:
        recent = fabric.event_store.read_stream_events_by_type(stream,
            'chat.user.message', newest=True, limit=8)
        if len(recent) < 8:
            return snapshot
        cutoff = min(event.sequence for event in recent)
    from .context_history_window import new_chat_floor_mark
    started = new_chat_floor_mark(fabric.event_store, stream)  # Source272: the highest through, not the newest mark.
    floor = started.payload['through_sequence'] if started is not None else None
    if floor is not None and cutoff <= floor + 1:
        return snapshot  # Nothing lies between the new chat and the cutoff, so no search can find anything.
    authority = HistoricalRecallAuthority('capsule/' + capsule.capsule_id,
        (capsule.capsule_id,), (stream,))
    def optional_read(call, *args, **kwargs):
        try:
            return call(*args, **kwargs)
        except Exception as error:
            busy = (getattr(error, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
            fabric._emit(level="WARNING", event_type=("orchestrator.recall.archive_busy" if busy else
                         "orchestrator.recall.archive_unavailable"), message="Skipped optional conversation history recall.",
                         details={"capsule_id": capsule.capsule_id, "exception_type": type(error).__name__},
                         outcome="degraded")
            return None

    if optional_read(fabric.historical_archive.refresh, default_chat_history_binding(stream, capsule.capsule_id),
                     max_events=512) is None:
        return snapshot
    value = (json.loads(snapshot) if snapshot is not None else
        {'schema_version': 3, 'capsule_id': capsule.capsule_id,
         'instruction_authority': False, 'observed_at_ms': time.time_ns() // 1_000_000,
         'omitted': False, 'records': []})
    hits = []
    seen = set()
    query = ' '.join(sorted(words, key=len, reverse=True)[:_QUERY_WORDS])  # Longest first; ties keep prompt order.
    def search(**kwargs):
        try:
            return fabric.historical_archive.search(query, match_any=True, **kwargs)
        except TypeError as error:
            if 'match_any' not in str(error):
                raise
            return fabric.historical_archive.search(query, **kwargs)  # An archive without any-word search.
    check()
    page = optional_read(search, authority=authority,
        limit=6, event_types=('chat.user.message', 'chat.assistant.message'),
        before_sequence=cutoff, excluded_event_hashes=retained, after_sequence=floor)
    if page is None:
        return snapshot
    for hit in page.hits:  # bm25 order: rows matching more of the words come first.
        if hit.sequence >= cutoff or hit.sequence in seen:
            continue
        check()
        exact = optional_read(fabric.historical_archive.recall, stream_id=stream,
            sequence=hit.sequence, authority=authority, offset=None)  # Excerpts use the indexed event receipt.
        if exact is None:
            return snapshot
        content = exact.content.encode('utf-8')
        item = {'stream_id': stream, 'sequence': hit.sequence,
                'event_hash': exact.event_hash, 'content_sha256': exact.content_sha256,
                'excerpt': content[:768].decode('utf-8', errors='ignore'),
                'truncated': len(content) > 768}
        candidate = {**value, 'schema_version': 3, 'history': [*hits, item]}
        if len(json.dumps(candidate, ensure_ascii=False, separators=(',', ':')).encode()) > 4096:
            continue
        hits.append(item)
        seen.add(hit.sequence)
        if len(hits) == _EXCERPTS:
            break
    check()
    if not hits:
        return snapshot
    return json.dumps({**value, 'schema_version': 3, 'history': hits},
                      ensure_ascii=False, separators=(',', ':'))
