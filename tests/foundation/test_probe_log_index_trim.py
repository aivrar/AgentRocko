"""Probe Fix 3: routine log_index retention throttling, zero-work write-lock skip, and bounded non-blocking trims.

Verifies that:
- Routine background retention ticks are throttled to TRIM_INTERVAL_SECONDS (15 min) instead of trimming and emitting
  `log_index.trimmed` on every 1-minute cycle.
- Cheap read-only checks skip taking write locks (including DELETE on task_links) and skip emitting `log_index.trimmed`
  when zero rows/ties/pages exceed retention.
- Retention deletes expired rows accurately once the cadence is due, when forced (`run_pass()`), or when high-water
  byte/row pressure triggers early.
- Bounded trim rounds and passive WAL checkpoints allow concurrent reads to succeed without `IndexTimeout`.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from agent_rocko import log_index as li
from agent_rocko.log_index import IndexTimeout, LogIndex

MINUTE_NS = 60 * 10**9
DAY_NS = 86400 * 10**9


class Said(list):
    def __call__(self, event_type: str, message: str, details: dict) -> None:
        self.append((event_type, details))

    def of(self, event_type: str) -> list[dict]:
        return [details for kind, details in self if kind == event_type]


def _append_rows(root: Path, rows: list[tuple[str, int]], *, pad: int = 120) -> None:
    lines = []
    for event_id, occurred_ns in rows:
        record = {
            "event_id": event_id,
            "occurred_at_ns": occurred_ns,
            "level": "INFO",
            "component": "probe",
            "event_type": "probe." + event_id,
            "outcome": "observed",
            "message": "m" * pad,
            "correlation": {"operation_id": f"op-{event_id}", "workflow_id": f"wf-{event_id}"},
        }
        lines.append(json.dumps(record) + "\n")
    with (root / "operations.jsonl").open("a", encoding="utf-8") as stream:
        stream.write("".join(lines))


def _indexed_event_ids(index: LogIndex) -> list[str]:
    db = sqlite3.connect(f"file:{index.path.as_posix()}?mode=ro", uri=True)
    try:
        return sorted(row[0] for row in db.execute("SELECT event_id FROM rows"))
    finally:
        db.close()


def _until(condition, seconds: float = 20.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_routine_trim_ticks_are_throttled_across_one_minute_cycles(tmp_path, monkeypatch):
    """Rolling 1-minute aged rows must NOT trigger retention + `log_index.trimmed` every minute; they are batched
    until `TRIM_INTERVAL_SECONDS` (15 minutes) elapses, then deleted accurately in one sweep."""
    root = tmp_path / "logs"
    root.mkdir()
    t0 = time.time_ns()
    clock = [t0]
    said = Said()
    index = LogIndex(root, report=said, clock=lambda: clock[0])
    index.history_ns = 7 * DAY_NS
    monkeypatch.setattr(li, "REPORT_SECONDS", 0.0)

    # Three rows staggered 1 minute apart right inside the 7-day retention edge, plus two fresh rows.
    edge = t0 - index.history_ns
    _append_rows(root, [
        ("age-1m", edge + 30 * 10**9),
        ("age-2m", edge + 90 * 10**9),
        ("age-3m", edge + 150 * 10**9),
        ("fresh-1", t0),
        ("fresh-2", t0 + 1),
    ])

    # Pass 1: backfill (says caught_up); Pass 2: initial post-caught_up routine check (nothing aged yet).
    index.run_pass(force_retain=False)
    index.run_pass(force_retain=False)
    index._report_trimmed()
    assert said.of("log_index.trimmed") == []
    assert index._last_retain_mono is not None

    retain_calls = 0
    real_retain = LogIndex._retain

    def counting_retain(self, db, deadline=None):
        nonlocal retain_calls
        retain_calls += 1
        return real_retain(self, db, deadline)

    monkeypatch.setattr(LogIndex, "_retain", counting_retain)

    # Simulate five consecutive 1-minute background ticks (< TRIM_INTERVAL_SECONDS = 15 min).
    # Even though age-1m/2m/3m cross `cutoff` at minutes 1, 2, 3, routine retention stays throttled.
    for _ in range(5):
        clock[0] += MINUTE_NS
        index.run_pass(force_retain=False)
        index._report_trimmed()

    assert retain_calls == 0, "routine passes inside TRIM_INTERVAL_SECONDS must not run retention every minute"
    assert said.of("log_index.trimmed") == []
    assert _indexed_event_ids(index) == ["age-1m", "age-2m", "age-3m", "fresh-1", "fresh-2"]

    # Once TRIM_INTERVAL_SECONDS (15 minutes) elapses, the next routine tick runs retention once and removes all 3.
    clock[0] = t0 + int(li.TRIM_INTERVAL_SECONDS * 10**9) + MINUTE_NS
    index.run_pass(force_retain=False)
    index._report_trimmed()

    assert retain_calls == 1
    trimmed = said.of("log_index.trimmed")
    assert len(trimmed) == 1
    assert trimmed[0]["older_than_history"] == 3
    assert trimmed[0]["over_cap"] == 0
    assert _indexed_event_ids(index) == ["fresh-1", "fresh-2"]
    index._close()


def test_cheap_check_skips_write_lock_and_trimmed_event_when_nothing_exceeds_retention(tmp_path, monkeypatch):
    """When nothing exceeds retention (0 aged rows, 0 aged ties, under cap, 0 free pages), retention takes ZERO
    SQLite write locks (not even `DELETE FROM task_links`) and emits ZERO `log_index.trimmed` rows."""
    root = tmp_path / "logs"
    root.mkdir()
    t0 = time.time_ns()
    clock = [t0]
    said = Said()
    index = LogIndex(root, report=said, clock=lambda: clock[0])
    index.history_ns = 7 * DAY_NS
    monkeypatch.setattr(li, "REPORT_SECONDS", 0.0)

    _append_rows(root, [("keep-1", t0), ("keep-2", t0 + 1)])
    index.run_pass()  # Backfill + caught_up.
    index.run_pass()  # First post-caught_up pass clears initial _vacuum_owed (freelist_count == 0).

    writes: list[tuple[int, str | None]] = []
    db = index._connect()

    def record_writes(action, arg1, arg2, db_name, trigger):
        if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
            writes.append((action, arg1))
        return sqlite3.SQLITE_OK

    db.set_authorizer(record_writes)

    # Forced pass AND routine pass after TRIM_INTERVAL_SECONDS elapsed — still nothing exceeds retention.
    index.run_pass(force_retain=True)
    clock[0] += int(li.TRIM_INTERVAL_SECONDS * 10**9) + MINUTE_NS
    index.run_pass(force_retain=False)
    index._report_trimmed(final=True)

    db.set_authorizer(None)
    assert writes == [], f"expected zero write statements when nothing needs trimming, got {writes}"
    assert said.of("log_index.trimmed") == []
    assert _indexed_event_ids(index) == ["keep-1", "keep-2"]
    assert db.execute("SELECT COUNT(*) FROM task_links").fetchone()[0] == 2
    index._close()


def test_forced_and_pressure_triggered_retention_run_immediately(tmp_path, monkeypatch):
    """Explicit `run_pass()` (default `force_retain=True`), high-water row pressure, and high-water byte pressure
    bypass the routine throttle immediately and delete rows accurately."""
    root = tmp_path / "logs"
    root.mkdir()
    t0 = time.time_ns()
    clock = [t0]
    said = Said()
    index = LogIndex(root, report=said, clock=lambda: clock[0])
    index.history_ns = 7 * DAY_NS
    monkeypatch.setattr(li, "REPORT_SECONDS", 0.0)

    edge = t0 - index.history_ns
    _append_rows(root, [
        ("exp-forced", edge + 30 * 10**9),
        ("exp-row-pressure", edge + 90 * 10**9),
        *[(f"fresh-{n:03d}", t0 + n) for n in range(400)],
    ], pad=400)

    # Backfill + initial routine sweep (establishes the 15-minute throttle window).
    index.run_pass(force_retain=False)
    index.run_pass(force_retain=False)
    assert index._last_retain_mono is not None

    # 1. Explicit / forced pass deletes expired row immediately inside the 15-minute throttle window.
    clock[0] = t0 + MINUTE_NS
    index.run_pass(force_retain=False)
    assert "exp-forced" in _indexed_event_ids(index), "routine tick stays throttled"
    index.run_pass()  # Default force_retain=True.
    assert "exp-forced" not in _indexed_event_ids(index), "forced pass deletes expired row immediately"

    # 2. High-water row pressure triggers routine retention immediately inside the 15-minute throttle window.
    monkeypatch.setattr(li, "TRIM_PRESSURE_ROWS", 10)
    clock[0] = t0 + 2 * MINUTE_NS
    _append_rows(root, [(f"burst-{n:02d}", clock[0] + n) for n in range(12)], pad=100)
    index.run_pass(force_retain=False)
    assert "exp-row-pressure" not in _indexed_event_ids(index), "row pressure must trigger immediate routine retention"

    # 3. High-water byte pressure (over cap) triggers routine retention immediately inside the throttle window.
    db = index._connect()
    used = LogIndex._used_bytes(db)
    index.cap_bytes = used * 3 // 4
    index.run_pass(force_retain=False)
    assert LogIndex._used_bytes(db) < used, "byte pressure must bypass the routine throttle immediately"
    for _ in range(10):
        if index._trim is None:
            break
        index.run_pass(force_retain=False)
    assert LogIndex._used_bytes(db) <= index.cap_bytes
    assert said.of("log_index.trim") and said.of("log_index.trim")[-1]["reason"] == "below_target"
    index._close()


def test_concurrent_reads_succeed_without_index_timeout_during_bounded_trim(tmp_path):
    """Concurrent search/span/event_types/failures reads must succeed with zero `IndexTimeout` or lock errors while
    the background thread performs bounded retention trims, incremental vacuum, and passive WAL checkpoints."""
    assert li.TRIM_PASS_BUDGET_SECONDS < li.QUERY_BUDGET_SECONDS
    assert li.TRIM_MAX_ROUND_ROWS <= 2000

    root = tmp_path / "logs"
    root.mkdir()
    now = time.time_ns()
    clock = [now]
    said = Said()
    index = LogIndex(root, report=said, clock=lambda: clock[0])
    index.history_ns = 7 * DAY_NS

    # 2,000 rows that will age out together + 500 fresh rows that stay searchable throughout the trim.
    edge = now - index.history_ns
    _append_rows(root, [(f"old-{n:04d}", edge + 10**9 + n) for n in range(2000)], pad=350)
    _append_rows(root, [(f"stay-{n:04d}", now + n) for n in range(500)], pad=350)

    index.start()
    try:
        assert _until(lambda: bool(said.of("log_index.caught_up")), seconds=30.0)

        errors: list[BaseException] = []
        reads_ok = [0]
        reads_lock = threading.Lock()
        stop_readers = threading.Event()

        def reader_loop(worker_id: int) -> None:
            step = 0
            while not stop_readers.is_set():
                try:
                    if step % 4 == 0:
                        rows, _, late = index.search(
                            stores=["main"], since_ns=None, until_ns=None,
                            contains="mmmm", limit=25,
                        )
                        assert not late
                        assert len(rows) > 0
                    elif step % 4 == 1:
                        span = index.span(["main"])
                        assert span["main"]["to_ns"] is not None
                    elif step % 4 == 2:
                        types, _ = index.event_types(
                            stores=["main"], since_ns=None, until_ns=None, prefix="probe.", limit=20,
                        )
                        assert types
                    else:
                        counts, _ = index.failures(
                            stores=["main"], since_ns=None, until_ns=None, limit=10,
                        )
                        assert counts["total"] == 0
                    with reads_lock:
                        reads_ok[0] += 1
                except (IndexTimeout, sqlite3.Error, AssertionError) as exc:
                    with reads_lock:
                        errors.append(exc)
                    return
                step += 1

        readers = [threading.Thread(target=reader_loop, args=(i,), daemon=True) for i in range(4)]
        for thread in readers:
            thread.start()

        # Advance logical clock past TRIM_INTERVAL_SECONDS so all 2,000 old rows expire on the background thread.
        clock[0] = now + int(li.TRIM_INTERVAL_SECONDS * 10**9) + 10 * MINUTE_NS
        index.wake()

        assert _until(lambda: len(_indexed_event_ids(index)) == 500, seconds=30.0), (
            f"expected 500 remaining rows, got {len(_indexed_event_ids(index))}"
        )
        # Keep readers running briefly through vacuum + passive checkpoint as well.
        assert _until(lambda: not index._vacuum_owed and not index._checkpoint_owed, seconds=15.0)
        stop_readers.set()
        for thread in readers:
            thread.join(timeout=5.0)

        assert errors == [], f"concurrent readers hit errors during trim: {errors}"
        assert reads_ok[0] >= 20, f"expected active concurrent reads during trim, got {reads_ok[0]}"
        assert said.of("log_index.query_timed_out") == []
    finally:
        index.stop(timeout=10.0)


def test_partial_passive_checkpoint_and_sqlite_error_keep_checkpoint_owed_until_unblocked(tmp_path):
    """A partial `PRAGMA wal_checkpoint(PASSIVE)` (pinned reader) or a SQLite error must keep `_checkpoint_owed`
    set for retry, count the error, and clear `_checkpoint_owed` only once all WAL frames are checkpointed."""
    root = tmp_path / "logs"
    root.mkdir()
    t0 = time.time_ns()
    clock = [t0]
    said = Said()
    index = LogIndex(root, report=said, clock=lambda: clock[0])
    index.history_ns = 7 * DAY_NS

    edge = t0 - index.history_ns
    _append_rows(root, [(f"old-{n:03d}", edge + 10**9 + n) for n in range(150)], pad=400)
    _append_rows(root, [(f"fresh-{n:03d}", t0 + n) for n in range(50)], pad=400)
    index.run_pass()  # Backfill + caught_up.
    index.run_pass()  # Initial post-caught_up pass.
    index._checkpoint_wal(index._connect())
    assert not index._checkpoint_owed and index._wal_bytes() == 0

    # Pin a real read-only snapshot so subsequent deletes leave uncheckpointable WAL frames.
    pinned = sqlite3.connect(f"file:{index.path.as_posix()}?mode=ro", uri=True)
    try:
        pinned.execute("BEGIN")
        assert pinned.execute("SELECT COUNT(*) FROM rows").fetchone()[0] == 200

        # Expire the 150 old rows and trigger a routine retention sweep while the reader is pinned.
        clock[0] = t0 + int(li.TRIM_INTERVAL_SECONDS * 10**9) + MINUTE_NS
        index.run_pass(force_retain=False)
        assert len(_indexed_event_ids(index)) == 50
        assert index._wal_bytes() > 0
        assert index._checkpoint_owed is True, "partial passive checkpoint under pinned reader must stay owed"
        assert index._retain_pending is True
    finally:
        pinned.close()

    # Once the pinned reader releases, the next routine pass retries, completes the checkpoint, and truncates WAL.
    index.run_pass(force_retain=False)
    assert index._checkpoint_owed is False
    assert index._retain_pending is False
    assert index._wal_bytes() == 0

    # A SQLite error during checkpoint must also keep `_checkpoint_owed` set and count the error cleanly.
    class FailingDB:
        def execute(self, sql):
            raise sqlite3.OperationalError("database is locked")

    index._checkpoint_owed = True
    assert index._checkpoint_wal(FailingDB()) is False
    assert index._checkpoint_owed is True
    assert index._failures.get("checkpoint:OperationalError") == 1
    index._close()


def test_wal_growth_under_pinned_reader_counts_toward_cap_bytes_pressure(tmp_path):
    """WAL bytes grown under a pinned reader must count toward `cap_bytes` pressure (bypassing the 15-minute
    routine throttle) and be reclaimed once the pinned reader releases."""
    root = tmp_path / "logs"
    root.mkdir()
    t0 = time.time_ns()
    clock = [t0]
    said = Said()
    index = LogIndex(root, report=said, clock=lambda: clock[0])
    index.history_ns = 7 * DAY_NS

    _append_rows(root, [(f"base-{n:03d}", t0 + n) for n in range(150)], pad=500)
    index.run_pass(force_retain=False)  # Backfill + caught_up.
    index.run_pass(force_retain=False)  # Establishes throttle window.
    db = index._connect()
    index._checkpoint_wal(db)
    assert index._last_retain_mono is not None and index._wal_bytes() == 0

    # Pin a reader, then write enough fresh rows to grow `-wal` significantly while staying inside the throttle window.
    pinned = sqlite3.connect(f"file:{index.path.as_posix()}?mode=ro", uri=True)
    try:
        pinned.execute("BEGIN")
        assert pinned.execute("SELECT COUNT(*) FROM rows").fetchone()[0] == 150

        _append_rows(root, [(f"more-{n:03d}", t0 + 1000 + n) for n in range(250)], pad=500)
        # Ingest the new rows while keeping cap generous first so we can measure live pages vs WAL cleanly.
        index.run_pass(force_retain=False)
        live_used = LogIndex._used_bytes(db)
        wal_used = index._wal_bytes()
        assert wal_used > 0

        # Place cap_bytes ABOVE live_used alone, but BELOW live_used + wal_used: WAL pushes total past cap!
        index.cap_bytes = live_used + wal_used // 2
        assert live_used <= index.cap_bytes < index._disk_pressure_bytes(db)
        assert index._should_retain(db, force=False) is True, "WAL pressure must bypass the routine throttle"
        assert index._has_retention_work(db, clock[0] - index.history_ns) is True

        # Routine pass acts on the WAL-induced cap pressure and keeps checkpoint owed while the reader is pinned.
        index.run_pass(force_retain=False)
        assert index._checkpoint_owed is True
        assert LogIndex._used_bytes(db) < live_used, "cap pressure with pinned WAL must trim live rows"
    finally:
        pinned.close()

    # After the pinned reader closes, routine passes reclaim the WAL and finish cleanly under cap.
    for _ in range(10):
        index.run_pass(force_retain=False)
        if not index._checkpoint_owed and not index._retain_pending:
            break
    assert index._checkpoint_owed is False
    assert index._wal_bytes() == 0
    assert index._disk_pressure_bytes(db) <= index.cap_bytes
    index._close()
