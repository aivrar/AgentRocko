from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    session_stream_id,
)
from agent_rocko.historical_archive import (
    HISTORICAL_ARCHIVE_SCHEMA_VERSION,
    HistoricalArchiveIndex,
    HistoricalArchiveIntegrityError,
    HistoricalArchiveStaleCursor,
    HistoricalContentPath,
    HistoricalRecallAuthority,
    HistoricalStreamBinding,
    default_chat_history_binding,
)


ROOT = Path(__file__).resolve().parents[2]


def _session(name: str) -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-1", "instance-1", name)


def _append(
    store: HarnessEventStore,
    session: SessionIdentity,
    index: int,
    content: str,
    *,
    event_type: str = "chat.user.message",
    payload: dict | None = None,
):
    return store.append_command(
        command_id=f"command-{session.session_id}-{index}",
        command={"index": index},
        stream_id=session_stream_id(session),
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id=f"correlation-{session.session_id}-{index}",
        events=(
            HarnessEventSpec(
                event_type,
                {"content": content} if payload is None else payload,
                occurred_at_ns=1_000_000_000 + index,
            ),
        ),
    )[0]


def _authority(
    caller_id: str, capsule_id: str, session: SessionIdentity
) -> HistoricalRecallAuthority:
    return HistoricalRecallAuthority(
        caller_id,
        (capsule_id,),
        (session_stream_id(session),),
    )


def test_current_refresh_is_a_read_but_appends_and_corrupt_heads_still_validate(tmp_path):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    session = _session("unchanged")
    _append(store, session, 1, "first unchanged fact")
    archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    binding = default_chat_history_binding(session_stream_id(session), "rocko")
    first = archive.refresh(binding)
    with sqlite3.connect(archive.database_path) as observer:
        version = observer.execute("PRAGMA data_version").fetchone()[0]
        timestamp = observer.execute("SELECT updated_at_ns FROM historical_streams").fetchone()[0]
        again = archive.refresh(binding)
        assert again.generation == first.generation
        assert again.indexed_events == again.indexed_documents == 0
        assert not again.has_more
        assert observer.execute("PRAGMA data_version").fetchone()[0] == version
        assert observer.execute("SELECT updated_at_ns FROM historical_streams").fetchone()[0] == timestamp
        _append(store, session, 2, "second appended fact")
        advanced = archive.refresh(binding)
        assert advanced.indexed_events == advanced.indexed_documents == 1
        assert advanced.generation > first.generation
        assert observer.execute("PRAGMA data_version").fetchone()[0] != version
        observer.execute("UPDATE historical_streams SET indexed_head_hash=?", ("0" * 64,))
        observer.commit()
    with pytest.raises(HistoricalArchiveIntegrityError):
        archive.refresh(binding)


def test_private_capsule_history_never_leaks_and_exact_recall_is_verified(
    tmp_path: Path,
):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    root_session = _session("root")
    child_session = _session("private-child")
    root_event = _append(store, root_session, 1, "orchid public architecture decision")
    _append(store, child_session, 1, "orchid private launch code")
    archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    archive.refresh(
        default_chat_history_binding(session_stream_id(root_session), "rocko")
    )
    archive.refresh(
        default_chat_history_binding(
            session_stream_id(child_session), "private-child"
        )
    )

    root_authority = _authority("root-reader", "rocko", root_session)
    root_page = archive.search("orchid", authority=root_authority)
    assert len(root_page.hits) == 1
    assert root_page.hits[0].capsule_id == "rocko"
    assert "private" not in root_page.hits[0].excerpt

    with pytest.raises(PermissionError):
        archive.recall(
            stream_id=session_stream_id(child_session),
            sequence=1,
            authority=root_authority,
        )

    document = archive.recall(
        stream_id=session_stream_id(root_session),
        sequence=1,
        authority=root_authority,
    )
    assert document.event_hash == root_event.event_hash
    assert document.content == "orchid public architecture decision"
    assert document.receipt_sha256 == root_page.hits[0].receipt_sha256

    restarted = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    assert restarted.search("orchid", authority=root_authority).hits == root_page.hits
    assert restarted.verify() == {
        "ok": True,
        "generation": 2,
        "streams": 2,
        "documents": 2,
    }
    assert restarted.status() == restarted.verify()


def test_incremental_refresh_is_bounded_and_cursors_are_generation_bound(
    tmp_path: Path,
):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    session = _session("root")
    for index in range(1, 4):
        _append(store, session, index, f"durable history item {index}")
    archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    binding = default_chat_history_binding(session_stream_id(session), "rocko")

    first = archive.refresh(binding, max_events=1)
    assert first.indexed_events == 1
    assert first.has_more
    second = archive.refresh(binding, max_events=1)
    assert second.indexed_sequence == 2
    third = archive.refresh(binding, max_events=1)
    assert not third.has_more

    authority = _authority("reader", "rocko", session)
    page = archive.search("durable history", authority=authority, limit=1)
    assert page.next_cursor is not None
    assert archive.search(
        "durable history", authority=authority, limit=1, cursor=page.next_cursor
    ).hits

    _append(store, session, 4, "durable history item 4")
    assert archive.status()["ok"] is True
    assert archive.status()["pending_events"] == 1
    assert archive.status()["stale"] is True
    archive.refresh(binding)
    assert archive.status()["documents"] == 4
    with pytest.raises(HistoricalArchiveStaleCursor):
        archive.search(
            "durable history",
            authority=authority,
            limit=1,
            cursor=page.next_cursor,
        )


def test_explicit_content_paths_do_not_index_undeclared_payload_fields(
    tmp_path: Path,
):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    session = _session("root")
    _append(
        store,
        session,
        1,
        "ignored",
        event_type="operation.inspection.completed",
        payload={
            "result": {"lines": ["bounded alpha", "bounded beta"]},
            "undeclared": "must-not-be-searchable",
        },
    )
    binding = HistoricalStreamBinding(
        HISTORICAL_ARCHIVE_SCHEMA_VERSION,
        session_stream_id(session),
        "rocko",
        (
            HistoricalContentPath(
                "operation.inspection.completed", ("result", "lines")
            ),
        ),
    )
    archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    archive.refresh(binding)
    authority = _authority("reader", "rocko", session)
    assert archive.search("bounded alpha", authority=authority).hits
    assert archive.search("must-not-be-searchable", authority=authority).hits == ()
    assert archive.search('bounded") OR *', authority=authority).hits == ()


def test_status_accepts_partial_index_but_rejects_changed_index_boundary(tmp_path: Path):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    session = _session("root")
    for index in range(1, 4):
        _append(store, session, index, f"retained message {index}")
    archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    binding = default_chat_history_binding(session_stream_id(session), "rocko")
    archive.refresh(binding, max_events=1)
    assert archive.status()["pending_events"] == 2
    with sqlite3.connect(archive.database_path) as connection:
        connection.execute("UPDATE historical_streams SET indexed_head_hash=?", ("0" * 64,))
    with pytest.raises(HistoricalArchiveIntegrityError):
        archive.status()


def test_projection_and_canonical_tampering_fail_closed(tmp_path: Path):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    session = _session("root")
    _append(store, session, 1, "canonical historical evidence")
    archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    archive.refresh(
        default_chat_history_binding(session_stream_id(session), "rocko")
    )
    authority = _authority("reader", "rocko", session)

    connection = sqlite3.connect(archive.database_path)
    connection.execute(
        "UPDATE historical_documents SET content=?", ("altered projection",)
    )
    connection.commit()
    connection.close()
    with pytest.raises(HistoricalArchiveIntegrityError, match="does not match"):
        archive.recall(
            stream_id=session_stream_id(session), sequence=1, authority=authority
        )

    clean_archive = HistoricalArchiveIndex(store, tmp_path / "clean-history.sqlite3")
    clean_archive.refresh(
        default_chat_history_binding(session_stream_id(session), "rocko")
    )
    connection = sqlite3.connect(store.database_path)
    connection.execute(
        "UPDATE harness_events SET payload_json=?",
        (b'{"content":"tampered canonical history"}',),
    )
    connection.commit()
    connection.close()
    with pytest.raises(Exception, match="payload hash mismatch"):
        clean_archive.verify()


def test_history_contract_validates_binding_search_page_and_exact_document(
    tmp_path: Path,
):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    session = _session("root")
    _append(store, session, 1, "schema historical evidence")
    binding = default_chat_history_binding(session_stream_id(session), "rocko")
    archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    archive.refresh(binding)
    authority = _authority("reader", "rocko", session)
    page = archive.search("schema", authority=authority)
    document = archive.recall(
        stream_id=session_stream_id(session), sequence=1, authority=authority
    )
    schema = json.loads(
        (ROOT / "contracts/product/historical-archive.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate(binding.as_dict())
    validator.validate(page.as_dict())
    validator.validate(document.as_dict())


def test_open_history_index_rolls_back_sidecars_and_notifies_only_after_open(tmp_path: Path, monkeypatch):
    from agent_rocko.history_index_recovery import open_history_index

    db = tmp_path / "idx.sqlite3"
    wal = tmp_path / "idx.sqlite3-wal"
    db.write_bytes(b"corrupt")
    wal.write_bytes(b"wal-data")
    notified = []

    def make_corrupt():
        err = sqlite3.DatabaseError("file is not a database")
        err.sqlite_errorcode = sqlite3.SQLITE_NOTADB
        return err

    orig_rename = Path.rename

    def fail_db_rename(self, target):
        if self == db:
            raise OSError("simulated rename failure")
        return orig_rename(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", fail_db_rename)
        with pytest.raises(OSError, match="simulated rename failure"):
            open_history_index(db, lambda: (_ for _ in ()).throw(make_corrupt()), notified.append)
    assert db.exists() and wal.exists() and wal.read_bytes() == b"wal-data"
    assert notified == []

    calls = {"n": 0}

    def fail_replacement_open():
        calls["n"] += 1
        if calls["n"] <= 2:
            raise make_corrupt()
        raise RuntimeError("replacement init failed")

    with pytest.raises(RuntimeError, match="replacement init failed"):
        open_history_index(db, fail_replacement_open, notified.append)
    assert notified == []
