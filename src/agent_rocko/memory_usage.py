"""Bounded, read-only accounting from canonical accepted memory snapshots.

No counter writes on the model path: previews and uncertain retries cannot inflate
usage. Each page visits at most eight scoped streams and 64 accepted inputs.
"""
import json
import re

from .capsule_memory import _id, _integer
from .harness_context import recalled_user_content

MAX_USAGE_STREAMS = 8
MAX_USAGE_INPUTS = 64
_SHA256 = re.compile(r"[a-f0-9]{64}\Z")


def memory_usage_page(*, store, session, capsule_id, memory_id, check,
                      after_stream_id="", after_sequence=0):
    capsule_id = _id(capsule_id, "capsule_id")
    memory_id = _id(memory_id, "memory_id")
    if after_stream_id:
        after_stream_id = _id(after_stream_id, "after_stream_id")
    elif after_stream_id != "":
        raise ValueError("after_stream_id must be a string")
    after_sequence = _integer(after_sequence, "after_sequence", 0, 1_000_000)
    if after_sequence and not after_stream_id:
        raise ValueError("after_sequence requires after_stream_id")
    check()
    streams = store.enumerate_streams(session=session,
        at_or_after_stream_id=after_stream_id or None, limit=MAX_USAGE_STREAMS + 1,
        required_event_types=("chat.user.message", "recursive.model.accepted"))
    if after_stream_id and (not streams or streams[0].stream_id != after_stream_id):
        raise ValueError("Usage cursor is no longer available in this agent's history; restart the scan")
    evidence, scanned = [], 0
    next_cursor = None
    for index, stream in enumerate(streams[:MAX_USAGE_STREAMS]):
        check()
        start = after_sequence if stream.stream_id == after_stream_id else 0
        event_type = "chat.user.message" if stream.stream_kind == "session" else "recursive.model.accepted"
        events = store.read_stream_events_by_type(stream.stream_id, event_type,
            after_sequence=start, limit=MAX_USAGE_INPUTS - scanned + 1)
        remaining = MAX_USAGE_INPUTS - scanned
        for event in events[:remaining]:
            scanned += 1
            snapshot = event.payload.get("memory_context")
            if snapshot is None:
                continue
            recalled_user_content("", snapshot)  # The same bounded accepted-input validator.
            capture = json.loads(snapshot)
            if capture.get("capsule_id") != capsule_id:
                raise ValueError("Accepted memory snapshot has a different owner")
            seen = set()
            for record in capture["records"]:
                if not isinstance(record, dict):
                    raise ValueError("Accepted memory record is invalid")
                identity = _id(record.get("memory_id"), "memory_id")
                if identity in seen:
                    raise ValueError("Accepted memory snapshot contains a duplicate note")
                seen.add(identity)
                revision = _integer(record.get("revision"), "revision", 1, 32768)
                digest = record.get("sha256")
                if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                    raise ValueError("Accepted memory record digest is invalid")
                if identity == memory_id:
                    # Do not disclose an inherited source's text or identity after
                    # its permission changes. This counts the selected local note.
                    evidence.append(dict(stream_id=event.stream_id, event_id=event.event_id,
                        sequence=event.sequence, event_hash=event.event_hash,
                        accepted_at_ms=event.occurred_at_ns // 1_000_000,
                        kind="chat" if stream.stream_kind == "session" else "worker_or_reviewer",
                        revision=revision, sha256=digest))
        if len(events) > remaining:
            next_cursor = dict(after_stream_id=stream.stream_id, after_sequence=events[remaining - 1].sequence)
            break
        if scanned == MAX_USAGE_INPUTS or index + 1 == MAX_USAGE_STREAMS:
            if index + 1 < len(streams):
                next_cursor = dict(after_stream_id=stream.stream_id,
                    after_sequence=max(stream.sequence, events[-1].sequence if events else 0))
            break
    check()
    return dict(schema_version=1, capsule_id=capsule_id, memory_id=memory_id,
        instruction_authority=False, accepted_inputs_scanned=scanned,
        captures_in_page=len(evidence), evidence=evidence, next_cursor=next_cursor,
        scope="this_agent_accepted_inputs", counting="one_per_accepted_chat_turn_or_worker_attempt",
        max_inputs_per_page=MAX_USAGE_INPUTS, max_streams_per_page=MAX_USAGE_STREAMS,
        history_complete=next_cursor is None,
        caveat="Counts retained accepted snapshots, not inference success or model attention. "
               "Continue all pages for coverage. Refresh to include new inputs in earlier streams.")
