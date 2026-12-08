"""Wave 11: attached-segment mmap, a faster frozen-filter scan and a lock-free collectors() snapshot.

* Attached segments get main's 64 MiB page cache and, on POSIX only, the same bounded
  read mapping; durability pragmas are unchanged.
* The frozen identity-filter scan uses the same cache and POSIX mapping.
* collectors() is served from an in-memory snapshot while it provably equals the stored
  registry: no SQLite connection and no wait behind another connection's EXCLUSIVE lock.
  Every write of the same authority keeps it exact; another authority's commit (even one
  that keeps the file size and mtime) makes the next call read SQLite again.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from agent_rocko import observability
from agent_rocko.bounded_json import loads_bounded_json
from agent_rocko.observability import (
    CollectorDefinition,
    ObservabilityAuthority,
    ObservabilityEvent,
)


MMAP = observability._OBSERVABILITY_MMAP_BYTES
CACHE = -observability._OBSERVABILITY_CACHE_SIZE_KIB
LAG_NS = 1_000_000


def _event(event_id: str, cursor: str, *, source_id: str = "live-a", observed_at_ns: int = 1_000):
    return ObservabilityEvent(
        schema_version=1,
        event_id=event_id,
        occurred_at_ns=observed_at_ns,
        observed_at_ns=observed_at_ns,
        domain="metering",
        event_type="model.usage",
        source_id=source_id,
        source_cursor=cursor,
        identities={"request_id": "request-w11"},
        dimensions={"usage_scope": "model_request"},
        measures={},
        outcome="completed",
        confidence="verified",
        redaction_policy="agent-rocko.content-free-observability/1",
    )


def _collector(collector_id: str, *, max_lag_ns: int = LAG_NS) -> CollectorDefinition:
    return CollectorDefinition(
        collector_id=collector_id,
        schema_version="w11-1",
        domains=("metering",),
        mode="live",
        max_lag_ns=max_lag_ns,
        max_batch_events=10,
        description_code="w11_test_collector",
    )


def _stored_collectors(path: Path, now: int) -> tuple[dict, ...]:
    """Independent oracle: the pre-W11 collectors() algorithm over a plain read."""
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT * FROM observability_collectors ORDER BY collector_id"
        ).fetchall()
    finally:
        connection.close()
    result = []
    for row in rows:
        definition = loads_bounded_json(bytes(row["definition_json"]), max_bytes=1 << 20)
        freshness = str(row["freshness"])
        last_success = row["last_success_ns"]
        if last_success is not None and now - int(last_success) > int(definition["max_lag_ns"]):
            freshness = "stale"
        result.append({
            **definition,
            "state": row["state"],
            "freshness": freshness,
            "completeness": row["completeness"],
            "last_attempt_ns": row["last_attempt_ns"],
            "last_success_ns": last_success,
            "coverage_start_ns": row["coverage_start_ns"],
            "coverage_end_ns": row["coverage_end_ns"],
            "watermark": row["watermark"],
            "accepted_events": int(row["accepted_events"]),
            "dropped_events": int(row["dropped_events"]),
            "rejected_events": int(row["rejected_events"]),
            "error_code": row["error_code"],
        })
    return tuple(result)


class _FakeConnection:
    """Records statements; mmap_size is refused like an SQLite built without it."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, sql: str, *_args):
        self.statements.append(sql)
        if "mmap_size" in sql:
            raise sqlite3.OperationalError("mmap_size is not supported")
        return self


class Wave11ObservabilitySegmentPerfTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _authority(self, path: Path, **options) -> ObservabilityAuthority:
        authority = ObservabilityAuthority(path, **options)
        self.addCleanup(authority.close)
        self.addCleanup(authority._wait_for_frozen_filters)
        return authority

    @staticmethod
    def _count_reads(authority: ObservabilityAuthority) -> list[int]:
        """Counts collectors()' SQLite reads (the only caller of _read_retrying here)."""
        calls = [0]
        original = authority._read_retrying

        def counted(read):
            calls[0] += 1
            return original(read)

        authority._read_retrying = counted
        return calls

    @staticmethod
    @contextmanager
    def _traced(authority: ObservabilityAuthority, statements: list[str]):
        original = authority._connection

        @contextmanager
        def traced():
            with original() as connection:
                connection.set_trace_callback(statements.append)
                yield connection

        authority.close()
        authority._connection = traced
        try:
            yield
        finally:
            authority.close()
            authority._connection = original

    # -- 1. attached segment pragmas ----------------------------------------------------

    def test_attached_segment_gets_cache_and_posix_mmap_with_durability_unchanged(self) -> None:
        authority = self._authority(
            self.root / "events.sqlite3", max_events=2, max_segments=4, keep_writer_open=True
        )
        statements: list[str] = []
        with self._traced(authority, statements):
            for index in range(3):
                authority.append(_event(f"e{index}", f"c{index}"))
            self.assertEqual(authority.storage()["segment_count"], 2)
            connection = authority._writer_conn
            self.assertIsNotNone(connection)
            schemas = [row[1] for row in connection.execute("PRAGMA database_list").fetchall()]
            self.assertIn("obs1", schemas)
            self.assertEqual(connection.execute("PRAGMA obs1.cache_size").fetchone()[0], CACHE)
            main_mmap = connection.execute("PRAGMA main.mmap_size").fetchone()[0]
            obs1_mmap = connection.execute("PRAGMA obs1.mmap_size").fetchone()[0]
            issued = f"PRAGMA obs1.mmap_size={MMAP}" in statements
            if os.name == "nt":
                self.assertFalse(observability._OBSERVABILITY_MMAP_ENABLED)
                self.assertEqual(obs1_mmap, 0)
                self.assertFalse(issued)
            else:
                self.assertTrue(observability._OBSERVABILITY_MMAP_ENABLED)
                self.assertTrue(issued)
                self.assertIn(obs1_mmap, (0, MMAP))  # 0 only if SQLite was built without mmap.
                if main_mmap == MMAP:
                    self.assertEqual(obs1_mmap, MMAP)
            self.assertEqual(
                str(connection.execute("PRAGMA main.journal_mode").fetchone()[0]).lower(), "persist"
            )
            self.assertEqual(
                str(connection.execute("PRAGMA obs1.journal_mode").fetchone()[0]).lower(), "persist"
            )
            self.assertEqual(connection.execute("PRAGMA main.synchronous").fetchone()[0], 3)

    def test_size_segment_caches_skips_main_and_tolerates_a_refused_mmap(self) -> None:
        fake = _FakeConnection()
        with mock.patch.object(observability, "_OBSERVABILITY_MMAP_ENABLED", True):
            ObservabilityAuthority._size_segment_caches(fake, ["main", "obs1", "obs2"])
        self.assertEqual(fake.statements, [
            f"PRAGMA obs1.cache_size={CACHE}", f"PRAGMA obs1.mmap_size={MMAP}",
            f"PRAGMA obs2.cache_size={CACHE}", f"PRAGMA obs2.mmap_size={MMAP}",
        ])
        fake = _FakeConnection()
        with mock.patch.object(observability, "_OBSERVABILITY_MMAP_ENABLED", False):
            ObservabilityAuthority._size_segment_caches(fake, ["main", "obs1"])
        self.assertEqual(fake.statements, [f"PRAGMA obs1.cache_size={CACHE}"])

    # -- 2. frozen filter scan pragmas --------------------------------------------------

    def test_frozen_filter_scan_uses_cache_and_posix_mmap_and_stays_exact(self) -> None:
        authority = self._authority(
            self.root / "events.sqlite3", max_events=2, max_segments=4, keep_writer_open=True
        )
        for index in range(3):
            authority.append(_event(f"e{index}", f"c{index}"))
        authority._wait_for_frozen_filters()
        path = str(authority.database_path)
        generation = authority.generation()
        sidecar = observability._frozen_filter_sidecar_path(path)
        real_connect = sqlite3.connect

        for enabled in (observability._OBSERVABILITY_MMAP_ENABLED, True):
            with self.subTest(mmap_enabled=enabled):
                authority.clear_frozen_filter_sidecars()
                with authority._filter_lock:
                    authority._frozen_filters.clear()
                statements: list[str] = []

                def connect(database, *args, **kwargs):
                    connection = real_connect(database, *args, **kwargs)
                    if "mode=ro" in str(database):
                        connection.set_trace_callback(statements.append)
                    return connection

                with mock.patch.object(observability, "_OBSERVABILITY_MMAP_ENABLED", enabled), \
                        mock.patch.object(observability.sqlite3, "connect", connect):
                    authority._build_frozen_filter(path, generation=generation, segment_id=0)
                self.assertIn(f"PRAGMA cache_size={CACHE}", statements)
                self.assertNotIn("PRAGMA cache_size=-16384", statements)
                self.assertEqual(f"PRAGMA mmap_size={MMAP}" in statements, enabled)
                self.assertIn("PRAGMA busy_timeout=250", statements)
                built = authority._frozen_filters[path]
                for index in range(2):
                    keys = observability._identity_keys(f"e{index}", "live-a", f"c{index}")
                    self.assertTrue(built.may_contain(keys))
                self.assertFalse(built.may_contain(
                    observability._identity_keys("absent", "live-a", "absent")
                ))
                self.assertTrue(os.path.exists(sidecar))

    # -- 3. lock-free cached collectors() -----------------------------------------------

    def test_warm_collectors_need_no_sqlite_during_a_foreign_exclusive_lock(self) -> None:
        path = self.root / "events.sqlite3"
        authority = self._authority(path)
        authority.register_collectors((_collector("live-a"), _collector("live-b")))
        authority.record_collector_run(
            "live-a", state="healthy", freshness="fresh", completeness="complete",
            accepted_events=4, watermark="cursor-4", observed_at_ns=1_000,
        )
        self.assertIsNone(authority._collectors_cache)  # Writes never warm a cold snapshot.
        warm = authority.collectors(now_ns=1_500)
        self.assertEqual(warm, _stored_collectors(path, 1_500))
        self.assertIsNotNone(authority._collectors_cache)

        opened: list[int] = []
        original = authority._connection

        @contextmanager
        def forbidden():
            opened.append(1)
            raise AssertionError("collectors() opened SQLite while its snapshot was valid")
            yield  # pragma: no cover

        holder = sqlite3.connect(path, timeout=0, isolation_level=None)
        try:
            holder.execute("BEGIN EXCLUSIVE")
            authority._connection = forbidden
            try:
                started = time.monotonic()
                fresh = authority.collectors(now_ns=1_000 + LAG_NS)
                elapsed = time.monotonic() - started
                stale = authority.collectors(now_ns=1_001 + LAG_NS)
            finally:
                authority._connection = original
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        self.assertEqual(opened, [])
        self.assertLess(elapsed, 0.05)
        self.assertEqual(fresh, _stored_collectors(path, 1_000 + LAG_NS))
        self.assertEqual(stale, _stored_collectors(path, 1_001 + LAG_NS))
        by_id = {row["collector_id"]: row for row in fresh}
        self.assertEqual(by_id["live-a"]["freshness"], "fresh")
        self.assertEqual({row["collector_id"]: row["freshness"] for row in stale},
                         {"live-a": "stale", "live-b": "unknown"})
        self.assertEqual(by_id["live-a"]["accepted_events"], 4)
        self.assertEqual(by_id["live-a"]["watermark"], "cursor-4")

        # Returned dicts are copies: mutating them, nested lists included, changes nothing.
        stale[0]["domains"].append("capacity")
        stale[0]["state"] = "mutated"
        stale[0]["max_lag_ns"] = 1
        self.assertEqual(authority.collectors(now_ns=1_500), warm)

    # -- 4. exact across own writes, invalidated by foreign ones ------------------------

    def test_own_writes_keep_the_snapshot_exact_without_reads(self) -> None:
        for keep_open in (False, True):
            with self.subTest(keep_writer_open=keep_open):
                path = self.root / f"own-{int(keep_open)}.sqlite3"
                authority = self._authority(path, keep_writer_open=keep_open)
                authority.register_collectors((_collector("live-a"),))
                authority.collectors()  # warm
                reads = self._count_reads(authority)

                def check(now: int = 5_000) -> None:
                    self.assertEqual(authority.collectors(now_ns=now), _stored_collectors(path, now))
                    self.assertEqual(reads[0], 0)
                    self.assertEqual(authority._collectors_own_write, 0)
                    self.assertFalse(authority._writer_tracks_collectors_write)

                authority.register_collectors((_collector("live-b", max_lag_ns=10),))
                self.assertEqual([r["collector_id"] for r in authority.collectors(now_ns=5_000)],
                                 ["live-a", "live-b"])
                check()
                authority.record_collector_run(
                    "live-b", state="degraded", freshness="fresh", completeness="partial",
                    accepted_events=3, dropped_events=1, watermark="w-b", observed_at_ns=4_000,
                )
                check()
                self.assertEqual(authority.collectors(now_ns=5_000)[1]["freshness"], "stale")
                authority.append(_event("plain-1", "p1"))  # no collector accounting
                check()
                authority._append(_event("live-1", "l1", observed_at_ns=4_100),
                                  record_collection=True)
                check()
                with authority.write_batch():
                    authority._append(_event("live-2", "l2", observed_at_ns=4_200),
                                      record_collection=True)
                    # Mid-batch the own write holds the lock: the committed state is served.
                    self.assertEqual(authority._collectors_own_write, 1)
                    self.assertEqual(authority.collectors(now_ns=5_000)[0]["watermark"], "l1")
                    authority._append(_event("live-3", "l3", observed_at_ns=4_300),
                                      record_collection=True)
                    authority.record_collector_run(
                        "live-b", state="healthy", freshness="fresh", completeness="complete",
                        accepted_events=2, watermark="w-b2", observed_at_ns=4_400,
                    )
                    authority.register_collectors((_collector("live-c"),))
                check()
                rows = {row["collector_id"]: row for row in authority.collectors(now_ns=5_000)}
                self.assertEqual(rows["live-a"]["accepted_events"], 3)
                self.assertEqual(rows["live-a"]["watermark"], "l3")
                self.assertEqual(rows["live-b"]["accepted_events"], 5)
                self.assertIn("live-c", rows)
                authority.record_collector_runs([
                    {"collector_id": "live-c", "state": "failed", "freshness": "unknown",
                     "completeness": "unknown", "accepted_events": 0, "error_code": "w11_down",
                     "observed_at_ns": 4_500},
                ])
                check()
                # A refused write rolls back and leaves the snapshot exact.
                with self.assertRaises(KeyError):
                    authority.record_collector_run(
                        "missing", state="healthy", freshness="fresh", completeness="complete",
                        accepted_events=1,
                    )
                with self.assertRaises(KeyError):
                    authority._append(_event("orphan", "o1", source_id="missing"),
                                      record_collection=True)
                check()

    def test_collectors_during_an_own_write_serve_the_committed_state(self) -> None:
        path = self.root / "inflight.sqlite3"
        authority = self._authority(path)
        authority.register_collectors((_collector("live-a"),))
        before = authority.collectors(now_ns=5_000)
        reads = self._count_reads(authority)
        entered, release = threading.Event(), threading.Event()
        real_commit = authority._commit

        def slow_commit(connection):
            entered.set()
            self.assertTrue(release.wait(5))
            real_commit(connection)

        authority._commit = slow_commit
        errors: list[BaseException] = []

        def write() -> None:
            try:
                authority.record_collector_run(
                    "live-a", state="healthy", freshness="fresh", completeness="complete",
                    accepted_events=9, watermark="w9", observed_at_ns=4_000,
                )
            except BaseException as error:  # pragma: no cover - reported below
                errors.append(error)

        writer = threading.Thread(target=write)
        writer.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertEqual(authority._collectors_own_write, 1)
            started = time.monotonic()
            during = authority.collectors(now_ns=5_000)
            self.assertLess(time.monotonic() - started, 0.05)
            self.assertEqual(during, before)
        finally:
            release.set()
            writer.join(5)
        authority._commit = real_commit
        self.assertEqual(errors, [])
        after = authority.collectors(now_ns=5_000)
        self.assertEqual(after, _stored_collectors(path, 5_000))
        self.assertEqual(after[0]["accepted_events"], 9)
        self.assertEqual(reads[0], 0)
        self.assertEqual(authority._collectors_own_write, 0)

    def test_another_authority_invalidates_the_snapshot(self) -> None:
        path = self.root / "shared.sqlite3"
        first = self._authority(path, keep_writer_open=True)
        first.register_collectors((_collector("live-a"),))
        first.collectors()
        second = self._authority(path)
        reads = self._count_reads(first)

        second.record_collector_run(
            "live-a", state="healthy", freshness="fresh", completeness="complete",
            accepted_events=2, watermark="other", observed_at_ns=4_000,
        )
        self.assertEqual(first.collectors(now_ns=5_000), _stored_collectors(path, 5_000))
        self.assertEqual(first.collectors(now_ns=5_000)[0]["watermark"], "other")
        self.assertEqual(reads[0], 1)  # one read, then warm again

        second.register_collectors((_collector("live-z"),))
        self.assertEqual([r["collector_id"] for r in first.collectors(now_ns=5_000)],
                         ["live-a", "live-z"])
        self.assertEqual(reads[0], 2)

        # An own write after a foreign commit drops the stale snapshot instead of trusting it.
        second.record_collector_run(
            "live-z", state="healthy", freshness="fresh", completeness="complete",
            accepted_events=1, observed_at_ns=4_000,
        )
        first.append(_event("p1", "p1"))
        self.assertEqual(first.collectors(now_ns=5_000), _stored_collectors(path, 5_000))
        self.assertEqual(reads[0], 3)

        # A foreign in-place update that keeps size and mtime is still seen (change counter).
        token = first._collectors_file_token()
        status = os.stat(path)
        raw = sqlite3.connect(path, isolation_level=None)
        try:
            # PERSIST like the store: first's open writer keeps the -journal undeletable on Windows.
            raw.execute("PRAGMA journal_mode=PERSIST")
            raw.execute("UPDATE observability_collectors SET dropped_events=7 WHERE collector_id='live-a'")
        finally:
            raw.close()
        os.utime(path, ns=(status.st_atime_ns, status.st_mtime_ns))
        after = os.stat(path)
        self.assertEqual((after.st_size, after.st_mtime_ns), (status.st_size, status.st_mtime_ns))
        self.assertNotEqual(first._collectors_file_token(), token)
        self.assertEqual(first.collectors(now_ns=5_000)[0]["dropped_events"], 7)
        self.assertEqual(reads[0], 4)


if __name__ == "__main__":
    unittest.main()
