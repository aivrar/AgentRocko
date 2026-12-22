"""Explicit policy review and atomic archival; immutable history is retained."""
from datetime import datetime, timezone
from contextlib import nullcontext

from .capsule_memory import (MemoryConflict, _id, _integer, _encoded, _digest,
                             _text, _REVISION_COLUMNS, MAX_REVISIONS)

MAX_CLEANUP_NOTES = 32


def cleanup_policy(value):
    if not isinstance(value, dict):
        raise ValueError("Cleanup policy must be an object")
    attention = value.get("attention")
    required = {"expired": {"attention", "attention_at_ms"},
                "invalidated": {"attention"},
                "low_confidence": {"attention", "max_confidence"}}.get(attention)
    if required is None or set(value) != required:
        raise ValueError("Choose expired with an exact cutoff, invalidated, or low_confidence with a maximum")
    if attention == "expired":
        _integer(value["attention_at_ms"], "attention_at_ms", 0, 253402300799999)
    if attention == "low_confidence":
        confidence = value["max_confidence"]
        if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
            raise ValueError("max_confidence must be a finite number from 0 to 1")
    return dict(value)


def cleanup_preview(*, store, capsule_id, policy, check, after_id=""):
    policy = cleanup_policy(policy)
    page = store.search(capsule_id=capsule_id, **policy, after_id=after_id,
                        limit=MAX_CLEANUP_NOTES, check=check)
    candidates = [row for row in page["hits"] if not row.get("attributes", {}).get("read_only", False)]
    return dict(schema_version=1, instruction_authority=False, capsule_id=capsule_id,
        policy=policy, candidates=[{key: row[key] for key in ("memory_id", "revision", "sha256", "title")}
                                  for row in candidates],
        locked_in_page=len(page["hits"]) - len(candidates), next_after_id=page["next_after_id"],
        capacity=page["capacity"], automatic_deletion=False,
        note="Preview only. Archive these exact revisions with this policy and a new command ID. "
             "Locked notes are excluded. All revisions remain readable; archival consumes storage.")


def cleanup_archive(*, store, capsule_id, policy, selections, command_id, actor, check, _connection=None):
    capsule_id = _id(capsule_id, "capsule_id")
    command_id = _id(command_id, "command_id")
    actor = _text(actor, "actor", 256)
    policy = cleanup_policy(policy)
    if not isinstance(selections, (list, tuple)) or not 1 <= len(selections) <= MAX_CLEANUP_NOTES:
        raise ValueError("Select between 1 and 32 inspected memory revisions")
    normalized = []
    for row in selections:
        if not isinstance(row, dict) or set(row) != {"memory_id", "revision", "sha256"}:
            raise ValueError("Each cleanup selection needs an exact memory_id, revision and sha256")
        identity = _id(row["memory_id"], "memory_id")
        revision = _integer(row["revision"], "revision", 1, MAX_REVISIONS)
        digest = row["sha256"]
        if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError("Invalid cleanup revision digest")
        normalized.append(dict(memory_id=identity, revision=revision, sha256=digest))
    if len({row["memory_id"] for row in normalized}) != len(normalized):
        raise ValueError("A cleanup batch cannot repeat a note")
    request_hash = _digest(_encoded(dict(capsule_id=capsule_id, policy=policy, selections=normalized, actor=actor)))
    prefix = "memory-cleanup/" + _digest(command_id.encode("utf-8")) + "/"
    check()
    owns_transaction = _connection is None
    with (store._connect(capsule_id=capsule_id, create=True) if owns_transaction else nullcontext(_connection)) as connection:
        if owns_transaction:
            connection.execute("BEGIN IMMEDIATE")
        elif not connection.in_transaction:
            raise ValueError("Cleanup requires an active caller-owned transaction")
        try:
            first = connection.execute(f"SELECT {_REVISION_COLUMNS} FROM revisions WHERE command_id=?", (prefix + "0",)).fetchone()
            replayed = first is not None
            if replayed and first["request_sha256"] != request_hash:
                raise MemoryConflict("Cleanup command ID was reused with different content")
            results = []
            for index, selected in enumerate(normalized):
                check()
                identity = selected["memory_id"]
                if replayed:
                    row = connection.execute(f"SELECT {_REVISION_COLUMNS} FROM revisions WHERE command_id=?", (prefix + str(index),)).fetchone()
                    if row is None or row["request_sha256"] != request_hash:
                        raise ValueError("Cleanup receipt is incomplete or invalid")
                    document = store._document(row)
                    if (document["capsule_id"] != capsule_id or document["memory_id"] != identity
                            or document["revision"] != selected["revision"] + 1 or document["archived"] is not True):
                        raise ValueError("Cleanup receipt differs from its selected revision")
                else:
                    current = store._current_record(connection, capsule_id=capsule_id, memory_id=identity)
                    if current["revision"] != selected["revision"] or current["sha256"] != selected["sha256"] or current["archived"]:
                        raise MemoryConflict("A selected note changed; preview cleanup again")
                    attributes = current.get("attributes", {})
                    if attributes.get("read_only", False):
                        raise PermissionError("A selected memory is locked")
                    attention = policy["attention"]
                    if attention == "invalidated":
                        matches = attributes.get("invalidated", False)
                    elif attention == "expired":
                        matches = attributes.get("valid_to_ms") is not None and attributes["valid_to_ms"] <= policy["attention_at_ms"]
                    else:
                        matches = attributes.get("confidence") is not None and attributes["confidence"] <= policy["max_confidence"]
                    if not matches:
                        raise MemoryConflict("A selected note does not match the cleanup policy")
                    document = {key: value for key, value in current.items() if key not in {"sha256", "instruction_authority"}}
                    document.update(archived=True, revision=selected["revision"] + 1, actor=actor,
                                    updated_at=datetime.now(timezone.utc).isoformat())
                    digest = store._append_revision(connection, document, prefix + str(index), request_hash, is_new=False)
                    document.update(sha256=digest)
                results.append({key: document[key] for key in ("memory_id", "revision", "sha256", "archived")})
            check()
            if owns_transaction:
                connection.commit()
            return dict(schema_version=1, instruction_authority=False, capsule_id=capsule_id,
                        policy=policy, records=results, replayed=replayed, automatic_deletion=False)
        except BaseException:
            if owns_transaction:
                connection.rollback()
            raise
