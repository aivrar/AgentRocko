"""Wave 10 Lane 4: cold UI open must not stall on transcript or product-state reads.

``OrchestratorFabric.transcript()`` reads one pinned SQLite snapshot, takes the
stream head without touching event #1 when the store offers a head lookup, and
fetches every selected turn's correlation in one batch when the store offers
one, with identical output either way. ``ProductOperationDirectoryStateProvider``
serves an unchanged terminal operation from a persisted summary bound to its
exact (operation_id, stream_id, stream_sequence, stream_head_hash), and falls
back to a full replay on any mismatch or damage.
"""

from __future__ import annotations

import errno
import gc
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

from agent_rocko import product_state as product_state_module
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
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
    HarnessStreamReadCancelled,
    session_stream_id,
)
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.product_operation_contracts import (
    DurableGraphProjectionSource,
    ProductOperationProjectionDirectory,
)
from agent_rocko.product_state import (
    ProductOperationDirectoryStateProvider,
    ProductStateCollectionCancelled,
)
from agent_rocko.resource_contracts import ResourceVector

SESSION = SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "session-1")


# --------------------------------------------------------------------------
# transcript(): one snapshot, head lookup and batched correlations
# --------------------------------------------------------------------------


class _StoreView:
    """Counts the calls transcript() makes; hides the optional Wave 10 methods."""

    def __init__(self, store: HarnessEventStore, *, snapshot: bool = True) -> None:
        self._store = store
        self.snapshot_entries = 0
        self.depth = 0
        self.head_probes = 0
        self.correlation_reads: list[str] = []
        self.unpinned_reads = 0
        if snapshot:
            self.read_snapshot = self._read_snapshot

    @contextmanager
    def _read_snapshot(self):
        self.snapshot_entries += 1
        with self._store.read_snapshot():
            self.depth += 1
            try:
                yield
            finally:
                self.depth -= 1

    def _note(self) -> None:
        if self.depth == 0:
            self.unpinned_reads += 1

    def read_stream_page(self, stream_id, *, after_sequence=0, limit=1_000):
        self._note()
        if after_sequence == 0 and limit == 1:
            self.head_probes += 1
        return self._store.read_stream_page(stream_id, after_sequence=after_sequence, limit=limit)

    def read_stream_events_by_type(self, stream_id, event_type, **values):
        self._note()
        return self._store.read_stream_events_by_type(stream_id, event_type, **values)

    def read_correlation(self, stream_id, correlation_id, *, limit):
        self._note()
        self.correlation_reads.append(correlation_id)
        return self._store.read_correlation(stream_id, correlation_id, limit=limit)


class _BatchedStoreView(_StoreView):
    """Adds the descriptor head lookup and the batched correlation read."""

    def __init__(self, store: HarnessEventStore) -> None:
        super().__init__(store)
        self.head_lookups = 0
        self.batches: list[tuple[tuple[str, ...], dict]] = []

    def read_stream_head(self, stream_id):
        self._note()
        self.head_lookups += 1
        page = self._store.read_stream_page(stream_id, after_sequence=0, limit=1)
        return None if page.stream_sequence == 0 else (page.stream_sequence, page.stream_head_hash)

    def read_correlations(self, stream_id, correlation_ids, *, limit_per_correlation=256, cancel_check=None):
        self._note()
        ids = tuple(correlation_ids)
        self.batches.append((ids, {"cancel_check": cancel_check, "limit": limit_per_correlation}))
        return {
            correlation_id: self._store.read_correlation(stream_id, correlation_id, limit=limit_per_correlation)
            for correlation_id in ids
        }


class _Capsule:
    def __init__(self) -> None:
        self.capsule_id = "rocko"
        self.session = SESSION


class _TranscriptHost:
    """The parts of OrchestratorFabric transcript() uses, with its real methods."""

    transcript = OrchestratorFabric.transcript
    _project_chat_turn = OrchestratorFabric._project_chat_turn
    _chat_turn = OrchestratorFabric.__dict__["_chat_turn"]
    _transcript_metadata = OrchestratorFabric.__dict__["_transcript_metadata"]
    master_capsule_id = "rocko"

    def __init__(self, event_store) -> None:
        self.event_store = event_store

    def _chat_capsule(self, capsule_id):
        assert capsule_id == "rocko"
        return _Capsule()

    def first_chat_available(self):
        return False

    def chat_setup_message(self, capsule):
        return None


def _append(store, stream_id, index, request_id, event_type, payload):
    store.append_command(
        command_id=f"cmd-{index}",
        command={"index": index},
        stream_id=stream_id,
        stream_kind="session",
        session=SESSION,
        operation_id=None,
        correlation_id=request_id,
        events=(HarnessEventSpec(event_type, payload, occurred_at_ns=1_000 + index),),
    )


def _chat_store(root: Path) -> HarnessEventStore:
    store = HarnessEventStore(root / "events.sqlite3")
    stream_id = session_stream_id(SESSION)
    index = 0
    for turn in range(7):
        request_id = f"request-{turn}"
        _append(store, stream_id, index, request_id, "chat.user.message", {"content": f"question {turn}"})
        index += 1
        if turn:
            # Late replies land after the next turn's input, as live chats do.
            previous = f"request-{turn - 1}"
            if turn % 3 == 0:
                _append(store, stream_id, index, previous, "model.execution.failed",
                        {"error_code": "provider_error", "error_type": "provider"})
            else:
                _append(store, stream_id, index, previous, "chat.assistant.message",
                        {"content": f"answer {turn - 1}"})
            index += 1
    _append(store, stream_id, index, "request-6", "model.execution.started", {})
    return store


TRANSCRIPT_MODES = (
    {},
    {"limit": 3},
    {"limit": 2, "before_sequence": 9},
    {"after_sequence": 0},
    {"after_sequence": 4, "limit": 2},
    {"model_page": True},
    {"model_page": True, "after_sequence": 0, "limit": 3},
    {"model_page": True, "after_sequence": 5},
    {"view": "metadata"},
)


class TranscriptSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(gc.collect)  # Windows: release dropped sqlite3 connections before their files are removed.
        self.addCleanup(vars(self).pop, "store", None)
        self.store = _chat_store(Path(directory.name))

    def test_fallback_and_batched_reads_match_the_unwrapped_store(self) -> None:
        for mode in TRANSCRIPT_MODES:
            with self.subTest(mode=mode):
                expected = _TranscriptHost(self.store).transcript(capsule_id="rocko", **mode)
                self.assertTrue(expected["turns"])
                legacy = _StoreView(self.store)
                self.assertEqual(_TranscriptHost(legacy).transcript(capsule_id="rocko", **mode), expected)
                batched = _BatchedStoreView(self.store)
                self.assertEqual(_TranscriptHost(batched).transcript(capsule_id="rocko", **mode), expected)
                bare = _StoreView(self.store, snapshot=False)
                self.assertEqual(_TranscriptHost(bare).transcript(capsule_id="rocko", **mode), expected)

    def test_fallback_reads_every_correlation_inside_one_snapshot(self) -> None:
        for mode in TRANSCRIPT_MODES:
            with self.subTest(mode=mode):
                view = _StoreView(self.store)
                _TranscriptHost(view).transcript(capsule_id="rocko", **mode)
                self.assertEqual(view.snapshot_entries, 1)
                self.assertEqual(view.unpinned_reads, 0)
                self.assertEqual(view.head_probes, 1)
                self.assertTrue(view.correlation_reads)
                self.assertEqual(len(view.correlation_reads), len(set(view.correlation_reads)))

    def test_batched_store_uses_one_head_lookup_and_one_correlation_batch(self) -> None:
        for mode in TRANSCRIPT_MODES:
            with self.subTest(mode=mode):
                view = _BatchedStoreView(self.store)
                result = _TranscriptHost(view).transcript(capsule_id="rocko", **mode)
                self.assertEqual(view.snapshot_entries, 1)
                self.assertEqual(view.unpinned_reads, 0)
                self.assertEqual(view.head_probes, 0)
                self.assertEqual(view.head_lookups, 1)
                self.assertEqual(view.correlation_reads, [])
                self.assertEqual(len(view.batches), 1)
                ids, options = view.batches[0]
                self.assertEqual(len(ids), len(set(ids)))
                self.assertGreaterEqual(len(ids), len(result["turns"]))
                self.assertEqual(options["limit"], 256)
                self.assertIsNone(options["cancel_check"])

    def test_store_batched_reads_match_when_the_store_offers_them(self) -> None:
        self.assertTrue(callable(getattr(self.store, "read_correlations", None)))
        view = _StoreView(self.store)
        view.read_stream_head = self.store.read_stream_head
        batches = []

        def read_correlations(stream_id, correlation_ids, **options):
            batches.append(options)
            return self.store.read_correlations(stream_id, correlation_ids, **options)

        view.read_correlations = read_correlations
        for mode in TRANSCRIPT_MODES:
            with self.subTest(mode=mode):
                expected = _TranscriptHost(_StoreView(self.store)).transcript(capsule_id="rocko", **mode)
                batches.clear()
                view.correlation_reads.clear()
                self.assertEqual(_TranscriptHost(view).transcript(capsule_id="rocko", **mode), expected)
                self.assertEqual(view.correlation_reads, [])
                self.assertEqual(len(batches), 1)

    def test_batch_with_a_plain_limit_keyword_receives_the_bound(self) -> None:
        view = _BatchedStoreView(self.store)
        limits = []

        def read_correlations(stream_id, correlation_ids, *, limit):
            limits.append(limit)
            return {item: self.store.read_correlation(stream_id, item, limit=limit) for item in correlation_ids}

        view.read_correlations = read_correlations
        expected = _TranscriptHost(self.store).transcript(capsule_id="rocko")
        self.assertEqual(_TranscriptHost(view).transcript(capsule_id="rocko"), expected)
        self.assertEqual(limits, [256])

    def test_batch_without_optional_keywords_is_called_positionally(self) -> None:
        view = _BatchedStoreView(self.store)
        calls = []

        def read_correlations(stream_id, correlation_ids):
            calls.append(tuple(correlation_ids))
            return {item: self.store.read_correlation(stream_id, item) for item in correlation_ids}

        view.read_correlations = read_correlations
        expected = _TranscriptHost(self.store).transcript(capsule_id="rocko")
        self.assertEqual(_TranscriptHost(view).transcript(capsule_id="rocko"), expected)
        self.assertEqual(len(calls), 1)

    def test_cancel_check_stops_the_read(self) -> None:
        with self.assertRaises(TypeError):
            _TranscriptHost(self.store).transcript(capsule_id="rocko", cancel_check=object())
        view = _StoreView(self.store)
        with self.assertRaises(HarnessStreamReadCancelled):
            _TranscriptHost(view).transcript(capsule_id="rocko", cancel_check=lambda: True)
        self.assertEqual(view.correlation_reads, [])
        # Cancelled between per-turn correlation reads on the fallback path.
        view = _StoreView(self.store)
        checks = []

        def cancel_after_two_reads() -> bool:
            checks.append(None)
            return len(view.correlation_reads) >= 2

        with self.assertRaises(HarnessStreamReadCancelled):
            _TranscriptHost(view).transcript(capsule_id="rocko", cancel_check=cancel_after_two_reads)
        self.assertEqual(len(view.correlation_reads), 2)
        # The batched read receives the same cooperative check.
        batched = _BatchedStoreView(self.store)
        never = lambda: False  # noqa: E731
        _TranscriptHost(batched).transcript(capsule_id="rocko", cancel_check=never)
        self.assertIs(batched.batches[0][1]["cancel_check"], never)


# --------------------------------------------------------------------------
# product state: persisted terminal-operation summaries
# --------------------------------------------------------------------------


def _graph(operation_id: str) -> GlobalWorkGraph:
    request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=f"request-{operation_id}",
        operation_id=operation_id,
        workload_id="inspect",
        workload_kind="model",
        owner_instance_id="child-1",
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(200, 200_000, 1, 0, 0, {}),
        submitted_at_ns=100,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
    )
    return GlobalWorkGraph(
        schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        graph_id=f"graph-{operation_id}",
        revision=1,
        items=(GlobalScheduledWork(request, (), 10, ("inspection-hash",)),),
    )


TERMINAL = ("op-a-cancelled", "op-b-cancelled")
NON_TERMINAL = ("op-c-active", "op-d-paused")
ALL_OPERATIONS = tuple(sorted(TERMINAL + NON_TERMINAL))


class _World:
    """One cold process: fresh stores, authorities, directory and provider."""

    def __init__(self, root: Path, *, read_only: bool = False) -> None:
        self.store = HarnessEventStore(root / "events.sqlite3")
        if read_only:
            self.store.read_only = True
        self.page_reads: list[tuple[str, int, int]] = []
        real_page = self.store.read_stream_page

        def counted_page(stream_id, *, after_sequence=0, limit=1_000):
            self.page_reads.append((stream_id, after_sequence, limit))
            return real_page(stream_id, after_sequence=after_sequence, limit=limit)

        self.store.read_stream_page = counted_page
        self.artifact_reads: dict[str, int] = {}
        self.authorities: dict[str, DurableOperationGraphAuthority] = {}
        for operation_id in ALL_OPERATIONS:
            artifacts = ImmutableHarnessArtifactStore(root / "artifacts")
            real_read = artifacts.read

            def counted_read(artifact, *, _operation_id=operation_id, _read=real_read):
                self.artifact_reads[_operation_id] = self.artifact_reads.get(_operation_id, 0) + 1
                return _read(artifact)

            artifacts.read = counted_read
            self.authorities[operation_id] = DurableOperationGraphAuthority(
                self.store, artifacts, session=SESSION, operation_id=operation_id)
        self.directory = ProductOperationProjectionDirectory(
            tuple(DurableGraphProjectionSource(item) for item in self.authorities.values()))
        self.provider = ProductOperationDirectoryStateProvider(self.directory)

    def read(self, **options):
        return self.provider.read_operations(
            after_operation_id=None, limit=25, observed_at_ns=1, **options)

    def full_replays(self, operation_id: str) -> int:
        stream_id = self.authorities[operation_id].stream_id
        return sum(1 for item in self.page_reads if item[0] == stream_id and item[1] == 0)


def _seed(root: Path) -> None:
    world = _World(root)
    for number, operation_id in enumerate(ALL_OPERATIONS):
        authority = world.authorities[operation_id]
        snapshot = authority.create(
            _graph(operation_id), owner_capsule_id="rocko", created_at_ns=100 + number,
            attached_client_ids=("client-1",), command_id=f"create-{operation_id}",
        ).snapshot
        status = "cancelled" if operation_id in TERMINAL else "paused" if "paused" in operation_id else None
        if status is not None:
            authority.change_status(
                status, expected_operation_revision=snapshot.revision,
                observed_at_ns=200 + number, command_id=f"{status}-{operation_id}")


def _section_dicts(section):
    return (
        [item.as_dict() for item in section.operations],
        [item.as_dict() for item in section.watermark.item_watermarks],
        section.health.as_dict(),
        section.omitted_item_count,
    )


class TerminalSummaryCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(gc.collect)  # Windows: release dropped sqlite3 connections before their files are removed.
        self.root = Path(directory.name)
        _seed(self.root)
        self.cache_path = self.root / "events.terminal-operation-summaries.json"
        self.addCleanup(product_state_module._terminal_cache_files.clear)
        self._new_process()

    def _new_process(self) -> None:
        # Forget in-memory cache controllers, as a restarted server would.
        product_state_module._terminal_cache_files.clear()

    def _baseline(self):
        """Full replay with no cache file at all."""
        saved = self.cache_path.read_bytes() if self.cache_path.exists() else None
        if saved is not None:
            self.cache_path.unlink()
        self._new_process()
        world = _World(self.root, read_only=True)
        result = _section_dicts(world.read())
        if saved is not None:
            self.cache_path.write_bytes(saved)
        self._new_process()
        return result

    def _envelope(self):
        return json.loads(self.cache_path.read_text(encoding="utf-8"))

    def _write_envelope(self, envelope, *, resign: bool = True) -> None:
        if resign:
            body = json.dumps(envelope["entries"], sort_keys=True, separators=(",", ":"),
                              ensure_ascii=True).encode("utf-8")
            envelope["sha256"] = hashlib.sha256(body).hexdigest()
        self.cache_path.write_text(json.dumps(envelope), encoding="utf-8")
        self._new_process()

    def _assert_full_replay(self, world, operation_id) -> None:
        self.assertGreaterEqual(world.full_replays(operation_id), 1)
        self.assertGreaterEqual(world.artifact_reads.get(operation_id, 0), 1)
        self.assertIsNotNone(world.authorities[operation_id].cached_stream_position())

    def _assert_cache_hit(self, world, operation_id) -> None:
        self.assertEqual(world.full_replays(operation_id), 0)
        self.assertEqual(world.artifact_reads.get(operation_id, 0), 0)
        self.assertIsNone(world.authorities[operation_id].cached_stream_position())

    def test_cold_reopen_serves_terminal_summaries_without_replay(self) -> None:
        first = _World(self.root)
        expected_section = first.read()
        expected = _section_dicts(expected_section)
        self.assertEqual([item["operation_id"] for item in expected[0]], list(ALL_OPERATIONS))
        self.assertEqual(sorted(self._envelope()["entries"]), list(TERMINAL))
        self.assertEqual(expected, self._baseline())

        self._new_process()
        cold = _World(self.root)
        section = cold.read()
        self.assertEqual(_section_dicts(section), expected)
        self.assertEqual(section.operations, expected_section.operations)
        self.assertEqual(section.watermark.item_watermarks, expected_section.watermark.item_watermarks)
        for operation_id in TERMINAL:
            self._assert_cache_hit(cold, operation_id)
        for operation_id in NON_TERMINAL:
            self._assert_full_replay(cold, operation_id)

    def test_entries_bind_the_exact_stream_head(self) -> None:
        _World(self.root).read()
        entries = self._envelope()["entries"]
        world = _World(self.root)
        for operation_id in TERMINAL:
            entry = entries[operation_id]
            authority = world.authorities[operation_id]
            self.assertEqual(entry["stream_id"], authority.stream_id)
            self.assertEqual(
                (entry["stream_sequence"], entry["stream_head_hash"]), authority.read_stream_head())
            self.assertEqual(entry["summary"]["event_cursor"], entry["stream_sequence"])
            self.assertEqual(entry["summary"]["state"], "cancelled")

    def test_non_terminal_operations_are_never_cached(self) -> None:
        for _ in range(2):
            self._new_process()
            _World(self.root).read()
            self.assertFalse(set(self._envelope()["entries"]) & set(NON_TERMINAL))

    def test_a_longer_stream_invalidates_its_entry(self) -> None:
        _World(self.root).read()
        old_entry = self._envelope()["entries"]["op-a-cancelled"]
        world = _World(self.root)
        authority = world.authorities["op-a-cancelled"]
        self.store_note(world, authority)
        expected = self._baseline()

        cold = _World(self.root)
        self.assertEqual(_section_dicts(cold.read()), expected)
        self._assert_full_replay(cold, "op-a-cancelled")
        self._assert_cache_hit(cold, "op-b-cancelled")
        new_entry = self._envelope()["entries"]["op-a-cancelled"]
        self.assertEqual(new_entry["stream_sequence"], old_entry["stream_sequence"] + 1)
        self.assertNotEqual(new_entry["stream_head_hash"], old_entry["stream_head_hash"])

        self._new_process()
        again = _World(self.root)
        self.assertEqual(_section_dicts(again.read()), expected)
        self._assert_cache_hit(again, "op-a-cancelled")

    @staticmethod
    def store_note(world, authority) -> None:
        world.store.append_command(
            command_id="note-after-terminal", command={"note": 1}, stream_id=authority.stream_id,
            stream_kind="operation", session=SESSION, operation_id=authority.operation_id,
            correlation_id="note", events=(HarnessEventSpec("test.note", {"note": 1}),))

    def test_a_different_head_hash_invalidates_its_entry(self) -> None:
        expected = _section_dicts(_World(self.root).read())
        envelope = self._envelope()
        envelope["entries"]["op-b-cancelled"]["stream_head_hash"] = "0" * 64
        self._write_envelope(envelope)
        cold = _World(self.root)
        self.assertEqual(_section_dicts(cold.read()), expected)
        self._assert_full_replay(cold, "op-b-cancelled")
        self._assert_cache_hit(cold, "op-a-cancelled")
        # The stale entry is replaced by the verified one.
        self.assertNotEqual(self._envelope()["entries"]["op-b-cancelled"]["stream_head_hash"], "0" * 64)

    def test_an_out_of_band_history_change_invalidates_every_entry(self) -> None:
        expected = _section_dicts(_World(self.root).read())
        old_history = self._envelope()["history"]
        # A direct UPDATE that leaves every stream head as it was still bumps the store's history revision.
        with closing(sqlite3.connect(self.root / "events.sqlite3")) as db, db:
            self.assertGreater(db.execute("UPDATE harness_events SET occurred_at_ns=occurred_at_ns").rowcount, 0)
        self._new_process()
        cold = _World(self.root)
        self.assertEqual(_section_dicts(cold.read()), expected)
        for operation_id in ALL_OPERATIONS:
            self._assert_full_replay(cold, operation_id)
        new_history = self._envelope()["history"]
        self.assertEqual(new_history[:3], old_history[:3])
        self.assertGreater(new_history[3], old_history[3])
        self.assertEqual(sorted(self._envelope()["entries"]), list(TERMINAL))
        self._new_process()
        again = _World(self.root)
        self.assertEqual(_section_dicts(again.read()), expected)
        for operation_id in TERMINAL:
            self._assert_cache_hit(again, operation_id)

    def test_a_different_sequence_or_stream_invalidates_its_entry(self) -> None:
        expected = _section_dicts(_World(self.root).read())
        for field, value in (("stream_sequence", 1), ("stream_id", "operation/" + "f" * 32)):
            with self.subTest(field=field):
                _World(self.root).read()
                envelope = self._envelope()
                envelope["entries"]["op-b-cancelled"][field] = value
                if field == "stream_sequence":
                    envelope["entries"]["op-b-cancelled"]["summary"]["event_cursor"] = value
                self._write_envelope(envelope)
                cold = _World(self.root)
                self.assertEqual(_section_dicts(cold.read()), expected)
                self._assert_full_replay(cold, "op-b-cancelled")

    def test_damaged_cache_files_fail_closed(self) -> None:
        expected = _section_dicts(_World(self.root).read())
        original = self.cache_path.read_bytes()

        def tampered_summary(envelope):
            envelope["entries"]["op-a-cancelled"]["summary"]["job_count"] = 7
            return envelope

        def foreign_projection(envelope):
            envelope["projection"] = "0" * 64
            return envelope

        def future_schema(envelope):
            envelope["schema_version"] = 2
            return envelope

        def extra_field(envelope):
            envelope["entries"]["op-a-cancelled"]["summary"]["secret"] = "x"
            return envelope

        damages = {
            "truncated": lambda: self.cache_path.write_bytes(original[: len(original) // 2]),
            "not_json": lambda: self.cache_path.write_bytes(b"\x00\xffnot json"),
            "not_an_object": lambda: self.cache_path.write_text("[]", encoding="utf-8"),
            "tampered_unsigned": lambda: self._write_envelope(
                tampered_summary(json.loads(original)), resign=False),
            "foreign_projection": lambda: self._write_envelope(foreign_projection(json.loads(original))),
            "future_schema": lambda: self._write_envelope(future_schema(json.loads(original))),
            "extra_field": lambda: self._write_envelope(extra_field(json.loads(original))),
        }
        for name, damage in damages.items():
            with self.subTest(damage=name):
                damage()
                self._new_process()
                cold = _World(self.root)
                section = cold.read()
                self.assertEqual(_section_dicts(section), expected)
                self.assertEqual(section.health.state, "available")
                if name == "extra_field":
                    # Damage to one entry rejects only that entry.
                    self._assert_full_replay(cold, "op-a-cancelled")
                    self._assert_cache_hit(cold, "op-b-cancelled")
                else:
                    for operation_id in ALL_OPERATIONS:
                        self._assert_full_replay(cold, operation_id)
                # The next healthy pass rewrites a valid file.
                self.assertEqual(sorted(self._envelope()["entries"]), list(TERMINAL))
                self.cache_path.write_bytes(original)

    def test_read_only_store_never_writes_a_cache_file(self) -> None:
        world = _World(self.root, read_only=True)
        world.read()
        self.assertFalse(self.cache_path.exists())
        self.assertEqual([path.name for path in self.root.iterdir() if path.name.startswith(".events")], [])

    def test_unwritable_location_never_writes_and_never_fails(self) -> None:
        world = _World(self.root)
        with mock.patch.object(product_state_module.os, "access", return_value=False):
            section = world.read()
        self.assertEqual(section.health.state, "available")
        self.assertFalse(self.cache_path.exists())

    def test_read_only_directory_never_writes_and_never_fails(self) -> None:
        world = _World(self.root)
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0:
            # Directory permissions bind this user: make the directory really read-only.
            mode = self.root.stat().st_mode
            os.chmod(self.root, 0o500)
            try:
                section = world.read()
            finally:
                os.chmod(self.root, mode)
        else:
            # Windows or root: directory permissions do not bind, so the cache's temporary file create fails instead.
            real_open = os.open

            def refuse_cache_temporary(path, *args, **kwargs):
                if os.fspath(path).endswith(".tmp") and self.cache_path.name in os.fspath(path):
                    raise PermissionError("read-only directory")
                return real_open(path, *args, **kwargs)

            with mock.patch.object(product_state_module.os, "open", side_effect=refuse_cache_temporary) as refused:
                section = world.read()
            self.assertTrue(any(os.fspath(call.args[0]).endswith(".tmp") for call in refused.call_args_list))
        self.assertEqual(section.health.state, "available")
        self.assertFalse(self.cache_path.exists())
        self.assertEqual([path.name for path in self.root.iterdir() if path.name.endswith(".tmp")], [])

    def test_fdopen_failure_closes_raw_descriptor(self) -> None:
        history = ["store", 1, 1, 1]
        self.assertIsNotNone(product_state_module._projection_fingerprint())

        def run_with_failing_fdopen(error, action):
            descriptors = []

            def failing_fdopen(descriptor, *args, **kwargs):
                descriptors.append(descriptor)
                raise error

            try:
                with mock.patch.object(product_state_module.os, "fdopen", side_effect=failing_fdopen):
                    action()  # Fails closed: never raises.
                self.assertEqual(len(descriptors), 1)
                with self.assertRaises(OSError) as closed:
                    os.fstat(descriptors[0])
                self.assertEqual(closed.exception.errno, errno.EBADF)
            finally:
                for descriptor in descriptors:
                    try:
                        os.fstat(descriptor)
                    except OSError:
                        continue
                    os.close(descriptor)

        with self.subTest(path="_refresh_locked"):
            self.cache_path.write_bytes(b"{}")
            cache_file = product_state_module._TerminalSummaryCacheFile(self.cache_path)

            def refresh():
                with cache_file._lock:
                    cache_file._refresh_locked()

            run_with_failing_fdopen(IsADirectoryError(errno.EISDIR, "fdopen refused"), refresh)
            self.assertIsNone(cache_file._history)
            self.assertEqual(cache_file._entries, {})

        with self.subTest(path="write"):
            self.cache_path.unlink(missing_ok=True)
            cache_file = product_state_module._TerminalSummaryCacheFile(self.cache_path)
            run_with_failing_fdopen(
                OSError(errno.EIO, "fdopen refused"),
                lambda: cache_file.write({"op-x": {"summary": {}}}, {}, history),
            )
            self.assertFalse(self.cache_path.exists())
            self.assertEqual(cache_file._entries, {})
            self.assertEqual([path.name for path in self.root.iterdir() if path.name.endswith(".tmp")], [])

    def test_cancellation_propagates_for_cached_and_uncached_operations(self) -> None:
        # Cancelled before any operation is verified: no cache file appears.
        with self.assertRaises(ProductStateCollectionCancelled):
            _World(self.root).read(cancellation_requested=_cancel_on_call(2))
        self.assertFalse(self.cache_path.exists())
        # Wave 11: cancelled after op-a is verified: op-a's summary is kept.
        self._new_process()
        with self.assertRaises(ProductStateCollectionCancelled):
            _World(self.root).read(cancellation_requested=_cancel_on_call(3))
        self.assertEqual(set(self._envelope()["entries"]), {"op-a-cancelled"})
        self._new_process()
        _World(self.root).read()
        self.assertTrue(self.cache_path.exists())
        # Checks: page start, then one per operation; op-a is a cache hit, op-c is not.
        for call, label in ((2, "cached op-a"), (4, "uncached op-c")):
            with self.subTest(label=label):
                self._new_process()
                with self.assertRaises(ProductStateCollectionCancelled):
                    _World(self.root).read(cancellation_requested=_cancel_on_call(call))
        # A cancellation raised inside the cache's own head check is never a miss.
        self._new_process()
        world = _World(self.root)

        def cancelled_head(**_options):
            raise ProductStateCollectionCancelled("product-state collection cancelled")

        world.authorities["op-a-cancelled"].read_stream_head = cancelled_head
        with self.assertRaises(ProductStateCollectionCancelled):
            world.read()

    def test_scripted_directories_bypass_the_cache(self) -> None:
        _World(self.root).read()
        world = _World(self.root)

        class _Overridden(ProductOperationProjectionDirectory):
            def snapshot(self, operation_id):
                return super().snapshot(operation_id)

        directory = _Overridden(
            tuple(DurableGraphProjectionSource(item) for item in world.authorities.values()))
        ProductOperationDirectoryStateProvider(directory).read_operations(
            after_operation_id=None, limit=25, observed_at_ns=1)
        for operation_id in ALL_OPERATIONS:
            self._assert_full_replay(world, operation_id)
        # An instance-level override is honoured too.
        patched = _World(self.root)
        real_snapshot = patched.directory.snapshot
        seen = []

        def snapshot(operation_id):
            seen.append(operation_id)
            return real_snapshot(operation_id)

        patched.directory.snapshot = snapshot
        patched.read()
        self.assertEqual(sorted(set(seen)), list(ALL_OPERATIONS))
        for operation_id in ALL_OPERATIONS:
            self._assert_full_replay(patched, operation_id)


def _cancel_on_call(number: int):
    calls = []

    def cancellation_requested() -> bool:
        calls.append(None)
        return len(calls) >= number

    return cancellation_requested


if __name__ == "__main__":
    unittest.main()
