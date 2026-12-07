"""Wave 5 track A: start-up database, observability, log index, harness event store and
product state performance remediation."""
from __future__ import annotations

from array import array
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
import gzip
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import harness_event_store as hes, log_index as li
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_contracts import (
    AdmissionClass,
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    HarnessEventStoreError,
    HarnessStreamReadCancelled,
    operation_stream_id,
    session_stream_id,
)
from agent_rocko.log_index import LogIndex
from agent_rocko.observability import (
    APPLICATION_AUDIT_COLLECTOR_ID,
    ObservabilityAuthority,
    ObservabilityConflict,
    OperationLogSinkQueue,
    open_observability_authority,
    product_observability_collectors,
    record_product_observability_collector_states,
    register_product_observability_collectors,
)
import agent_rocko.observability as observability
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import (
    ProductOperationProjectionDirectory,
    restore_durable_graph_projection_sources,
)
import agent_rocko.product_operation_contracts as contracts
from agent_rocko.product_operation_identity import (
    ProductOperationIdentityClaim,
    ProductOperationIdentityRegistry,
)
import agent_rocko.product_operation_identity as identity_module
from agent_rocko.product_state import (
    ProductArtifactStoreStateProvider,
    ProductOperationDirectoryStateProvider,
    ProductStateProjection,
    ProductStateReadRequest,
)
from agent_rocko.resource_contracts import ResourceVector
from agent_rocko.telemetry_writer import TelemetryWriter
from tests.foundation.test_observability import _event
from tests.foundation.test_observability_atomic_audit import _audit


# ============================================================================
# observability and telemetry writer
# ============================================================================


def _traced(authority, statements):
    """Route the authority's connections through a statement recorder."""
    original = authority._connection

    @contextmanager
    def traced():
        with original() as connection:
            connection.set_trace_callback(statements.append)
            yield connection

    authority._connection = traced
    return original


@contextmanager
def _all_statements(monkeypatch):
    """Record every statement of every sqlite3 connection opened meanwhile."""
    statements = []
    connect = sqlite3.connect

    def traced(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", traced)
        yield statements


def _saved_store(tmp_path, **options):
    authority = ObservabilityAuthority(tmp_path / "telemetry.sqlite3", **options)
    register_product_observability_collectors(
        authority, host_resources_available=False, global_broker_available=False
    )
    authority.append(_event("saved-1", "saved-1"))
    authority.close()
    return authority.database_path


def _copies(monkeypatch):
    copies = []
    original = observability.shutil.copyfile

    def copyfile(source, target, *args, **kwargs):
        copies.append(Path(source).name)
        return original(source, target, *args, **kwargs)

    monkeypatch.setattr(observability.shutil, "copyfile", copyfile)
    return copies


# -- 1a: clean PERSIST journals are not hot -------------------------------------


@pytest.mark.parametrize("journal", ["zero_bytes", "zeroed_header", "zeroed_header_with_stale_body"])
def test_w5_obs_clean_journal_skips_copy_and_quick_check(tmp_path, monkeypatch, journal):
    path = _saved_store(tmp_path)
    journal_path = Path(f"{path}-journal")
    assert journal_path.exists()
    if journal == "zero_bytes":
        journal_path.write_bytes(b"")
    elif journal == "zeroed_header":
        journal_path.write_bytes(bytes(28))
    else:
        journal_path.write_bytes(bytes(28) + b"\x07" * 4096)
    copies = _copies(monkeypatch)
    with _all_statements(monkeypatch) as statements:
        reopened = ObservabilityAuthority(path)
    assert copies == []
    assert not any("quick_check" in sql for sql in statements)
    assert [event["event_id"] for event in reopened.query()["events"]] == ["saved-1"]


def test_w5_obs_small_nonzero_journal_counts_as_hot(tmp_path, monkeypatch):
    path = _saved_store(tmp_path)
    Path(f"{path}-journal").write_bytes(b"\x00\x00\x01")
    copies = _copies(monkeypatch)
    with _all_statements(monkeypatch) as statements:
        ObservabilityAuthority(path)
    assert copies[0] == path.name and f"{path.name}-journal" in copies
    assert any("quick_check(1)" in sql for sql in statements)


def test_w5_obs_genuine_hot_journal_is_recovered_on_a_copy_with_quick_check(tmp_path, monkeypatch):
    path = _saved_store(tmp_path)
    program = """
import os, sys
from contextlib import contextmanager
sys.path.insert(0, sys.argv[1])
from agent_rocko.observability import ObservabilityAuthority
from agent_rocko.observability import ObservabilityEvent
authority = ObservabilityAuthority(sys.argv[2])
original = authority._connection
@contextmanager
def interrupted():
    with original() as db:
        db.execute('PRAGMA main.cache_size=1')
        db.execute('PRAGMA main.cache_spill=1')
        db.set_trace_callback(lambda sql: os._exit(23) if sql == 'COMMIT' else None)
        yield db
authority._connection = interrupted
with authority.write_batch():
    for index in range(40):
        authority.append(ObservabilityEvent(
            schema_version=1, event_id=f'crash-{index}', occurred_at_ns=10, observed_at_ns=10,
            domain='metering', event_type='model.usage', source_id='test-collector',
            source_cursor=f'crash-{index}', identities={'request_id': 'r'}, dimensions={},
            measures={}, outcome='completed', confidence='verified',
            redaction_policy='agent-rocko.content-free-observability/1'))
raise SystemExit('did not reach the commit')
"""
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-c", program,
         str(Path(observability.__file__).resolve().parents[1]), str(path)],
        capture_output=True, text=True, timeout=60,
    )
    assert child.returncode == 23, child.stderr
    with open(f"{path}-journal", "rb") as handle:
        assert any(handle.read(28)), "the fixture must leave a hot journal"
    copies = _copies(monkeypatch)
    with _all_statements(monkeypatch) as statements:
        recovered = ObservabilityAuthority(path)
    assert copies[0] == path.name and f"{path.name}-journal" in copies
    assert any("quick_check(1)" in sql for sql in statements)
    # The uncommitted batch was rolled back; the committed event survives.
    assert [event["event_id"] for event in recovered.query()["events"]] == ["saved-1"]


# -- 1b: start-up writes ----------------------------------------------------------


def test_w5_obs_verified_store_opens_without_schema_or_registration_writes(tmp_path, monkeypatch):
    path = tmp_path / "telemetry.sqlite3"
    collectors = product_observability_collectors()
    with _all_statements(monkeypatch) as statements:
        first = open_observability_authority(path, collectors=collectors)
    assert first is not None
    # A new store: one schema transaction and one transaction for all eight collectors.
    assert statements.count("BEGIN IMMEDIATE") == 2
    assert sum(sql.startswith("INSERT INTO observability_collectors") for sql in statements) == 8
    first.close()
    with _all_statements(monkeypatch) as statements:
        second = open_observability_authority(path, collectors=collectors)
    assert second is not None
    assert "BEGIN IMMEDIATE" not in statements
    assert not any(sql.lstrip().upper().startswith(("CREATE", "INSERT", "UPDATE", "PRAGMA USER_VERSION="))
                   for sql in statements)
    assert {row["collector_id"] for row in second.collectors()} == {
        item.collector_id for item in collectors}


def test_w5_obs_incomplete_saved_schema_still_runs_initialization(tmp_path, monkeypatch):
    path = _saved_store(tmp_path)
    with sqlite3.connect(path) as db:
        db.execute("DROP INDEX observability_events_domain")
    with _all_statements(monkeypatch) as statements:
        reopened = ObservabilityAuthority(path)
    assert "BEGIN IMMEDIATE" in statements
    with reopened._connection() as db:
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
    assert "observability_events_domain" in names


def test_w5_obs_collector_states_commit_once(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "telemetry.sqlite3")
    authority.register_collectors(product_observability_collectors())
    statements = []
    _traced(authority, statements)
    record_product_observability_collector_states(
        authority, host_resources_available=True, global_broker_available=False, observed_at_ns=100
    )
    assert statements.count("COMMIT") == 1
    assert statements.count("BEGIN IMMEDIATE") == 1
    assert sum(sql.startswith("UPDATE observability_collectors") for sql in statements) == 8
    states = {row["collector_id"]: row["state"] for row in authority.collectors(now_ns=100)}
    assert states["global-resource-broker"] == "unavailable"
    assert states["host-resource-counters"] == "healthy"


def test_w5_obs_collector_runs_roll_back_together(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "telemetry.sqlite3")
    authority.register_collectors(product_observability_collectors())
    with pytest.raises(KeyError):
        authority.record_collector_runs([
            {"collector_id": "training-run-events", "state": "failed", "freshness": "unknown",
             "completeness": "partial", "accepted_events": 0},
            {"collector_id": "not-registered", "state": "healthy", "freshness": "fresh",
             "completeness": "complete", "accepted_events": 0},
        ])
    states = {row["collector_id"]: row["state"] for row in authority.collectors()}
    assert states["training-run-events"] == "never_collected"


# -- 1c: reused writer ---------------------------------------------------------------


def _counting(authority):
    opened = []
    original = authority._connection

    def counting():
        opened.append(True)
        return original()

    authority._connection = counting
    return opened


def test_w5_obs_writer_is_reused_closed_and_reopened(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "telemetry.sqlite3", keep_writer_open=True)
    opened = _counting(authority)
    one = _event("one", "one")
    first = authority.append(one)
    authority.append(_event("two", "two"))
    with authority.write_batch():
        authority.append(_event("three", "three"))
        authority.append(_event("four", "four"))
    authority.record_collector_runs([])
    assert len(opened) == 1
    assert authority._writer_conn is not None and not authority._writer_conn.in_transaction
    authority.close()
    assert authority._writer_conn is None
    assert authority.append(one) == first
    assert len(opened) == 2
    # A failed write drops the writer; the next one opens a fresh connection.
    with pytest.raises(ObservabilityConflict):
        authority.append(replace(one, outcome="failed"))
    assert authority._writer_conn is None
    authority.append(_event("five", "five"))
    assert len(opened) == 3
    assert len(authority.query()["events"]) == 5
    authority.close()


def test_w5_obs_windows_default_closes_the_writer_after_each_write(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "telemetry.sqlite3", keep_writer_open=False)
    authority.append(_event("one", "one"))
    assert authority._writer_conn is None
    with authority.write_batch():
        authority.append(_event("two", "two"))
        assert authority._writer_conn is not None
    assert authority._writer_conn is None
    assert ObservabilityAuthority.KEEP_WRITER_OPEN is (observability.os.name != "nt")


def test_w5_obs_writer_reopens_when_another_writer_changes_segments(tmp_path):
    path = tmp_path / "events.sqlite3"
    first = ObservabilityAuthority(path, max_events=2, max_segments=4, keep_writer_open=True)
    second = ObservabilityAuthority(path, max_events=2, max_segments=4, keep_writer_open=True)
    sequences = []
    for index in range(7):
        writer = first if index % 2 == 0 else second
        sequences.append(writer.append(_event(f"e{index}", f"c{index}"))["sequence"])
    assert sequences == list(range(1, 8))
    assert first.storage()["segment_count"] == 4
    assert [event["sequence"] for event in second.query()["events"]] == sequences
    first.close()
    second.close()


# -- 1d: duplicate lookup over frozen segments ----------------------------------------


def _frozen_store(path, **options):
    authority = ObservabilityAuthority(path, max_events=2, max_segments=4, keep_writer_open=True, **options)
    results = [authority.append(_event(f"e{index}", f"c{index}")) for index in range(3)]
    assert authority.storage()["segment_count"] == 2  # main is frozen, obs1 is active
    return authority, results


def _main_lookups(statements):
    return [sql for sql in statements
            if sql.startswith("SELECT * FROM main.observability_events WHERE event_id=")]


def test_w5_obs_new_events_skip_frozen_segment_lookup_once_filter_is_built(tmp_path):
    authority, _results = _frozen_store(tmp_path / "events.sqlite3")
    statements = []
    _traced(authority, statements)
    authority.append(_event("e3", "c3"))
    assert _main_lookups(statements), "before the filter exists, the frozen segment is searched"
    authority._wait_for_frozen_filters()
    assert str(authority.database_path) in authority._frozen_filters
    statements.clear()
    authority.append(_event("e4", "c4"))
    assert not _main_lookups(statements)
    authority.close()


def test_w5_obs_frozen_duplicates_stay_exact_across_restart(tmp_path):
    path = tmp_path / "events.sqlite3"
    authority, results = _frozen_store(path)
    # Recent-identity cache: exact replay and conflicting reuse in the frozen segment.
    assert authority.append(_event("e0", "c0", observed_at_ns=results[0]["observed_at_ns"])) == results[0]
    with pytest.raises(ObservabilityConflict):
        authority.append(replace(_event("e0", "c0"), outcome="failed"))
    authority.close()

    restarted = ObservabilityAuthority(path, max_events=2, max_segments=4, keep_writer_open=True)
    assert not restarted._recent_identities and not restarted._frozen_filters
    # Before the filter is ready, the frozen segment is searched in SQLite.
    assert restarted.append(_event("e1", "c1", observed_at_ns=results[1]["observed_at_ns"])) == results[1]
    restarted._wait_for_frozen_filters()
    assert str(path) in restarted._frozen_filters
    restarted._recent_identities.clear()
    statements = []
    _traced(restarted, statements)
    # With the filter: a source pair reused under a new event_id is still found.
    with pytest.raises(ObservabilityConflict):
        restarted.append(_event("other-id", "c0"))
    assert _main_lookups(statements)
    # An event_id reused under a new source pair is found too.
    with pytest.raises(ObservabilityConflict):
        restarted.append(_event("e0", "other-cursor"))
    # Exact replay with arbitrary (old) timestamps returns the saved row.
    assert restarted.append(_event("e0", "c0", observed_at_ns=results[0]["observed_at_ns"])) == results[0]
    assert len(restarted.query()["events"]) == 3
    restarted.close()


def test_w5_obs_stale_filter_falls_back_to_sqlite(tmp_path):
    path = tmp_path / "events.sqlite3"
    authority, _results = _frozen_store(path)
    authority.append(_event("e3", "c3"))
    authority._wait_for_frozen_filters()
    authority.close()
    assert str(path) in authority._frozen_filters
    # Frozen rows changed behind the store's back move its highest sequence (the
    # filter's token), so the stale filter is not trusted and SQLite is searched.
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM observability_events WHERE sequence=2")
        db.execute("UPDATE observability_events SET event_id='late' WHERE sequence=1")
    with pytest.raises(ObservabilityConflict):
        authority.append(_event("late", "fresh-cursor"))
    authority.close()


# -- 1e: batches -------------------------------------------------------------------


def test_w5_obs_batch_writes_metadata_once_per_commit(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "events.sqlite3", max_events=10, max_segments=3,
                                       keep_writer_open=True)
    register_product_observability_collectors(
        authority, host_resources_available=False, global_broker_available=False)
    for index in range(10):
        authority.append(_event(f"fill-{index}", f"fill-{index}"))
    authority.append(_event("roll", "roll"))  # obs1 is now the active segment
    sink = authority.application_service_audit_sink(APPLICATION_AUDIT_COLLECTOR_ID)
    statements = []
    _traced(authority, statements)
    with authority.write_batch():
        for index in range(5):
            sink(_audit(f"batched-{index}"))
    assert statements.count("COMMIT") == 1
    assert sum(sql.startswith("UPDATE main.observability_segments") for sql in statements) == 1
    assert sum(sql.startswith("UPDATE observability_collectors") for sql in statements) == 1
    collector = next(row for row in authority.collectors()
                     if row["collector_id"] == APPLICATION_AUDIT_COLLECTOR_ID)
    assert collector["accepted_events"] == 5 and collector["state"] == "healthy"
    with authority._connection() as db:
        assert db.execute("SELECT event_count FROM observability_segments WHERE segment_id=1").fetchone()[0] == 6
    authority.close()
    # A new authority re-validates the segment index against the stored rows.
    reopened = ObservabilityAuthority(authority.database_path, max_events=10, max_segments=3)
    assert len(reopened.query(limit=100)["events"]) == 16


def test_w5_obs_batch_rollover_counts_rows_not_yet_committed(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "events.sqlite3", max_events=3, max_segments=4,
                                       keep_writer_open=True)
    with authority.write_batch():
        sequences = [authority.append(_event(f"e{index}", f"c{index}"))["sequence"] for index in range(10)]
    assert sequences == list(range(1, 11))
    with authority._connection() as db:
        counts = [row[0] for row in db.execute("SELECT event_count FROM observability_segments ORDER BY segment_id")]
    assert counts == [3, 3, 1]
    assert [event["sequence"] for event in authority.query(limit=100)["events"]] == sequences
    authority.close()


def test_w5_obs_later_collector_run_in_batch_keeps_order(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "events.sqlite3", keep_writer_open=True)
    register_product_observability_collectors(
        authority, host_resources_available=False, global_broker_available=False)
    sink = authority.application_service_audit_sink(APPLICATION_AUDIT_COLLECTOR_ID)
    with authority.write_batch():
        sink(_audit("first"))
        authority.record_collector_run(
            APPLICATION_AUDIT_COLLECTOR_ID, state="failed", freshness="unknown",
            completeness="partial", accepted_events=0, rejected_events=1)
    collector = next(row for row in authority.collectors()
                     if row["collector_id"] == APPLICATION_AUDIT_COLLECTOR_ID)
    assert collector["state"] == "failed"
    assert collector["accepted_events"] == 1 and collector["rejected_events"] == 1
    authority.close()


def test_w5_obs_context_events_and_accounting_share_one_commit(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "events.sqlite3")
    register_product_observability_collectors(
        authority, host_resources_available=False, global_broker_available=False)
    statements = []
    _traced(authority, statements)
    authority.context_projection_sink()({
        "request_id": "request-context-1", "session_id": "session-context-1",
        "operation_id": "operation-context-1", "phase": "worker", "selected_event_count": 12,
        "source_count": 2, "projected_bytes": 4096, "omitted_event_count": 3,
        "loss_receipt_sha256": "a" * 64, "observed_at_ns": max(time.time_ns(), 1),
    })
    assert statements.count("COMMIT") == 1
    collector = next(row for row in authority.collectors()
                     if row["collector_id"] == "context-memory-receipts")
    assert collector["accepted_events"] == 2


def test_w5_obs_writers_send_single_rows_through_write_batch():
    batches = []

    @contextmanager
    def batch():
        batches.append(True)
        yield {"in_tx": True, "committed": 0, "uncommitted": 0}

    class Authority:
        write_batch = staticmethod(batch)

    rows = []

    def sink(row):
        rows.append(row)

    sink._observability_authority = Authority()
    writer = TelemetryWriter(coalesce_seconds=0)
    writer.wrap(sink)({"row": 1})
    assert writer.stop(10) == 0
    queue = OperationLogSinkQueue(sink, coalesce_seconds=0)
    queue({"row": 2})
    assert queue.flush(10)
    queue.close()
    assert rows == [{"row": 1}, {"row": 2}] and len(batches) == 2
    assert writer.written == 1 and queue.written == 1


# ============================================================================
# log index
# ============================================================================


ARCHIVE = "operations.20261201T000000000000Z.0123abcd.jsonl"


def _lines(first: int, count: int) -> bytes:
    now = time.time_ns()
    return "".join(json.dumps({"event_id": f"w5-{n:05d}", "occurred_at_ns": now - (count - n) * 10**6,
                               "level": "INFO", "component": "c", "event_type": "w5.row", "outcome": "observed",
                               "message": "m" * 50}) + "\n" for n in range(first, first + count)).encode()


def _index(root: Path) -> LogIndex:
    root.mkdir(parents=True, exist_ok=True)
    return LogIndex(root)


def _counting_identity(monkeypatch) -> list[str]:
    calls: list[str] = []
    real = LogIndex._identity
    monkeypatch.setattr(LogIndex, "_identity", staticmethod(lambda path: calls.append(path.name) or real(path)))
    return calls


def test_w5_log_index_writer_and_read_connections_have_their_page_cache(tmp_path):
    index = _index(tmp_path / "logs")
    db = index._connect()
    assert db.execute("PRAGMA cache_size").fetchone()[0] == -65536
    assert db.execute("PRAGMA temp_store").fetchone()[0] == 2  # MEMORY
    read = li._Read(index.path, 1.0)
    try:
        assert read.db.execute("PRAGMA cache_size").fetchone()[0] == -16384
    finally:
        read.close()
        index._close()


def test_w5_log_index_unchanged_gz_is_not_opened_again_and_a_changed_file_is(tmp_path, monkeypatch):
    root = tmp_path / "logs"
    root.mkdir()
    (root / (ARCHIVE + ".gz")).write_bytes(gzip.compress(_lines(0, 20)))
    (root / "operations.jsonl").write_bytes(_lines(20, 5))
    index = _index(root)
    calls = _counting_identity(monkeypatch)
    index.run_pass()
    assert sorted(calls) == sorted([ARCHIVE + ".gz", "operations.jsonl"])
    calls.clear()
    index.run_pass()
    index.run_pass()
    assert calls == [], "unchanged files: no first line read again"
    with (root / "operations.jsonl").open("ab") as stream:
        stream.write(_lines(25, 1))
    index.run_pass()
    assert calls == ["operations.jsonl"], "the live file grew: its first line read again"
    calls.clear()
    gz = root / (ARCHIVE + ".gz")
    gz.write_bytes(gzip.compress(_lines(0, 21)))
    os.utime(gz, ns=(time.time_ns(), time.time_ns() + 10**9))
    index.run_pass()
    assert calls == [ARCHIVE + ".gz"], "a changed .gz is read again"
    with index._identities_lock:
        assert set(index._identities) == {str(gz), str(root / "operations.jsonl")}
    (root / "operations.jsonl").unlink()
    index.run_pass()
    with index._identities_lock:
        assert set(index._identities) == {str(gz)}, "a file gone is forgotten"
    index._close()


def test_w5_log_index_a_pending_read_whole_takes_its_gz_name(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    content = _lines(0, 10)
    pending = root / (ARCHIVE + ".pending")
    pending.write_bytes(content)
    index = _index(root)
    index.run_pass()
    db = index._connect()
    assert db.execute("SELECT name, complete FROM files").fetchall() == [(pending.name, 1)]
    (root / (ARCHIVE + ".gz")).write_bytes(gzip.compress(content))
    pending.unlink()
    index.run_pass()
    assert db.execute("SELECT name, complete FROM files").fetchall() == [(ARCHIVE + ".gz", 1)]
    assert db.execute("SELECT COUNT(*) FROM rows").fetchone()[0] == 10, "not read again"
    index._close()


def test_w5_log_index_first_trim_round_is_fifty_rows():
    assert li.TRIM_FIRST_ROUND_ROWS == 50
    assert li._Rounds().size == 50


def _free_pages(db: sqlite3.Connection, rows: int) -> int:
    db.execute("CREATE TABLE w5_junk(x BLOB)")
    db.executemany("INSERT INTO w5_junk VALUES(?)", [(b"x" * 4000,) for _ in range(rows)])
    db.execute("DROP TABLE w5_junk")
    return db.execute("PRAGMA freelist_count").fetchone()[0]


def test_w5_log_index_vacuum_waits_for_enough_free_pages(tmp_path, monkeypatch):
    root = tmp_path / "logs"
    root.mkdir()
    (root / "operations.jsonl").write_bytes(_lines(0, 5))
    index = _index(root)
    index.run_pass()
    db = index._connect()
    free = _free_pages(db, 100)
    assert 0 < free < li.VACUUM_MIN_FREE_PAGES
    statements: list[str] = []
    db.set_trace_callback(statements.append)
    index._vacuum_owed = True
    index.run_pass()
    assert not any("incremental_vacuum" in sql for sql in statements), statements
    assert not index._vacuum_owed and db.execute("PRAGMA freelist_count").fetchone()[0] == free
    # Enough free pages (the floor lowered here): given back.
    monkeypatch.setattr(li, "VACUUM_MIN_FREE_PAGES", 10)
    index._vacuum_owed = True
    index.run_pass()
    assert any("incremental_vacuum" in sql for sql in statements)
    assert db.execute("PRAGMA freelist_count").fetchone()[0] < 10 and not index._vacuum_owed
    db.set_trace_callback(None)
    index._close()


def test_w5_log_index_rest_debt_is_capped(tmp_path):
    index = LogIndex(tmp_path / "logs")
    index._backfill_busy = 100.0  # 300 s owed uncapped.
    assert index._rest_owed() == li.BACKFILL_MAX_REST_DEBT_SECONDS <= 4.0
    assert index._rest_owed() == li.BACKFILL_MAX_REST_DEBT_SECONDS, "the excess is dropped, not carried"
    index._backfill_rested += 1.0
    assert abs(index._rest_owed() - (li.BACKFILL_MAX_REST_DEBT_SECONDS - 1.0)) < 1e-9
    # A 30 s cold read in _breathe: one rest at its ceiling, and no more than the cap left owed.
    other = LogIndex(tmp_path / "logs2")
    waits: list[float] = []
    other._stop = SimpleNamespace(wait=lambda seconds: waits.append(seconds) or False, is_set=lambda: False)
    other._work_began = time.monotonic() - 30.0
    assert other._breathe() >= 30.0
    assert waits == [li.BACKFILL_MAX_REST_SECONDS] and other._rest_owed() <= 4.0


def _indexes(db: sqlite3.Connection) -> set[str]:
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}


def test_w5_log_index_rows_failed_is_not_made_and_is_dropped_where_the_cover_is(tmp_path):
    index = _index(tmp_path / "logs")
    db = index._connect()
    names = _indexes(db)
    assert "rows_failed_cover" in names and "rows_failed" not in names
    db.execute("CREATE INDEX rows_failed ON rows(store, occurred_ns) WHERE failed = 1")  # As an older index.
    index._close()
    index = LogIndex(tmp_path / "logs")
    db = index._connect()
    assert "rows_failed" not in _indexes(db) and "rows_failed_cover" in _indexes(db)
    # A carried index without the cover keeps rows_failed: its failures counts still have an index.
    db.execute("DROP INDEX rows_failed_cover")
    db.execute("CREATE INDEX rows_failed ON rows(store, occurred_ns) WHERE failed = 1")
    index._close()
    index = LogIndex(tmp_path / "logs")
    db = index._connect()
    assert "rows_failed" in _indexes(db) and "rows_failed_cover" not in _indexes(db)
    index._close()


# ============================================================================
# harness event store
# ============================================================================


def _session() -> SessionIdentity:
    return SessionIdentity(
        schema_version=SESSION_IDENTITY_SCHEMA_VERSION,
        service_id="agent_rocko",
        build_id="build-w5",
        instance_id="instance-w5",
        session_id="session-w5",
    )


def _session_stream(store: HarnessEventStore, count: int) -> str:
    session = _session()
    stream_id = session_stream_id(session)
    written = 0
    while written < count:
        batch = min(hes.MAX_HARNESS_EVENTS_PER_COMMAND, count - written)
        store.append_command(
            command_id=f"turns-{written}", command={"from": written}, stream_id=stream_id,
            stream_kind="session", session=session, operation_id=None, correlation_id="w5",
            events=tuple(
                HarnessEventSpec("chat.turn.recorded", {"index": written + offset})
                for offset in range(batch)
            ),
        )
        written += batch
    return stream_id


def _graph_store(tmp_path) -> tuple[HarnessEventStore, list[str]]:
    store = HarnessEventStore(tmp_path / "graph.sqlite3")
    session = _session()
    graph_streams = []
    for index, operation_id in enumerate(("op-q", "op-b", "op-z", "op-a", "op-m", "op-k", "op-c")):
        event_type = "operation.started" if index % 3 == 1 else "operation_graph.created"
        stream_id = operation_stream_id(session, operation_id)
        store.append_command(
            command_id=f"create-{operation_id}", command={"operation_id": operation_id},
            stream_id=stream_id, stream_kind="operation", session=session,
            operation_id=operation_id, correlation_id=f"c-{operation_id}",
            events=(HarnessEventSpec(event_type, {"operation_id": operation_id}),),
        )
        if event_type == "operation_graph.created":
            graph_streams.append(stream_id)
    # A repeated graph event must still yield its stream exactly once.
    store.append_command(
        command_id="again-op-q", command={"again": True},
        stream_id=operation_stream_id(session, "op-q"), stream_kind="operation", session=session,
        operation_id="op-q", correlation_id="c-op-q",
        events=(HarnessEventSpec("operation_graph.created", {"operation_id": "op-q"}),),
    )
    _session_stream(store, 1)
    return store, sorted(graph_streams)


class _ConnectionSpy:
    """Delegating connection that records SQL and can wrap the progress handler."""

    def __init__(self, connection, *, on_progress=None, on_fetchmany=None):
        self._connection = connection
        self._on_progress = on_progress
        self._on_fetchmany = on_fetchmany
        self.statements: list[tuple[str, list]] = []
        self.handler_calls: list[tuple[object, int]] = []
        self.fetchmany_calls = 0

    def execute(self, sql, parameters=()):
        self.statements.append((sql, list(parameters)))
        cursor = self._connection.execute(sql, parameters)
        if self._on_fetchmany is None or cursor is None:
            return cursor
        spy = self

        class _Cursor:
            def fetchmany(self, size):
                page = cursor.fetchmany(size)
                spy.fetchmany_calls += 1
                spy._on_fetchmany(spy.fetchmany_calls, page)
                return page

            def __getattr__(self, name):
                return getattr(cursor, name)

        return _Cursor()

    def set_progress_handler(self, handler, n):
        self.handler_calls.append((handler, n))
        if handler is not None and self._on_progress is not None:
            original, hook = handler, self._on_progress

            def handler():
                hook()
                return original()

        return self._connection.set_progress_handler(handler, n)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def _spy_connect(monkeypatch, store, **kwargs) -> list[_ConnectionSpy]:
    spies: list[_ConnectionSpy] = []
    original = store._connect

    def connect():
        spy = _ConnectionSpy(original(), **kwargs)
        spies.append(spy)
        return spy

    monkeypatch.setattr(store, "_connect", connect)
    return spies


@pytest.mark.parametrize("kwargs", [
    {},
    {"stream_kind": "operation"},
    {"after_stream_id": "a"},
    {"at_or_after_stream_id": "a", "stream_kind": "operation"},
])
def test_w5_harness_operation_graph_enumeration_has_no_temp_btree_sort(tmp_path, monkeypatch, kwargs):
    store, _ = _graph_store(tmp_path)
    spies = _spy_connect(monkeypatch, store)
    store.enumerate_streams(required_event_type="operation_graph.created", **kwargs)
    sql, parameters = spies[-1].statements[-1]
    assert "INDEXED BY harness_events_operation_graph_created" in sql
    with sqlite3.connect(store.database_path) as db:
        plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql, parameters)]
    assert plan, plan
    assert not any("USE TEMP B-TREE FOR ORDER BY" in detail for detail in plan), plan


def test_w5_harness_operation_graph_enumeration_results_and_order_unchanged(tmp_path):
    store, expected = _graph_store(tmp_path)
    fast = store.enumerate_streams(required_event_type="operation_graph.created")
    # The tuple filter takes the generic (unoptimised) query path: same answer.
    generic = store.enumerate_streams(required_event_types=("operation_graph.created",))
    assert [item.stream_id for item in fast] == expected
    assert fast == generic
    assert store.enumerate_streams(
        stream_kind="session", required_event_type="operation_graph.created") == ()
    pages, cursor = [], None
    while True:
        page = store.enumerate_streams(
            required_event_type="operation_graph.created", after_stream_id=cursor, limit=2)
        if not page:
            break
        pages.extend(page)
        cursor = page[-1].stream_id
    assert [item.stream_id for item in pages] == expected
    inclusive = store.enumerate_streams(
        required_event_type="operation_graph.created", at_or_after_stream_id=expected[2], limit=2)
    assert [item.stream_id for item in inclusive] == expected[2:4]


def test_w5_harness_read_stream_without_cancellation_is_unchanged(tmp_path):
    store = HarnessEventStore(tmp_path / "plain.sqlite3")
    stream_id = _session_stream(store, 70)
    events = store.read_stream(stream_id)
    assert [event.sequence for event in events] == list(range(1, 71))
    assert store.read_stream(stream_id, cancellation=threading.Event()) == events
    assert store.read_stream(stream_id, limit=70, cancellation=threading.Event()) == events
    assert store.read_stream("missing-stream", cancellation=threading.Event()) == ()


def test_w5_harness_read_stream_cancelled_before_start(tmp_path, monkeypatch):
    store = HarnessEventStore(tmp_path / "before.sqlite3")
    stream_id = _session_stream(store, 3)
    assert issubclass(HarnessStreamReadCancelled, HarnessEventStoreError)
    assert "HarnessStreamReadCancelled" in hes.__all__
    spies = _spy_connect(monkeypatch, store)
    cancellation = threading.Event()
    cancellation.set()
    with pytest.raises(HarnessStreamReadCancelled):
        store.read_stream(stream_id, cancellation=cancellation)
    assert spies == []


@pytest.mark.parametrize("pinned", [False, True])
def test_w5_harness_read_stream_cancelled_mid_sql_by_progress_handler(tmp_path, monkeypatch, pinned):
    store = HarnessEventStore(tmp_path / "mid.sqlite3")
    stream_id = _session_stream(store, 200)
    expected = store.read_stream(stream_id)
    cancellation = threading.Event()
    spies = _spy_connect(monkeypatch, store, on_progress=cancellation.set)

    def run():
        with pytest.raises(HarnessStreamReadCancelled) as caught:
            store.read_stream(stream_id, cancellation=cancellation)
        cause = caught.value.__cause__
        assert isinstance(cause, sqlite3.OperationalError)
        assert "interrupted" in str(cause).lower()
        spy = spies[-1]
        assert spy.handler_calls[0][0] is not None and spy.handler_calls[0][1] == 1000
        assert spy.handler_calls[-1] == (None, 0)
        # The event stays set: a still-installed handler would interrupt this read.
        assert store.read_stream(stream_id) == expected

    if pinned:
        with store.read_snapshot():
            run()
    else:
        run()


def test_w5_harness_read_stream_cancelled_between_fetch_chunks(tmp_path, monkeypatch):
    store = HarnessEventStore(tmp_path / "chunks.sqlite3")
    stream_id = _session_stream(store, 40)
    monkeypatch.setattr(hes, "MAX_HARNESS_REPLAY_EVENTS", 8)
    cancellation = threading.Event()

    def after_fetch(calls, page):
        assert len(page) == 8
        cancellation.set()

    spies = _spy_connect(monkeypatch, store, on_fetchmany=after_fetch)
    with pytest.raises(HarnessStreamReadCancelled) as caught:
        store.read_stream(stream_id, cancellation=cancellation)
    assert caught.value.__cause__ is None  # raised by the between-chunk check
    assert spies[-1].fetchmany_calls == 1
    assert spies[-1].handler_calls[-1] == (None, 0)


def test_w5_harness_read_stream_cancelled_during_decoding(tmp_path, monkeypatch):
    store = HarnessEventStore(tmp_path / "decode.sqlite3")
    stream_id = _session_stream(store, 20)
    cancellation = threading.Event()
    decode = store._event_from_row
    decoded = []

    def spy_decode(*args):
        decoded.append(1)
        cancellation.set()
        return decode(*args)

    monkeypatch.setattr(store, "_event_from_row", spy_decode)
    with pytest.raises(HarnessStreamReadCancelled) as caught:
        store.read_stream(stream_id, cancellation=cancellation)
    assert caught.value.__cause__ is None
    assert len(decoded) == 1


# ============================================================================
# product operation identity, contracts and state
# ============================================================================


_SESSION = SessionIdentity(
    1, "agent_rocko", "build-product", "instance-product", "session-product"
)
_OPERATION_COUNT = 5


def _operation_ids() -> tuple[str, ...]:
    return tuple(f"operation-w5-{index}" for index in range(_OPERATION_COUNT))


def _create_operations(tmp_path):
    event_store = HarnessEventStore(tmp_path / "events.sqlite3")
    artifact_store = ImmutableHarnessArtifactStore(tmp_path / "control-artifacts")
    authorities = []
    for index, operation_id in enumerate(_operation_ids()):
        request = GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"request-w5-{index}",
            operation_id=operation_id,
            workload_id=f"job-w5-{index}",
            workload_kind="model",
            owner_instance_id="capsule-rocko",
            admission_class=AdmissionClass("batch"),
            requested=ResourceVector(100, 1000, 1, 0, 0, {}),
            submitted_at_ns=100,
            lease_duration_ns=10_000,
            priority=100,
            preemptible=True,
        )
        graph = GlobalWorkGraph(
            schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
            graph_id=f"graph-w5-{index}",
            revision=1,
            items=(GlobalScheduledWork(request, (), 1, ()),),
        )
        authority = DurableOperationGraphAuthority(
            event_store, artifact_store, session=_SESSION, operation_id=operation_id
        )
        authority.create(
            graph,
            owner_capsule_id="capsule-rocko",
            created_at_ns=100,
            command_id=f"create-w5-{index}",
        )
        authorities.append(authority)
    return event_store, artifact_store, authorities


@contextmanager
def _count_connects(monkeypatch, database_path):
    target = os.path.normcase(os.path.abspath(os.fspath(database_path)))
    opened = []
    real_connect = sqlite3.connect

    def counting_connect(database, *args, **kwargs):
        if (
            isinstance(database, (str, os.PathLike))
            and os.path.normcase(os.path.abspath(os.fspath(database))) == target
        ):
            opened.append(database)
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", counting_connect)
    try:
        yield opened
    finally:
        monkeypatch.setattr(sqlite3, "connect", real_connect)


@contextmanager
def _count_claim_hashes(monkeypatch):
    identity_module._claim_sha256.cache_clear()
    hashed: Counter[bytes] = Counter()
    real_sha256 = identity_module.hashlib.sha256

    def counting_sha256(data=b"", *args, **kwargs):
        hashed[bytes(data)] += 1
        return real_sha256(data, *args, **kwargs)

    monkeypatch.setattr(
        identity_module, "hashlib", SimpleNamespace(sha256=counting_sha256)
    )
    try:
        yield hashed
    finally:
        monkeypatch.setattr(
            identity_module, "hashlib", SimpleNamespace(sha256=real_sha256)
        )


def _claim_payload(operation_id: str, locator: str) -> bytes:
    return f"{operation_id}\0durable_operation_graph\0{locator}".encode()


def test_w5_product_restore_opens_identity_db_once_and_hashes_rows_once(
    tmp_path, monkeypatch
):
    event_store, artifact_store, authorities = _create_operations(tmp_path)
    monkeypatch.setattr(contracts, "MAX_HARNESS_STREAM_DIRECTORY_PAGE", 2)
    registry = ProductOperationIdentityRegistry(tmp_path / "operation-identities.sqlite3")
    expected_ids = _operation_ids()
    expected_payloads = {
        _claim_payload(authority.operation_id, authority.stream_id)
        for authority in authorities
    }
    batches = []

    def restore(directory):
        register_many = directory.register_many

        def recording_register_many(sources):
            batch = tuple(sources)
            batches.append(len(batch))
            register_many(batch)

        monkeypatch.setattr(directory, "register_many", recording_register_many)
        return restore_durable_graph_projection_sources(
            directory, event_store, artifact_store
        )

    # First boot: every row is new and inserted across three pages.
    first_directory = ProductOperationProjectionDirectory(identity_registry=registry)
    with _count_connects(monkeypatch, registry.database_path) as opened, _count_claim_hashes(
        monkeypatch
    ) as hashed:
        restored = restore(first_directory)
    assert batches == [2, 2, 1]
    assert len(opened) == 1
    assert set(hashed) == expected_payloads
    assert set(hashed.values()) == {1}
    assert tuple(sorted(restored)) == expected_ids
    assert first_directory.operation_ids() == expected_ids
    claimed = {item.operation_id: item for item in registry.enumerate()}
    assert set(claimed) == set(expected_ids)
    for authority in authorities:
        assert claimed[authority.operation_id].source_locator == authority.stream_id

    # Restart: a 100% replay over three pages still opens the database once.
    batches.clear()
    second_directory = ProductOperationProjectionDirectory(identity_registry=registry)
    with _count_connects(monkeypatch, registry.database_path) as opened, _count_claim_hashes(
        monkeypatch
    ) as hashed:
        replayed = restore(second_directory)
    assert batches == [2, 2, 1]
    assert len(opened) == 1
    assert set(hashed) == expected_payloads
    assert set(hashed.values()) == {1}
    assert replayed == restored
    assert second_directory.operation_ids() == expected_ids
    assert {item.operation_id: item for item in registry.enumerate()} == claimed


def test_w5_product_identity_session_claims_new_rows_visibly(tmp_path):
    path = tmp_path / "operation-identities.sqlite3"
    registry = ProductOperationIdentityRegistry(path)
    other = ProductOperationIdentityRegistry(path, busy_timeout_ms=2_000)
    existing = ProductOperationIdentityClaim("operation-a", "authority", "locator-a")
    registry.claim_many((existing,), claimed_at_ns=10)
    with registry.connection_session():
        replay = registry.claim_many((existing,), claimed_at_ns=20)
        assert replay[0].claimed_at_ns == 10
        # Another connection can still write: the session holds no lock.
        outside = other.claim(
            "operation-b",
            source_authority="authority",
            source_locator="locator-b",
            claimed_at_ns=30,
        )
        # A new row inserted inside the session, next to a row committed by
        # the other connection, is accepted and immediately visible.
        claims = (
            ProductOperationIdentityClaim("operation-b", "authority", "locator-b"),
            ProductOperationIdentityClaim("operation-c", "authority", "locator-c"),
        )
        accepted = registry.claim_many(claims, claimed_at_ns=40)
        assert accepted[0] == outside
        assert accepted[1].claimed_at_ns == 40
        assert registry.get("operation-c") == accepted[1]
        assert registry.claim_many(claims, claimed_at_ns=50) == accepted
    assert other.require("operation-c") == accepted[1]
    assert registry.require("operation-c") == accepted[1]
    assert tuple(item.operation_id for item in registry.enumerate()) == (
        "operation-a",
        "operation-b",
        "operation-c",
    )


def _state_projection(tmp_path, event_store, artifact_store, generation):
    directory = ProductOperationProjectionDirectory(generation=generation)
    restore_durable_graph_projection_sources(directory, event_store, artifact_store)
    return directory, ProductStateProjection(
        ProductOperationDirectoryStateProvider(directory),
        ProductArtifactStoreStateProvider(ProductArtifactStore(tmp_path / "artifacts")),
        clock_ns=lambda: 100,
    )


@contextmanager
def _no_pin():
    yield False


def test_w5_product_state_read_shares_one_event_store_connection(
    tmp_path, monkeypatch
):
    event_store, artifact_store, _ = _create_operations(tmp_path)
    request = ProductStateReadRequest(operations_limit=50)

    # The per-operation path the provider used before: one open per read.
    old_directory, old_projection = _state_projection(
        tmp_path, event_store, artifact_store, "operation-directory:w5"
    )
    monkeypatch.setattr(old_directory, "read_session", lambda _ids: _no_pin())
    with _count_connects(monkeypatch, event_store.database_path) as opened:
        old = old_projection.read(request)
    assert len(opened) >= _OPERATION_COUNT

    new_directory, new_projection = _state_projection(
        tmp_path, event_store, artifact_store, "operation-directory:w5"
    )
    with _count_connects(monkeypatch, event_store.database_path) as opened:
        new = new_projection.read(request)
    assert len(opened) == 1
    assert new.as_dict() == old.as_dict()
    assert new.health.state == "available"
    assert tuple(item.operation_id for item in new.operations.operations) == (
        _operation_ids()
    )
    # Warm caches still read the whole page through one connection.
    with _count_connects(monkeypatch, event_store.database_path) as opened:
        again = new_projection.read(request)
    assert len(opened) == 1
    assert again.as_dict() == old.as_dict()


def test_w5_product_state_read_retries_a_pin_older_than_a_cache(
    tmp_path, monkeypatch
):
    event_store, artifact_store, authorities = _create_operations(tmp_path)
    directory, projection = _state_projection(
        tmp_path, event_store, artifact_store, "operation-directory:w5"
    )
    request = ProductStateReadRequest(operations_limit=50)
    before = projection.read(request)
    late = authorities[-1]
    late_source = directory._sources[late.operation_id]
    real_snapshot = directory.snapshot
    appended = []

    late_reads = []

    def snapshot_after_concurrent_append(operation_id):
        if operation_id == late.operation_id:
            late_reads.append(operation_id)
        if not appended:
            # The pin is held from this read on.  Another thread then appends
            # to the last operation and advances its shared authority cache
            # past the pinned snapshot.
            result = real_snapshot(operation_id)

            def append_and_refresh():
                event_store.append_command(
                    command_id="w5-late-append",
                    command={"w5": True},
                    stream_id=late.stream_id,
                    stream_kind="operation",
                    session=_SESSION,
                    operation_id=late.operation_id,
                    correlation_id="w5-late-append",
                    events=(HarnessEventSpec("operation.note", {"w5": True}),),
                )
                late_source.snapshot()

            worker = threading.Thread(target=append_and_refresh)
            worker.start()
            worker.join()
            appended.append(True)
            return result
        return real_snapshot(operation_id)

    monkeypatch.setattr(directory, "snapshot", snapshot_after_concurrent_append)
    after = projection.read(request)
    assert appended
    # The pinned read of the late operation failed and was retried unpinned.
    assert len(late_reads) == 2
    assert after.health.state == "available"
    assert after.operations.omitted_item_count == 0
    cursors = {
        item.item_id: item.sequence for item in after.operations.watermark.item_watermarks
    }
    previous = {
        item.item_id: item.sequence
        for item in before.operations.watermark.item_watermarks
    }
    assert cursors[late.operation_id] == previous[late.operation_id] + 1
    for operation_id in _operation_ids()[:-1]:
        assert cursors[operation_id] == previous[operation_id]


# -- Neon Wave 5 review fixes ----------------------------------------------------------


@pytest.mark.parametrize("journal,hot", [
    (b"", False),
    (bytes(1), True),
    (bytes(27), True),
    (bytes(28), False),
    (bytes(512), False),
])
def test_w5_obs_sidecar_truncated_zeroed_journal_stub_is_hot(tmp_path, journal, hot):
    sidecar = tmp_path / "telemetry.sqlite3-journal"
    sidecar.write_bytes(journal)
    entry = (sidecar.stat().st_mtime_ns, len(journal))
    assert observability._sidecar_is_hot(str(sidecar), "-journal", entry) is hot


@pytest.mark.parametrize("size", [1, 27])
def test_w5_obs_truncated_zeroed_journal_runs_quick_check(tmp_path, monkeypatch, size):
    path = _saved_store(tmp_path)
    Path(f"{path}-journal").write_bytes(bytes(size))
    with _all_statements(monkeypatch) as statements:
        reopened = ObservabilityAuthority(path)
    assert any("quick_check(1)" in sql for sql in statements)
    assert [event["event_id"] for event in reopened.query()["events"]] == ["saved-1"]


def test_w5_obs_replaced_frozen_segment_does_not_reuse_the_old_filter(tmp_path):
    path = tmp_path / "live" / "events.sqlite3"
    path.parent.mkdir()
    authority, _results = _frozen_store(path)
    authority.append(_event("e3", "c3"))
    authority._wait_for_frozen_filters()
    status = os.stat(path)
    token = authority._frozen_filters[str(path)].token
    assert token[:2] == (status.st_dev, status.st_ino) and token[2] == 2
    authority.close()
    # A fresh store, whose frozen segment reaches the same highest sequence, replaces the files at the same path.
    other = tmp_path / "other" / "events.sqlite3"
    other.parent.mkdir()
    fresh = ObservabilityAuthority(other, max_events=2, max_segments=4, keep_writer_open=True)
    for index in range(3):
        fresh.append(_event(f"x{index}", f"xc{index}"))
    fresh.close()
    for item in path.parent.iterdir():
        item.unlink()
    for item in other.parent.iterdir():
        os.replace(item, path.parent / item.name)
    assert (os.stat(path).st_dev, os.stat(path).st_ino) != token[:2]
    assert str(path) in authority._frozen_filters  # The old file's filter is still held...
    authority._recent_identities.clear()
    # ...but not trusted: the replaced frozen segment is searched, so both identities are found.
    with pytest.raises(ObservabilityConflict):
        authority.append(_event("x0", "other-cursor"))
    with pytest.raises(ObservabilityConflict):
        authority.append(_event("other-id", "xc0"))
    assert sorted(event["event_id"] for event in authority.query()["events"]) == ["x0", "x1", "x2"]
    authority.close()


def test_w5_obs_writer_drops_frozen_filters_when_the_store_is_replaced(tmp_path, monkeypatch):
    authority, _results = _frozen_store(tmp_path / "events.sqlite3")
    with authority._filter_lock:
        authority._frozen_filters["stale"] = observability._FrozenIdentityFilter((0, 0, 1), array("q"))
        authority._filter_attempts["stale"] = time.monotonic()
    assert authority._writer_conn is not None
    identity = authority._writer_identity
    monkeypatch.setattr(authority, "_file_identity", lambda: (identity[0], identity[1] + 1))
    with authority._lock:
        authority._writer()
        authority._release_writer()
    assert "stale" not in authority._frozen_filters and "stale" not in authority._filter_attempts
    authority.close()


def _registered_ids(authority):
    return {row["collector_id"] for row in authority.collectors()}


def test_w5_obs_register_collectors_rolls_back_a_conflicting_call_in_a_batch(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "events.sqlite3", keep_writer_open=True)
    collectors = product_observability_collectors()
    authority.register_collectors(collectors)
    added = replace(collectors[0], collector_id="w5-new-collector")
    changed = replace(collectors[1], max_lag_ns=collectors[1].max_lag_ns + 1)
    with authority.write_batch():
        with pytest.raises(ObservabilityConflict):
            authority.register_collectors((added, changed))
        authority.append(_event("kept", "kept"))
    assert "w5-new-collector" not in _registered_ids(authority)
    assert [event["event_id"] for event in authority.query()["events"]] == ["kept"]
    authority.close()


def test_w5_obs_register_collectors_rolls_back_a_full_registry_call_in_a_batch(tmp_path, monkeypatch):
    authority = ObservabilityAuthority(tmp_path / "events.sqlite3", keep_writer_open=True)
    collectors = product_observability_collectors()
    authority.register_collectors(collectors)
    before = _registered_ids(authority)
    monkeypatch.setattr(observability, "MAX_OBSERVABILITY_COLLECTORS", len(before) + 1)
    first = replace(collectors[0], collector_id="w5-room-for-one")
    second = replace(collectors[0], collector_id="w5-no-room")
    with authority.write_batch():
        with pytest.raises(observability.ObservabilityError, match="collector registry is full"):
            authority.register_collectors((first, second))
        authority.append(_event("kept", "kept"))  # The batch stays usable after the rollback.
    assert _registered_ids(authority) == before
    assert [event["event_id"] for event in authority.query()["events"]] == ["kept"]
    authority.close()
