"""Bounded global discovery; durable creation order and live ownership stay distinct."""

import hashlib
import json
import re

from .harness_artifacts import ImmutableHarnessArtifact
from .log_failure_note import note_failure
from .orchestration_workflow import _bounded_id
from .orchestration_workflow_journal import MAX_WORKFLOW_EVENTS

_NEWEST_CURSOR = re.compile(r"n1:([1-9][0-9]{0,18}):([A-Za-z0-9][A-Za-z0-9._:/-]{0,191})\Z")


def _identity(runtime, stream_id, expected_time=None):
    """Verify immutable identity and a terminal observation without round artifacts."""
    page = runtime.store.read_stream_page(stream_id, limit=1)
    if len(page.events) != 1 or not 1 <= page.stream_sequence <= MAX_WORKFLOW_EVENTS:
        raise ValueError("workflow creation is missing or journal exceeds its bound")
    first = page.events[0]
    if first.sequence != 1 or first.event_type != "workflow.created":
        raise ValueError("workflow creation event differs")
    if expected_time is not None and first.occurred_at_ns != expected_time:
        raise ValueError("workflow creation index differs from verified event")
    payload = first.payload
    artifact = ImmutableHarnessArtifact(**dict(payload["artifact"]))
    if artifact.size_bytes > 256 * 1024:
        raise ValueError("workflow configuration exceeds its bound")
    raw = runtime.controller.fabric.artifact_store.read(artifact)
    if len(raw) > 256 * 1024 or hashlib.sha256(raw).hexdigest() != payload["fingerprint"]:
        raise ValueError("workflow configuration fingerprint differs")
    config = json.loads(raw)
    canonical = json.dumps(config, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False, allow_nan=False).encode("utf-8")
    if not isinstance(config, dict) or raw != canonical:
        raise ValueError("workflow configuration is not canonical")
    workflow_id = _bounded_id(config["workflow_id"])
    journal = runtime.controller._journal(workflow_id)
    journal._config(config)
    if journal.stream_id != stream_id or journal.operation_id != first.operation_id:
        raise ValueError("workflow creation identity differs")
    owner = config.get("owner_capsule_id")
    if not isinstance(owner, str) or not 1 <= len(owner) <= 256:
        raise ValueError("workflow owner is invalid")
    terminal = None
    if page.stream_sequence > 1:
        tail = runtime.store.read_stream_page(
            stream_id, after_sequence=page.stream_sequence - 1, limit=1)
        if len(tail.events) != 1:
            raise ValueError("workflow tail is missing")
        last = tail.events[0]
        if last.event_type == "workflow.finished":
            if set(last.payload) != {"status", "reason"}:
                raise ValueError("workflow finish event differs")
            journal._result(last.payload["status"], last.payload["reason"])
            terminal = last.payload["status"]
        elif last.event_type == "workflow.control" and last.payload == {"desired_control": "cancelled"}:
            terminal = "cancelled"
    return {"workflow_id": workflow_id, "owner_capsule_id": owner,
            "created_at_ms": first.occurred_at_ns // 1_000_000,
            "terminal_status": terminal}


def workflow_directory_page(runtime, *, principal_id, mode="newest", cursor=None, limit=16):
    if mode not in {"newest", "active"} or type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError("workflow directory mode or limit is invalid")
    if cursor is not None and (not isinstance(cursor, str) or len(cursor) > 256):
        raise ValueError("workflow directory cursor is invalid")
    available = True
    if mode == "newest":
        before = None
        if cursor is not None:
            match = _NEWEST_CURSOR.fullmatch(cursor)
            if match is None:
                raise ValueError("workflow creation cursor is invalid")
            before = (int(match[1]), match[2])
        found = runtime.store.enumerate_workflow_creations(
            session=runtime.controller.session, before=before, limit=limit + 1)
        entries = [(descriptor.stream_id, stamp, None) for descriptor, stamp in found[:limit]]
        has_more = len(found) > limit
        next_cursor = f"n1:{entries[-1][1]}:{entries[-1][0]}" if has_more else None
    else:
        after = None
        if cursor is not None:
            if not cursor.startswith("a1:"):
                raise ValueError("active workflow cursor is invalid")
            after = _bounded_id(cursor[3:])
        available, owned = runtime.owned_workflows()
        # Unavailable runtime observations must not claim that no work exists.
        ids = sorted(key for key in owned if after is None or key > after) if available else []
        chosen = ids[:limit]
        entries = [(runtime.controller._journal(key).stream_id, None, owned[key]) for key in chosen]
        has_more = len(ids) > limit
        next_cursor = "a1:" + chosen[-1] if has_more else None
    rows, failed = [], 0
    fabric = runtime.controller.fabric
    permissions = {}
    for stream_id, stamp, activity in entries:
        try:
            row = _identity(runtime, stream_id, stamp)
            owner = row["owner_capsule_id"]
            if owner not in permissions:
                try:
                    summary = fabric.capsule_permission_allowed(
                        principal_id=principal_id, capsule_id=owner, permission="receive_summary")
                    content = summary and fabric.capsule_permission_allowed(
                        principal_id=principal_id, capsule_id=owner, permission="read_content")
                    permissions[owner] = (summary, content)
                except KeyError:
                    permissions[owner] = (False, False)
            summary, content = permissions[owner]
            if summary:
                rows.append({**row, "activity": activity, "can_open": content})
        except Exception as noted:
            note_failure("workflow.directory_row_unreadable",
                         "One workflow could not be read for the page list; it is left out and the list is marked incomplete.",
                         component="workflow_directory", error=noted, code="directory_row_unreadable",
                         correlation={"stream_id": stream_id})
            failed += 1
    return {"schema_version": 1, "mode": mode, "available": available,
            "workflows": rows, "next_cursor": next_cursor, "has_more": has_more,
            "scanned_count": len(entries), "failed_count": failed, "incomplete": failed > 0}
