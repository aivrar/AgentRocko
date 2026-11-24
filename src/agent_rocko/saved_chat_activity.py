"""Bounded, read-only projection of a chat turn's durable execution receipts.

Progress callbacks are not a journal. This view reports recorded facts and never
infers a successful effect from a preparation record or an assistant response.
"""

from __future__ import annotations

import json
import math

from .execution_archive_sources import (
    ExecutionArchiveIntegrityError, ExecutionReadBudget, ExecutionSourceReader,
)
from .operation_debug_log import activity_detail


SAVED_ACTIVITY_PAGE_SIZE = 16
_MODEL_STATES = {
    "mediated_model_turn.model_prepared": ("accepted", "Model request prepared"),
    "mediated_model_turn.model_observed": ("completed", "Model response recorded"),
    "mediated_model_turn.model_failed": ("failed", "Model request failed"),
}
_TOOL_STATES = {
    "mediated_tool.prepared": ("accepted", "Tool prepared"),
    "mediated_tool.succeeded": ("completed", "Tool succeeded"),
    "mediated_tool.failed": ("failed", "Tool failed"),
    "mediated_tool.indeterminate": ("unconfirmed", "Tool outcome unconfirmed"),
}
# L3: a reply refused for size ({"ok": false, "status": 413, code tool.response_too_large}) is saved as the call's
# result under mediated_tool.succeeded (its receipt and replay stay as they are). That refusal is a short answer, so
# only a result this small is read to tell it apart; a bigger one keeps the plain label.
_REFUSED_MAX_BYTES = 4096
_REFUSED_LABEL = "Tool reply too large, not delivered"


def _reply_refused(artifacts, record) -> bool:
    artifact = record.artifact
    if artifact is None or artifact.size_bytes > _REFUSED_MAX_BYTES:
        return False
    try:
        value = json.loads(artifacts.read(artifact))
    except Exception:
        return False  # An unreadable result says nothing more than the receipt does.
    if not isinstance(value, dict):
        return False  # Any other shape ([], a string, a number) is not the refusal.
    error = value.get("error")
    return (value.get("ok") is False and isinstance(error, dict)
            and error.get("code") == "tool.response_too_large")


def saved_chat_summary(turn):
    """Label final-call metrics without weakening generic credential redaction."""
    result = turn["result"]
    if result is not None:
        result = dict(result)
        first_output = result.pop("time_to_first_token_ms")
        if first_output is not None and (
            type(first_output) not in (int, float)
            or not math.isfinite(first_output) or first_output < 0
        ):
            raise ValueError("First-output timing must be a finite nonnegative metric")
        # This value comes from the validated model result, not arbitrary tool
        # arguments. Keep the general token/credential scrubber unchanged.
        result["first_output_ms"] = first_output
    return activity_detail({
        "status": turn["status"], "metrics_scope": "final_model_response",
        "result": result, "pause": turn["pause"], "failure": turn["failure"],
    })


def read_saved_chat_activity(*, events, artifacts, stream_id, operation_id,
                             workload_id, graph_id, capsule_id, request_id,
                             after_sequence=0):
    if type(after_sequence) is not int or after_sequence < 0:
        raise ValueError("after_sequence must be a nonnegative integer")
    reader = ExecutionSourceReader(events, artifacts, ExecutionReadBudget())
    reader.budget.reserve_events(SAVED_ACTIVITY_PAGE_SIZE)
    page = events.read_stream_page(
        stream_id, after_sequence=after_sequence, limit=SAVED_ACTIVITY_PAGE_SIZE,
    )
    if not page.stream_sequence:
        return {"entries": [], "after_sequence": 0, "next_sequence": 0,
                "has_more": False, "stream_sequence": 0}
    # Per-request caches only; bounded source verification, no graph replay,
    # history indexing, scheduler admission, model dispatch or body downloads
    # (apart from a small succeeded result, read only to tell a size refusal).
    reader.budget.charge_events(page.events)
    creation, graph = reader.operation_graph(stream_id)
    if (creation.operation_id != operation_id
            or creation.payload["owner_capsule_id"] != capsule_id
            or graph.graph_id != graph_id or len(graph.items) != 1):
        raise ExecutionArchiveIntegrityError("Saved activity ownership failed verification")
    work = graph.items[0].request
    if (work.request_id != f"resource/chat/{request_id}"
            or work.operation_id != operation_id or work.workload_id != workload_id
            or work.owner_instance_id != capsule_id):
        raise ExecutionArchiveIntegrityError("Saved activity request failed verification")
    entries = []
    for event in page.events:
        kind = event.event_type
        if kind in _TOOL_STATES:
            record = reader.resolve(stream_id, event.sequence)
            if (record.metadata["capsule_id"] != capsule_id
                    or record.metadata["workload_id"] != workload_id):
                raise ExecutionArchiveIntegrityError("Saved tool ownership failed verification")
            status, label = _TOOL_STATES[kind]
            if kind == "mediated_tool.succeeded" and _reply_refused(artifacts, record):
                label = _REFUSED_LABEL
            if record.metadata["tool_id"] is None:
                label = "Tool input rejected"
            else:
                label += ": " + record.metadata["tool_id"]
            activity_kind = "tool"
        elif kind in _MODEL_STATES:
            status, label = _MODEL_STATES[kind]
            activity_kind = "model"
        else:
            continue
        entries.append({
            "sequence": event.sequence, "event_type": kind,
            "occurred_at_ns": event.occurred_at_ns, "event_hash": event.event_hash,
            "kind": activity_kind, "status": status, "label": label,
            "detail": activity_detail(dict(event.payload)),
        })
    return {"entries": entries, "after_sequence": after_sequence,
            "next_sequence": page.next_sequence, "has_more": page.has_more,
            "stream_sequence": page.stream_sequence}
