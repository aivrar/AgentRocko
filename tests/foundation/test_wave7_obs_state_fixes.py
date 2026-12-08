"""Wave 7: observability lock contention, duplicate lookup and product-state read coalescing."""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import replace

import pytest

import agent_rocko.durable_operation_graph as operation_graph_module
import agent_rocko.observability as observability
import agent_rocko.product_application_services as product_services
import agent_rocko.telemetry_writer as telemetry_writer_module
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.observability import (
    ObservabilityAuthority,
    ObservabilityConflict,
    OperationLogSinkQueue,
)
from agent_rocko.product_application_services import build_core_product_application_services
from agent_rocko.product_operation_contracts import (
    DurableGraphProjectionSource,
    ProductOperationProjectionDirectory,
)
from agent_rocko.product_state import (
    ProductArtifactStoreStateProvider,
    ProductOperationDirectoryStateProvider,
    ProductStateCollectionCancelled,
    ProductStateProjection,
    ProductStateReadRequest,
)
from agent_rocko.telemetry_writer import TelemetryWriter
from tests.foundation.test_durable_operation_graph import _authority, _created
from tests.foundation.test_observability import _event
from tests.foundation.test_product_state import _artifact_store, _directory


# ============================================================================
# observability: lock coordination, COMMIT retry, duplicate lookup
# ============================================================================


def _frozen_main(path, *, rows=40, **options):
    """A store whose main file is full (frozen) and whose obs1 segment is active."""
    authority = ObservabilityAuthority(
        path, max_events=rows, max_segments=4, keep_writer_open=True, **options
    )
    with authority.write_batch():
        for index in range(rows + 1):
            authority.append(_event(f"seed-{index}", f"seed-c{index}"))
    assert authority.storage()["segment_count"] == 2
    return authority


def _authority_sink(authority, prefix):
    def sink(item):
        authority.append(_event(f"{prefix}-{item['n']}", f"{prefix}-c{item['n']}"))

    sink._observability_authority = authority
    return sink


def _all_event_ids(authority):
    ids, after = [], 0
    while True:
        page = authority.query(after_sequence=after, limit=1000)
        ids.extend(event["event_id"] for event in page["events"])
        if not page["has_more"]:
            return ids
        after = page["next_sequence"]


def test_filter_build_writers_and_readers_run_together_without_lock_errors(tmp_path, monkeypatch):
    # Many tiny chunks keep the identity-filter build running beside every writer and reader.
    monkeypatch.setattr(observability, "_FROZEN_FILTER_CHUNK_ROWS", 3)
    authority = _frozen_main(tmp_path / "events.sqlite3", rows=120)
    authority._recent_identities.clear()
    writer = TelemetryWriter(coalesce_seconds=0.01)
    log_queue = OperationLogSinkQueue(_authority_sink(authority, "log"), coalesce_seconds=0.01)
    telemetry = writer.wrap(_authority_sink(authority, "tw"))
    errors: list[BaseException] = []
    stop = threading.Event()

    def guarded(work):
        def run():
            try:
                work()
            except BaseException as error:  # noqa: BLE001 - the test reports every failure.
                errors.append(error)
        return threading.Thread(target=run, daemon=True)

    def direct_writes():
        for index in range(60):
            event = _event(f"direct-{index}", f"direct-c{index}", observed_at_ns=1_000 + index)
            with authority.write_batch():
                first = authority.append(event)
                # Exact replay inside the same batch is idempotent.
                assert authority.append(event) == first

    def reads():
        while not stop.is_set():
            authority.generation()
            authority.collectors()
            authority.query(limit=20)
            authority.snapshot(since_ns=1)

    threads = [guarded(direct_writes), guarded(reads), guarded(reads)]
    for thread in threads:
        thread.start()
    for index in range(60):
        telemetry({"n": index})
        log_queue({"n": index})
    threads[0].join(60)
    assert writer.stop(timeout=30) == 0
    assert log_queue.flush(timeout=30)
    authority._wait_for_frozen_filters(timeout=30)
    stop.set()
    for thread in threads[1:]:
        thread.join(30)
    log_stats = log_queue.close()

    assert errors == []
    assert writer.failed == 0 and writer.written == 60
    assert log_stats["failed"] == 0 and log_stats["written"] == 60
    assert str(authority.database_path) in authority._frozen_filters
    ids = _all_event_ids(authority)
    assert len(ids) == len(set(ids)) == 121 + 60 * 3
    # Idempotency still holds across the frozen main segment and the active one.
    with pytest.raises(ObservabilityConflict):
        authority.append(replace(_event("seed-0", "seed-c0"), outcome="failed"))
    authority.close()


def test_filter_chunks_wait_for_the_store_lock(tmp_path):
    authority = _frozen_main(tmp_path / "events.sqlite3")
    path = str(authority.database_path)
    with authority._lock:
        authority._schedule_frozen_filter(path)
        time.sleep(0.3)
        # The build never reads beside a write transaction: it waits for the lock.
        assert path not in authority._frozen_filters
    authority._wait_for_frozen_filters()
    assert path in authority._frozen_filters
    authority.close()


def test_commit_is_retried_while_a_reader_holds_the_file(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "events.sqlite3", keep_writer_open=True)
    authority.append(_event("first", "first"))
    authority.close()
    original = authority._connection

    @contextmanager
    def impatient():
        with original() as connection:
            connection.execute("PRAGMA busy_timeout=20")
            yield connection

    authority._connection = impatient
    reader = sqlite3.connect(authority.database_path, isolation_level=None, check_same_thread=False)
    reader.execute("BEGIN")
    reader.execute("SELECT COUNT(*) FROM observability_events").fetchone()  # SHARED lock held.
    releaser = threading.Timer(0.5, reader.rollback)
    releaser.start()
    try:
        started = time.monotonic()
        stored = authority.append(_event("second", "second"))
        assert time.monotonic() - started >= 0.3  # It waited for the reader instead of failing.
    finally:
        releaser.join()
        reader.close()
    assert stored["sequence"] == 2
    assert [event["event_id"] for event in authority.query()["events"]] == ["first", "second"]
    authority.close()


def test_commit_gives_up_on_other_errors_and_after_its_bound(monkeypatch):
    class Failing:
        def __init__(self, error):
            self.error, self.calls, self.in_transaction = error, 0, True

        def execute(self, _sql):
            self.calls += 1
            raise self.error

    other = Failing(sqlite3.OperationalError("disk I/O error"))
    with pytest.raises(sqlite3.OperationalError, match="disk"):
        ObservabilityAuthority._commit(other)
    assert other.calls == 1
    monkeypatch.setattr(observability, "_COMMIT_BUSY_RETRY_SECONDS", 0.3)
    locked = Failing(sqlite3.OperationalError("database is locked"))
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        ObservabilityAuthority._commit(locked)
    assert locked.calls >= 2


def test_generation_is_read_once_per_store_file(tmp_path):
    authority = ObservabilityAuthority(tmp_path / "events.sqlite3")
    opened = []
    original = authority._connection

    def counting():
        opened.append(True)
        return original()

    authority._connection = counting
    first = authority.generation()
    assert authority.generation() == first
    assert len(opened) <= 1


def test_duplicate_lookup_uses_two_point_queries_on_unique_indexes(tmp_path):
    authority = _frozen_main(tmp_path / "events.sqlite3", rows=4)
    statements: list[str] = []
    original = authority._connection

    @contextmanager
    def traced():
        with original() as connection:
            connection.set_trace_callback(statements.append)
            yield connection

    authority.close()
    authority._connection = traced
    authority._recent_identities.clear()
    authority.append(_event("fresh", "fresh-c"))
    lookups = [sql for sql in statements if sql.startswith("SELECT * FROM")
               and ("event_id=" in sql or "source_cursor=" in sql)]
    assert lookups and not any(" OR " in sql for sql in lookups)
    with sqlite3.connect(authority.database_path) as db:
        for sql, parameters in (
            ("SELECT * FROM observability_events WHERE event_id=?", ("x",)),
            ("SELECT * FROM observability_events WHERE source_id=? AND source_cursor=?", ("x", "y")),
        ):
            plan = " ".join(row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql, parameters))
            assert "USING INDEX sqlite_autoindex_observability_events" in plan
            assert "MULTI-INDEX OR" not in plan and "SCAN" not in plan
    authority.close()


@pytest.mark.parametrize("built", [False, True])
def test_duplicates_are_found_by_either_identity_in_both_segments(tmp_path, built):
    authority = _frozen_main(tmp_path / "events.sqlite3", rows=4)
    seeded_frozen = authority.query(limit=1)["events"][0]  # In main (frozen).
    active = authority.append(_event("active-1", "active-c1"))  # In obs1 (active).
    if built:
        authority._schedule_frozen_filter(str(authority.database_path))
        authority._wait_for_frozen_filters()
        assert str(authority.database_path) in authority._frozen_filters
    authority._recent_identities.clear()
    for stored in (seeded_frozen, active):
        replay = _event(stored["event_id"], stored["source_cursor"],
                        observed_at_ns=stored["observed_at_ns"])
        assert authority.append(replay) == stored
        with pytest.raises(ObservabilityConflict):
            authority.append(_event(stored["event_id"], "a-new-cursor"))
        with pytest.raises(ObservabilityConflict):
            authority.append(_event("a-new-event-id", stored["source_cursor"]))
    authority.close()


# ============================================================================
# telemetry writer: bounded retry of a batch refused by a locked store
# ============================================================================


class _LockedOnce:
    """A write_batch() whose commit is refused as locked the first `failures` times."""

    def __init__(self, failures, error=None):
        self.failures = failures
        self.error = error or sqlite3.OperationalError("database is locked")
        self.saved: list[int] = []
        self.pending: list[int] = []

    @contextmanager
    def write_batch(self):
        state = {"in_tx": True, "committed": 0, "uncommitted": 0}
        self.pending = []
        yield state
        if self.failures:
            self.failures -= 1
            raise self.error
        self.saved.extend(self.pending)
        state["committed"] += state["uncommitted"]
        state["uncommitted"] = 0


def _store_sink(store):
    def sink(item):
        store.pending.append(item["n"])

    sink._observability_authority = store
    return sink


def test_a_batch_refused_as_locked_is_written_again(monkeypatch):
    monkeypatch.setattr(telemetry_writer_module, "RETRY_SECONDS", 0.01)
    store = _LockedOnce(failures=1)
    writer = TelemetryWriter(coalesce_seconds=0.05)
    emit = writer.wrap(_store_sink(store))
    for index in range(5):
        emit({"n": index})
    assert writer.stop() == 0
    assert store.saved == [0, 1, 2, 3, 4]
    assert writer.written == 5 and writer.failed == 0


@pytest.mark.parametrize("error", [
    sqlite3.OperationalError("database is locked"),  # Locked more often than the retries allow.
    sqlite3.OperationalError("disk I/O error"),  # Not a transient lock: no retry.
])
def test_retries_are_bounded_and_only_for_lock_errors(monkeypatch, error):
    monkeypatch.setattr(telemetry_writer_module, "RETRY_SECONDS", 0.01)
    store = _LockedOnce(failures=10, error=error)
    writer = TelemetryWriter(coalesce_seconds=0.05)
    emit = writer.wrap(_store_sink(store))
    for index in range(3):
        emit({"n": index})
    assert writer.stop() == 0
    assert store.saved == [] and writer.failed == 3 and writer.written == 0
    expected_attempts = 1 + telemetry_writer_module.BUSY_RETRIES if "locked" in str(error) else 1
    assert 10 - store.failures == expected_attempts


# ============================================================================
# product state: single-flight coalescing, bounded poll reuse, incremental graph reads
# ============================================================================


class _GatedOperations(ProductOperationDirectoryStateProvider):
    """The real operation provider, counting reads; it can hold one until released."""

    def __init__(self, directory):
        super().__init__(directory)
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def read_operations(self, **kwargs):
        self.calls += 1
        self.entered.set()
        assert self.release.wait(10)
        return super().read_operations(**kwargs)


def _gated_projection(tmp_path):
    operations = _GatedOperations(_directory("operation-a"))
    projection = ProductStateProjection(
        operations, ProductArtifactStoreStateProvider(_artifact_store(tmp_path, 1))
    )
    return projection, operations


def _start(target):
    box: dict[str, object] = {}

    def run():
        try:
            box["value"] = target()
        except BaseException as error:  # noqa: BLE001 - returned to the test.
            box["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


POLL = 30.0  # A page-timer poll's max_age_seconds.


def _until_true(check, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


def test_concurrent_identical_reads_share_one_collection(tmp_path):
    projection, operations = _gated_projection(tmp_path)
    operations.release.clear()
    leader, leader_box = _start(projection.read_shared)
    assert operations.entered.wait(5)
    # Polls join the collection in flight (a default read would collect afresh).
    joiners = [_start(lambda: projection.read_shared(max_age_seconds=POLL)) for _ in range(4)]
    time.sleep(0.1)
    operations.release.set()
    for thread, _box in (leader, leader_box), *joiners:
        thread.join(10)
    results = [leader_box["value"], *(box["value"] for _thread, box in joiners)]
    assert operations.calls == 1
    assert all(result is results[0] for result in results)
    # A different request is a different collection.
    projection.read_shared(ProductStateReadRequest(operations_limit=7))
    assert operations.calls == 2


def test_a_cancelled_joiner_leaves_at_once_and_the_collection_continues(tmp_path):
    projection, operations = _gated_projection(tmp_path)
    operations.release.clear()
    leader, leader_box = _start(projection.read_shared)
    assert operations.entered.wait(5)
    cancelled = threading.Event()
    joiner, joiner_box = _start(
        lambda: projection.read_shared(
            cancellation_requested=cancelled.is_set, max_age_seconds=POLL
        )
    )
    time.sleep(0.05)
    cancelled.set()
    joiner.join(5)
    assert isinstance(joiner_box.get("error"), ProductStateCollectionCancelled)
    assert leader.is_alive()
    operations.release.set()
    leader.join(10)
    assert leader_box["value"].operations.operations[0].operation_id == "operation-a"


def test_the_collection_outlives_a_cancelled_leader_while_others_wait(tmp_path):
    projection, operations = _gated_projection(tmp_path)
    operations.release.clear()
    leader_cancelled = threading.Event()
    leader, leader_box = _start(
        lambda: projection.read_shared(cancellation_requested=leader_cancelled.is_set)
    )
    assert operations.entered.wait(5)
    joiner, joiner_box = _start(lambda: projection.read_shared(max_age_seconds=POLL))
    time.sleep(0.05)
    leader_cancelled.set()
    operations.release.set()
    for thread in (leader, joiner):
        thread.join(10)
    # The waiting caller still gets its snapshot; the collection ran once.
    assert joiner_box["value"].operations.operations[0].operation_id == "operation-a"
    assert operations.calls == 1
    # The cancelled leader does not receive the snapshot it kept collecting for others.
    assert isinstance(leader_box.get("error"), ProductStateCollectionCancelled)
    assert "value" not in leader_box
    # The result still serves later polls.
    assert projection.read_shared(max_age_seconds=POLL) is joiner_box["value"]
    assert operations.calls == 1


def test_a_waiter_cancelled_as_the_collection_completes_is_not_given_the_snapshot(tmp_path):
    projection, operations = _gated_projection(tmp_path)
    operations.release.clear()
    leader, leader_box = _start(projection.read_shared)
    assert operations.entered.wait(5)
    cancelled = threading.Event()
    # Cancelled only once the collection is done: the wait loop never sees it while waiting.
    joiner, joiner_box = _start(
        lambda: projection.read_shared(
            cancellation_requested=lambda: cancelled.is_set(), max_age_seconds=POLL
        )
    )
    with projection._shared_lock:
        shared = projection._shared_reads[(ProductStateReadRequest(), None)]
    _until_true(lambda: len(shared.waiters) == 2)
    original_set = shared.done.set

    def set_then_cancel():
        cancelled.set()
        original_set()

    shared.done.set = set_then_cancel
    operations.release.set()
    for thread in (leader, joiner):
        thread.join(10)
    assert leader_box["value"].operations.operations[0].operation_id == "operation-a"
    assert isinstance(joiner_box.get("error"), ProductStateCollectionCancelled)
    assert operations.calls == 1


def test_a_collection_everyone_abandoned_stops_and_the_next_read_collects_again(tmp_path):
    projection, operations = _gated_projection(tmp_path)
    operations.release.clear()
    cancelled = threading.Event()
    leader, leader_box = _start(
        lambda: projection.read_shared(cancellation_requested=cancelled.is_set)
    )
    assert operations.entered.wait(5)
    cancelled.set()
    operations.release.set()
    leader.join(10)
    assert isinstance(leader_box.get("error"), ProductStateCollectionCancelled)
    assert projection.read_shared().operations.operations
    assert operations.calls == 2


def test_completed_snapshots_are_reused_only_when_a_caller_allows_it(tmp_path):
    projection, operations = _gated_projection(tmp_path)
    first = projection.read_shared()
    # Default: a read that starts after the last one finished always collects again.
    second = projection.read_shared()
    assert second is not first and operations.calls == 2
    reused = projection.read_shared(max_age_seconds=2.0)
    assert operations.calls == 2 and reused is second
    # Plain read() never shares.
    projection.read()
    assert operations.calls == 3
    with pytest.raises(ValueError):
        projection.read_shared(max_age_seconds=-1)


class _MutableOperations(ProductOperationDirectoryStateProvider):
    """Reads the directory current when a read starts; only the first read is held."""

    def __init__(self):
        super().__init__(_directory("operation-a"))
        self.calls = 0
        self.entered = threading.Event()
        self.hold = threading.Event()

    def read_operations(self, **kwargs):
        directory = self._directory
        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            assert self.hold.wait(10)
        return ProductOperationDirectoryStateProvider(directory).read_operations(**kwargs)


def _operation_ids(snapshot):
    return [operation.operation_id for operation in snapshot.operations.operations]


def test_a_default_read_never_joins_an_older_poll_and_its_result_serves_later_polls(tmp_path):
    operations = _MutableOperations()
    projection = ProductStateProjection(
        operations, ProductArtifactStoreStateProvider(_artifact_store(tmp_path, 1))
    )
    old_poll, old_box = _start(lambda: projection.read_shared(max_age_seconds=POLL))
    assert operations.entered.wait(5)
    operations._directory = _directory("operation-a", "operation-b")  # A change after the poll began.
    fresh = projection.read_shared()  # Started after the change: it must see it.
    assert _operation_ids(fresh) == ["operation-a", "operation-b"]
    assert operations.calls == 2 and old_poll.is_alive()
    # A poll now reuses the newer snapshot instead of joining the older collection.
    assert projection.read_shared(max_age_seconds=POLL) is fresh
    operations.hold.set()
    old_poll.join(10)
    assert _operation_ids(old_box["value"]) == ["operation-a"]
    # The older poll finishing later does not replace the newer result.
    assert projection.read_shared(max_age_seconds=POLL) is fresh
    assert operations.calls == 2
    assert projection._shared_reads == {}


def test_polls_may_join_a_default_read_in_flight(tmp_path):
    projection, operations = _gated_projection(tmp_path)
    operations.release.clear()
    leader, leader_box = _start(projection.read_shared)
    assert operations.entered.wait(5)
    poll, poll_box = _start(lambda: projection.read_shared(max_age_seconds=POLL))
    time.sleep(0.1)
    operations.release.set()
    for thread in (leader, poll):
        thread.join(10)
    assert poll_box["value"] is leader_box["value"]
    assert operations.calls == 1


def test_only_page_timer_polls_may_reuse_a_recent_snapshot(tmp_path, monkeypatch):
    projection, operations = _gated_projection(tmp_path)
    registry = build_core_product_application_services(
        lambda: {"status": "ready"},
        operation_directory=_directory("operation-a"),
        artifact_store=_artifact_store(tmp_path / "service", 1),
        product_state_projection=projection,
    )
    polls: set[str] = set()
    monkeypatch.setattr(product_services, "_page_poll", lambda context: context.request_id in polls)

    def invoke(request_id):
        context = ApplicationServiceContext(
            request_id, ApplicationPrincipal("operator-one", "http", ("product-state:read",), True, True)
        )
        result = registry.invoke("product.state", context, {})
        assert result.status == 200, result.as_dict()
        return result

    invoke("click-1")
    invoke("click-2")
    assert operations.calls == 2  # A person's reads always collect.
    polls.add("poll-1")
    invoke("poll-1")
    assert operations.calls == 2  # A poll right after reuses the snapshot.


def test_product_state_reads_the_graph_stream_only_from_its_verified_head(tmp_path, monkeypatch):
    graph = _authority(tmp_path)
    snapshot = _created(graph)
    snapshot = graph.steer(
        "w7-steer", "Keep the product-state read incremental.",
        expected_operation_revision=snapshot.revision, observed_at_ns=101,
        command_id="w7-steer-operation",
    ).snapshot
    monkeypatch.setattr(operation_graph_module, "DURABLE_OPERATION_EVENT_PAGE_SIZE", 1)
    reader = _authority(tmp_path)
    reads: list[int] = []
    read_page = reader.event_store.read_stream_page

    def recording(stream_id, *, after_sequence=0, limit=1_000):
        reads.append(after_sequence)
        return read_page(stream_id, after_sequence=after_sequence, limit=limit)

    monkeypatch.setattr(reader.event_store, "read_stream_page", recording)
    directory = ProductOperationProjectionDirectory((DurableGraphProjectionSource(reader),))
    projection = ProductStateProjection(
        ProductOperationDirectoryStateProvider(directory),
        ProductArtifactStoreStateProvider(_artifact_store(tmp_path, 0)),
    )
    first = projection.read_shared()
    assert reads[0] == 0 and first.operations.operations[0].source_revision == snapshot.revision
    head = reader._cached_stream_sequence
    assert head > 1
    reads.clear()
    assert projection.read_shared().operations.operations == first.operations.operations
    assert reads == [head]  # Unchanged head: no replay from 0.
    updated = graph.bind_checkpoint(
        "w7-checkpoint", expected_operation_revision=snapshot.revision,
        observed_at_ns=102, command_id="w7-bind-checkpoint",
    ).snapshot
    reads.clear()
    advanced = projection.read_shared()
    assert advanced.operations.operations[0].source_revision == updated.revision
    assert reads and min(reads) == head  # Only the new events are read.
