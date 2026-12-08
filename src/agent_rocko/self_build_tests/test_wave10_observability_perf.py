"""Wave 10: observability write-path performance keeps exact duplicate semantics.

The writer uses a larger page cache (plus a bounded memory map on POSIX only),
frozen-segment identity filters use a deterministic hash and are persisted in a
SHA-256-checked sidecar that any mismatch silently ignores, and the active
segment is no longer searched before INSERT: its UNIQUE indexes reject a stored
identity, which is then read back for replay or conflict handling.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from agent_rocko import observability
from agent_rocko.observability import (
    ObservabilityAuthority,
    ObservabilityConflict,
    ObservabilityEvent,
)


SOURCE_ID = "test-collector"


def _event(event_id: str, cursor: str, *, observed_at_ns: int = 1_000, outcome: str = "completed"):
    return ObservabilityEvent(
        schema_version=1,
        event_id=event_id,
        occurred_at_ns=observed_at_ns,
        observed_at_ns=observed_at_ns,
        domain="metering",
        event_type="model.usage",
        source_id=SOURCE_ID,
        source_cursor=cursor,
        identities={"request_id": "request-w10"},
        dimensions={"usage_scope": "model_request"},
        measures={},
        outcome=outcome,
        confidence="verified",
        redaction_policy="agent-rocko.content-free-observability/1",
    )


class Wave10ObservabilityPerfTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _authority(self, path, **options) -> ObservabilityAuthority:
        authority = ObservabilityAuthority(path, **options)
        # Runs before the directory cleanup (LIFO); a background filter build may still
        # be writing a sidecar, so it is waited for first.
        self.addCleanup(authority.close)
        self.addCleanup(authority._wait_for_frozen_filters)
        return authority

    def _frozen_store(self, name: str = "events.sqlite3", **options) -> ObservabilityAuthority:
        """main frozen (2 rows), obs1 active (1 row)."""
        authority = self._authority(
            self.root / name, max_events=2, max_segments=4, keep_writer_open=True, **options
        )
        for index in range(3):
            authority.append(_event(f"e{index}", f"c{index}"))
        self.assertEqual(authority.storage()["segment_count"], 2)
        return authority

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

    # -- 1. pragmas ------------------------------------------------------------

    def test_writer_cache_and_mmap_keep_durability(self) -> None:
        authority = self._authority(self.root / "events.sqlite3")
        with authority._connection() as connection:
            self.assertEqual(connection.execute("PRAGMA cache_size").fetchone()[0], -65536)
            mmap_size = connection.execute("PRAGMA mmap_size").fetchone()[0]
            if os.name == "nt":
                self.assertEqual(mmap_size, 0)
            else:
                self.assertIn(mmap_size, (0, 268435456))  # 0 only if SQLite was built without mmap.
            self.assertEqual(str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower(), "persist")
            self.assertEqual(connection.execute("PRAGMA synchronous").fetchone()[0], 3)  # EXTRA
            self.assertEqual(connection.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            self.assertEqual(connection.execute("PRAGMA trusted_schema").fetchone()[0], 0)

    def test_attached_active_segment_gets_the_writer_cache(self) -> None:
        authority = self._frozen_store()
        connection = authority._writer_conn
        self.assertIsNotNone(connection)
        self.assertEqual(connection.execute("PRAGMA obs1.cache_size").fetchone()[0], -65536)
        authority.close()

    # -- 2. deterministic hashes and the persisted filter ---------------------

    def test_identity_keys_are_stable_across_processes(self) -> None:
        here = observability._identity_keys("event-a", "source-a", "cursor-a")
        code = (
            "import sys;"
            "sys.path.insert(0, sys.argv[1]);"
            "from agent_rocko.observability import _identity_keys;"
            "print(*_identity_keys('event-a','source-a','cursor-a'))"
        )
        source_root = str(Path(observability.__file__).resolve().parents[1])
        for seed in ("12345", "98765"):
            environment = dict(os.environ, PYTHONHASHSEED=seed)
            output = subprocess.run(
                [sys.executable, "-B", "-c", code, source_root],
                env=environment, capture_output=True, text=True, check=True, timeout=120,
            ).stdout.split()
            self.assertEqual(tuple(int(value) for value in output), here)
        for key in here:
            self.assertTrue(-(2**63) <= key < 2**63)
        # Length prefixes: moving a boundary between parts changes the hash.
        self.assertNotEqual(
            observability._identity_hash(b"source", "ab", "c"),
            observability._identity_hash(b"source", "a", "bc"),
        )
        self.assertNotEqual(
            observability._identity_hash(b"event_id", "x"),
            observability._identity_hash(b"source", "x"),
        )

    def _built_sidecar(self) -> tuple[ObservabilityAuthority, Path]:
        authority = self._frozen_store()
        authority.append(_event("e3", "c3"))  # Searches frozen main, schedules its filter.
        authority._wait_for_frozen_filters()
        sidecar = Path(f"{authority.database_path}.idfilter")
        self.assertTrue(sidecar.is_file())
        authority.close()
        return authority, sidecar

    def test_restart_loads_the_sidecar_without_scanning_frozen_main(self) -> None:
        authority, _sidecar = self._built_sidecar()
        restarted = self._authority(
            authority.database_path, max_events=2, max_segments=4, keep_writer_open=True
        )
        self.assertFalse(restarted._frozen_filters)  # Nothing is loaded at construction.
        statements: list[str] = []
        with self._traced(restarted, statements):
            restarted.append(_event("fresh", "fresh-c"))
            self.assertIn(str(restarted.database_path), restarted._frozen_filters)
            self.assertFalse(restarted._filter_threads)  # No background scan was needed.
            self.assertFalse(
                [sql for sql in statements if sql.startswith("SELECT * FROM main.observability_events")]
            )
            # A frozen duplicate is still found exactly, by either identity.
            restarted._recent_identities.clear()
            with self.assertRaises(ObservabilityConflict):
                restarted.append(_event("e0", "another-cursor"))
            with self.assertRaises(ObservabilityConflict):
                restarted.append(_event("another-id", "c1"))

    def test_damaged_or_mismatched_sidecar_falls_back_to_sqlite(self) -> None:
        authority, sidecar = self._built_sidecar()
        original = sidecar.read_bytes()
        variants = {
            "flipped payload byte": original[:-40] + bytes([original[-40] ^ 1]) + original[-39:],
            "truncated": original[:-1],
            "bad magic": b"X" + original[1:],
            "empty": b"",
        }
        for label, data in variants.items():
            with self.subTest(label):
                sidecar.write_bytes(data)
                restarted = self._authority(
                    authority.database_path, max_events=2, max_segments=4, keep_writer_open=True
                )
                with restarted._lock:
                    connection, tables = restarted._begin_write(restarted._writer())
                    try:
                        keys = observability._identity_keys("absent", SOURCE_ID, "absent")
                        # Unusable sidecar: "maybe" (search SQLite) and a rebuild is scheduled.
                        self.assertTrue(restarted._frozen_may_contain(connection, "main", keys))
                    finally:
                        connection.execute("ROLLBACK")
                restarted._wait_for_frozen_filters()
                restarted.close()
                # The rebuild rewrote a valid sidecar.
                self.assertEqual(sidecar.read_bytes()[:9], b"AROBSFLT\x01")
        # A sidecar for another generation is refused by the decoder.
        status = os.stat(authority.database_path)
        token = (status.st_dev, status.st_ino, 2, status.st_size)
        self.assertIsNone(
            observability._load_frozen_filter_sidecar(
                str(authority.database_path), token=token, generation="obs-gen-other", segment_id=0
            )
        )
        self.assertIsNone(
            observability._load_frozen_filter_sidecar(
                str(authority.database_path), token=token,
                generation=authority.generation(), segment_id=1,
            )
        )
        self.assertIsNotNone(
            observability._load_frozen_filter_sidecar(
                str(authority.database_path), token=token,
                generation=authority.generation(), segment_id=0,
            )
        )

    def test_codec_rejects_tampering_and_round_trips(self) -> None:
        from array import array

        hashes = array("q", sorted([5, -3, 2**63 - 1, -(2**63)]))
        binding = dict(generation="g", segment_id=3, top_sequence=9, st_size=4096)
        data = observability._encode_frozen_filter_sidecar(hashes, **binding)
        self.assertEqual(observability._decode_frozen_filter_sidecar(data, **binding), hashes)
        for key, value in (("generation", "h"), ("segment_id", 2), ("top_sequence", 10), ("st_size", 1)):
            self.assertIsNone(observability._decode_frozen_filter_sidecar(data, **{**binding, key: value}))
        unsorted = observability._encode_frozen_filter_sidecar(array("q", [2, 1]), **binding)
        self.assertIsNone(observability._decode_frozen_filter_sidecar(unsorted, **binding))

    def test_read_only_authority_never_writes_or_deletes_sidecars(self) -> None:
        authority, sidecar = self._built_sidecar()
        sidecar.unlink()
        reader = self._authority(
            authority.database_path, max_events=2, max_segments=4, keep_writer_open=True,
            read_only=True,
        )
        reader.append(_event("ro-1", "ro-c1"))
        reader._wait_for_frozen_filters()
        self.assertIn(str(reader.database_path), reader._frozen_filters)  # Built in memory only.
        self.assertFalse(sidecar.exists())
        sidecar.write_bytes(b"keep")
        reader.clear_frozen_filter_sidecars()
        self.assertEqual(sidecar.read_bytes(), b"keep")
        reader.close()
        leftovers = [item.name for item in sidecar.parent.iterdir() if item.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    # -- 3. active segment: no pre-insert lookup, exact replay/conflict --------

    def test_active_segment_is_not_searched_before_insert(self) -> None:
        authority = self._authority(self.root / "events.sqlite3", keep_writer_open=True)
        statements: list[str] = []
        with self._traced(authority, statements):
            stored = authority.append(_event("a1", "ac1"))
            lookups = [sql for sql in statements if "WHERE event_id=" in sql or "source_cursor=" in sql]
            self.assertEqual(lookups, [])
            authority._recent_identities.clear()
            self.assertEqual(authority.append(_event("a1", "ac1")), stored)
            with self.assertRaises(ObservabilityConflict):
                authority.append(_event("a1", "ac1", outcome="failed"))
            with self.assertRaises(ObservabilityConflict):
                authority.append(_event("a1", "other-cursor"))
            with self.assertRaises(ObservabilityConflict):
                authority.append(_event("other-id", "ac1"))
        self.assertEqual([event["event_id"] for event in authority.query()["events"]], ["a1"])

    def test_batch_replay_and_conflict_roll_back_only_their_own_row(self) -> None:
        authority = self._authority(self.root / "events.sqlite3", keep_writer_open=True)
        with authority.write_batch():
            first = authority.append(_event("b1", "bc1"))
            authority._recent_identities.clear()
            self.assertEqual(authority.append(_event("b1", "bc1")), first)
            with self.assertRaises(ObservabilityConflict):
                authority.append(_event("b1", "bc1", outcome="failed"))
            authority.append(_event("b2", "bc2"))
        self.assertEqual(
            [event["event_id"] for event in authority.query()["events"]], ["b1", "b2"]
        )

    def test_full_active_segment_replay_never_rolls_over(self) -> None:
        authority = self._authority(
            self.root / "events.sqlite3", max_events=2, max_segments=4, keep_writer_open=True
        )
        stored = [authority.append(_event(f"f{index}", f"fc{index}")) for index in range(2)]
        authority._recent_identities.clear()
        # main is at max_events: a replay or conflict must not create obs1.
        self.assertEqual(authority.append(_event("f1", "fc1")), stored[1])
        with self.assertRaises(ObservabilityConflict):
            authority.append(_event("f1", "other-cursor"))
        self.assertEqual(authority.storage()["segment_count"], 1)
        self.assertFalse(authority._segments.path_for(1).exists())

    def test_other_integrity_errors_are_raised_unchanged(self) -> None:
        authority = self._authority(self.root / "events.sqlite3")
        with authority._connection() as connection:
            connection.execute(
                "CREATE TRIGGER reject_event BEFORE INSERT ON observability_events "
                "BEGIN SELECT RAISE(ABORT,'w10-original-error'); END"
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "w10-original-error"):
            authority.append(_event("t1", "tc1"))
        self.assertEqual(authority.query()["events"], [])


if __name__ == "__main__":
    unittest.main()
