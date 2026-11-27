"""Recoverable tool evidence for a chat projection. Checkpoints only see conversation text."""
from dataclasses import replace
from functools import lru_cache, partial
import json

from .chat_history_budget import checkpoint_bytes
from .execution_archive_sources import ExecutionArchiveBudgetExhausted, ExecutionArchiveIntegrityError, ExecutionSourceReader
from .harness_context import _message_bytes
from .harness_event_store import HarnessEventStoreIntegrityError
from .mediated_tool_registry import provider_tool_name
from .model_provider import MAX_MODEL_MESSAGE_CHARS
from .operation_debug_log import bounded_tool_arguments


def _unprepared_call(fabric, terminal, hashes, completed):
    # Rejected inputs have no prepared invocation. The runner keeps the observed
    # batch and its terminal receipts in provider order, including reader siblings.
    from .mediated_model_tools import read_observed_result
    store = fabric.event_store
    stream = terminal.stream_id
    before = store.read_stream_events_by_type(stream, "mediated_model_turn.model_observed",
                                               before_sequence=terminal.sequence, newest=True, limit=1)
    after = store.read_stream_events_by_type(stream, "mediated_model_turn.model_observed",
                                              after_sequence=terminal.sequence, limit=1)
    if not before or before[0].correlation_id != completed.correlation_id:
        raise ExecutionArchiveIntegrityError("Rejected call lacks its provider observation")
    event = before[0]
    batch = [t for t in store.read_stream_events_of_types(stream,
        ("mediated_tool.succeeded", "mediated_tool.failed", "mediated_tool.indeterminate"),
        after_sequence=event.sequence, before_sequence=after[0].sequence if after else completed.sequence)
        if t.event_hash in hashes]
    result = read_observed_result(event, fabric, chat_reply=True)
    # Use the same recorded object/array decodes and first-occurrence order as dispatch.
    decoded = store.read_stream_events_by_type(stream, "mediated_model_turn.arguments_decoded",
                                               after_sequence=event.sequence, limit=1)
    fields = {}
    if decoded and decoded[0].sequence < terminal.sequence and decoded[0].payload["turn"] == event.payload["turn"]:
        fields = {row["call_id"]: row["arguments"] for row in decoded[0].payload["decoded"]}
    unique = {}
    for call in result.tool_calls:
        args = call.as_dict()["arguments"]
        for key in fields.get(call.call_id, ()):
            args[key] = json.loads(args[key])
        key = (call.name, json.dumps(args, sort_keys=True))
        unique.setdefault(key, (call.name, args))
    if len(unique) != len(batch):
        raise ExecutionArchiveIntegrityError("Rejected call differs from its observed batch")
    name, arguments = tuple(unique.values())[batch.index(terminal)]
    return name, bounded_tool_arguments(arguments)


class ChatReferenceCache:
    """Per installation, cache verified metadata only. Authority is checked on every new projection."""
    def __init__(self, fabric):
        self.plan = lru_cache(maxsize=256)(partial(_turn_plan, fabric))
        self.reference = lru_cache(maxsize=1024)(partial(_reference, fabric))

    def lines(self, capsule_id, event, structured):
        plan = self.plan(capsule_id, event.correlation_id, event.event_hash)
        if plan:
            stream, op, work, completed, hashes = plan
            for digest in hashes:
                yield self.reference(capsule_id, stream, op, work, completed, hashes, digest, structured)


def _turn_plan(fabric, capsule_id, request_id, answer_hash):
    from .mediated_model_tools import read_chat_outcome
    op, work, _ = fabric._chat_tool_operation_ids(capsule_id, request_id)
    stream = fabric._operation_authority(op).stream_id
    store = fabric.event_store
    completed = store.read_stream_events_by_type(stream, "mediated_model_turn.completed", limit=2)
    if not completed:
        return ()
    if len(completed) != 1 or completed[0].correlation_id != "model-tools/" + request_id:
        raise ExecutionArchiveIntegrityError("Earlier tool run differs from its chat request")
    if not store.count_stream_events_of_types(stream,
            ("mediated_tool.succeeded", "mediated_tool.failed", "mediated_tool.indeterminate"),
            through_sequence=completed[0].sequence):
        return ()
    terminal = completed[0]
    if "inline_outcome" in terminal.payload:
        # The journal fallback already names the receipts in the verified completion.
        # Resolve each hash under its own authority only when its line is requested.
        inline = terminal.payload["inline_outcome"]
        run_id = inline["run_id"]
        hashes = tuple(digest for digest, _ in inline["receipt_hashes"])
    else:
        outcome = read_chat_outcome(terminal, fabric.artifact_store, store)
        run_id = outcome.run_id
        hashes = tuple(r.terminal_event_hash for r in outcome.tool_receipts)
    if run_id != request_id:
        raise ExecutionArchiveIntegrityError("Earlier tool outcome differs from its request")
    # Only receipts the runner returned to this conversation qualify. The operation can
    # also contain internal tool executions whose output the model never received.
    return stream, op, work, (terminal.sequence, terminal.event_hash), hashes


def _reference(fabric, capsule_id, stream, op, work, completion, hashes, digest, structured):
    store = fabric.event_store
    terminal = store.read_event_by_hash(stream, digest)
    if (terminal is None or terminal.sequence >= completion[0] or terminal.payload.get("workload_id") != work
            or terminal.event_type not in ("mediated_tool.succeeded", "mediated_tool.failed", "mediated_tool.indeterminate")):
        raise ExecutionArchiveIntegrityError("Earlier tool result is missing its terminal receipt")
    reader = ExecutionSourceReader(store, fabric.artifact_store)
    record = reader.resolve(stream, terminal.sequence)
    meta = record.metadata
    if meta["operation_id"] != op or meta["capsule_id"] != capsule_id or meta["workload_id"] != work:
        raise ExecutionArchiveIntegrityError("Earlier tool result differs from chat ownership")
    if meta["tool_id"] is None:
        completed = store.read_event_by_hash(stream, completion[1])
        name, args = _unprepared_call(fabric, terminal, hashes, completed)
    else:
        name = provider_tool_name(meta["tool_id"], catalog_sha256=terminal.payload["catalog_sha256"])
        prepared = store.read_event_by_hash(stream, meta["prepared_event_hash"]) if meta["prepared_event_hash"] else None
        if prepared is None:  # Declined before preparation.
            group = store.read_correlation(stream, terminal.correlation_id, limit=8)
            prepared = next((e for e in group if e.event_type == "mediated_tool.approval_required"), None)
        if prepared is None:
            raise ExecutionArchiveIntegrityError("Earlier tool result is missing its arguments")
        args = bounded_tool_arguments(prepared.payload["invocation"]["arguments"])
    payload = {"action": "recall_execution", "record_id": meta["record_id"], "stream_id": stream,
               "sequence": terminal.sequence, "offset": 0, "limit": 2048}
    arguments = ({"payload": payload} if structured
                 else {"payload_json": json.dumps(payload, separators=(",", ":"))})
    call = json.dumps(arguments, separators=(",", ":"))
    status = meta["status"]
    if status == "succeeded" and record.artifact:
        # The terminal service result is already bounded by the mediated executor.
        body = json.loads(reader.artifact_bytes(record.artifact))
        if body.get("ok") is False:
            status = "refused" if body.get("status") in (401, 403, 413) else "failed"
    line = (f"Host record for this turn: {name} {args} [{status}, {meta['size_bytes']} bytes]. "
            f"Read saved evidence: application_history_read({call})")

    return line


def canonical_history(messages):
    return tuple(m if m.history_reference_start is None else replace(m,
        content=m.content[:m.history_reference_start], history_reference_start=None) for m in messages)


def project_tool_history(context, events, *, mode, lookup, cap, target, checkpointed=False, frozen=None):
    from .mediated_model_tools import CHAT_HISTORY_MAX_MESSAGES, MediatedModelToolTurnIndeterminate
    counts = {"chat_earlier_tool_results": mode, "tool_references": 0}
    if any(m.history_reference_start is not None for m in context.messages):
        plain = canonical_history(context.messages)
        delta = sum(_message_bytes(m) - _message_bytes(p) for m, p in zip(context.messages, plain))
        context = replace(context, messages=plain, projected_bytes=context.projected_bytes - delta)
    messages = list(context.messages)
    saved = []
    used = 0

    def attach(pos, suffix):
        nonlocal used
        m = messages[pos]
        boundary = m.history_reference_start if m.history_reference_start is not None else len(m.content)
        messages[pos] = replace(m, content=m.content + suffix, history_reference_start=boundary)
        used += _message_bytes(messages[pos]) - _message_bytes(m)
        counts["tool_references"] += 1
        saved.append((pos, suffix))

    if frozen is not None:
        for pos, suffix in frozen:
            attach(pos, suffix)
    elif mode == "references" and lookup and cap and not checkpointed:
        room = checkpoint_bytes(cap, target) - 1 - context.projected_bytes
        slots = CHAT_HISTORY_MAX_MESSAGES - len(messages)
        floor = max((e.sequence for e in events if e.event_type == "context.checkpoint.committed"), default=0)
        selected = set(context.selected_event_ids)
        answers = (e for e in reversed(events) if e.event_type == "chat.assistant.message"
                   and e.sequence > floor and e.event_id in selected)
        positions = (i for i in reversed(range(len(messages))) if messages[i].role == "assistant")
        try:
            for event, pos in zip(answers, positions):
                if used >= room or not slots or messages[pos].content != event.payload["content"]:
                    break
                for line in lookup(event):
                    suffix = "\n" + line
                    size = len(json.dumps(suffix, ensure_ascii=False).encode("utf-8")) - 2
                    if size + used > room or len(messages[pos].content) + len(suffix) > MAX_MODEL_MESSAGE_CHARS:
                        slots = 0
                        break
                    attach(pos, suffix)
                    slots -= 1
                    if not slots or used >= room:
                        break
        except PermissionError:
            return context, {**counts, "tool_references": 0}
        except (ExecutionArchiveBudgetExhausted, HarnessEventStoreIntegrityError, MediatedModelToolTurnIndeterminate,
                OSError, ValueError):
            pass
    if saved:
        counts.update(tool_history_bytes=used, reference_lines=saved)
        context = replace(context, messages=tuple(messages), projected_bytes=context.projected_bytes + used)
    return context, counts
