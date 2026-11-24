from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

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
    operation_stream_id,
)
from agent_rocko.product_operation_contracts import (
    MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE,
    PRODUCT_LIFECYCLE_PHASES,
    DurableGraphProjectionSource,
    ProductOperationProjectionDirectory,
    project_durable_operation_graph,
    project_harness_event_page,
    restore_durable_graph_projection_sources,
)
from agent_rocko.resource_contracts import ResourceVector


class _ProjectionSource:
    def __init__(self, operation_id: str) -> None:
        self.operation_id = operation_id

    def snapshot(self):
        return None

    def events(self, *, after_cursor: int, limit: int, generation: str | None):
        raise AssertionError("enumerating operation IDs must not read provider events")


def _authority(tmp_path):
    session = SessionIdentity(
        1,
        "agent_rocko",
        "build-product",
        "instance-product",
        "session-product",
    )
    request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="request-job-1",
        operation_id="operation-product-1",
        workload_id="job-1",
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
        graph_id="graph-product-1",
        revision=1,
        items=(GlobalScheduledWork(request, (), 1, ()),),
    )
    authority = DurableOperationGraphAuthority(
        HarnessEventStore(tmp_path / "events.sqlite3"),
        ImmutableHarnessArtifactStore(tmp_path / "control-artifacts"),
        session=session,
        operation_id="operation-product-1",
    )
    authority.create(
        graph,
        owner_capsule_id="capsule-rocko",
        created_at_ns=100,
        command_id="create-product-operation",
    )
    return authority


def test_durable_graph_projects_full_product_vocabulary_without_owning_state(tmp_path):
    authority = _authority(tmp_path)
    projected = project_durable_operation_graph(authority)

    assert projected is not None
    assert projected.operation_id == "operation-product-1"
    assert projected.source_authority == "durable_operation_graph"
    assert tuple(step.phase for step in projected.lifecycle) == PRODUCT_LIFECYCLE_PHASES
    assert projected.event_cursor == 1
    assert projected.jobs[0].job_id == "job-1"
    assert projected.jobs[0].timeout_truth == "unknown"
    assert "timeout_seconds" not in projected.jobs[0].as_dict()
    assert authority.snapshot().revision == 1
    schema_path = (
        Path(__file__).resolve().parents[2]
        / "contracts"
        / "product"
        / "product-operation-snapshot.schema.json"
    )
    Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8"))).validate(
        projected.as_dict()
    )


def test_product_idempotency_key_is_bounded_control_free_text(tmp_path):
    projected = project_durable_operation_graph(_authority(tmp_path))
    assert projected is not None
    accepted_key = "repeat request / café № 1"
    accepted = replace(projected, idempotency_key=accepted_key)
    schema_path = (
        Path(__file__).resolve().parents[2]
        / "contracts"
        / "product"
        / "product-operation-snapshot.schema.json"
    )

    assert accepted.idempotency_key == accepted_key
    Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8"))).validate(
        accepted.as_dict()
    )
    for rejected_key in ("line\nbreak", "\x00hidden", "é" * 129):
        with pytest.raises(ValueError, match="control-free text"):
            replace(projected, idempotency_key=rejected_key)


def test_event_projection_preserves_cursor_and_replaces_wrong_generation(tmp_path):
    authority = _authority(tmp_path)
    source_page = authority.event_store.read_stream_page(
        authority.stream_id, after_sequence=0, limit=100
    )
    projected = project_harness_event_page(authority, source_page)

    assert projected.after_cursor == 0
    assert projected.next_cursor == 1
    assert projected.events[0].phase == "submit"
    assert projected.events[0].source_event_hash == source_page.events[0].event_hash

    replacement = project_harness_event_page(
        authority,
        source_page,
        requested_generation="gen-wrong",
    )
    assert replacement.events == ()
    assert replacement.replacement_snapshot is not None
    assert replacement.generation != "gen-wrong"


def test_projection_directory_refuses_collisions_and_reads_bounded_events(tmp_path):
    authority = _authority(tmp_path)
    source = DurableGraphProjectionSource(authority)
    directory = ProductOperationProjectionDirectory((source,))

    assert directory.snapshot("operation-product-1").generation.startswith("gen-")
    assert directory.events("operation-product-1", limit=10).next_cursor == 1

    try:
        directory.register(source)
    except ValueError as exc:
        assert "already registered" in str(exc)
    else:
        raise AssertionError("duplicate operation source was accepted")


def test_graph_event_page_uses_cached_head_instead_of_replaying_snapshot(
    monkeypatch, tmp_path
):
    authority = _authority(tmp_path)
    source = DurableGraphProjectionSource(authority)
    snapshot = source.snapshot()
    assert snapshot is not None
    reads = []
    read_stream_page = authority.event_store.read_stream_page

    def recording_read_stream_page(stream_id, *, after_sequence=0, limit=1_000):
        reads.append((after_sequence, limit))
        return read_stream_page(stream_id, after_sequence=after_sequence, limit=limit)

    monkeypatch.setattr(
        authority.event_store, "read_stream_page", recording_read_stream_page
    )

    page = source.events(after_cursor=0, limit=1, generation=snapshot.generation)

    assert page.next_cursor == 1
    assert reads == [(0, 1), (1, 5_000)]


def test_projection_directory_returns_deterministic_keyset_pages():
    operation_ids = (
        "operation-zulu",
        "operation-alpha",
        "operation-mike",
        "operation-bravo",
        "operation-charlie",
    )
    directory = ProductOperationProjectionDirectory(
        tuple(_ProjectionSource(operation_id) for operation_id in operation_ids)
    )

    first = directory.operation_ids(limit=2)
    second = directory.operation_ids(after_operation_id=first[-1], limit=2)
    third = directory.operation_ids(after_operation_id=second[-1], limit=2)
    exhausted = directory.operation_ids(after_operation_id=third[-1], limit=2)

    assert first == ("operation-alpha", "operation-bravo")
    assert second == ("operation-charlie", "operation-mike")
    assert third == ("operation-zulu",)
    assert exhausted == ()
    assert first + second + third == tuple(sorted(operation_ids))
    assert len(set(first + second + third)) == len(operation_ids)


def test_projection_directory_batch_registration_is_atomic_and_indexed():
    sources = tuple(
        _ProjectionSource(f"operation-{index:03d}")
        for index in reversed(range(MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE))
    )
    directory = ProductOperationProjectionDirectory()

    directory.register_many(sources)

    expected = tuple(sorted(source.operation_id for source in sources))
    assert (
        directory.operation_ids(limit=MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE)
        == expected
    )
    directory.register(_ProjectionSource("operation-new"))
    assert directory.operation_ids() == expected
    assert directory.operation_ids(after_operation_id=expected[-1]) == (
        "operation-new",
    )

    conflicting = ProductOperationProjectionDirectory()
    with pytest.raises(ValueError, match="duplicate operation_id"):
        conflicting.register_many(
            (_ProjectionSource("operation-same"), _ProjectionSource("operation-same"))
        )
    assert conflicting.operation_ids() == ()


def test_projection_directory_refuses_oversized_registration_batch():
    directory = ProductOperationProjectionDirectory()
    sources = tuple(
        _ProjectionSource(f"operation-{index:03d}")
        for index in range(MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE + 1)
    )

    with pytest.raises(ValueError, match="registration batch"):
        directory.register_many(sources)

    assert directory.operation_ids() == ()


def test_projection_directory_refuses_membership_beyond_total_bound(monkeypatch):
    monkeypatch.setattr(
        "agent_rocko.product_operation_contracts.MAX_PRODUCT_OPERATION_DIRECTORY_ITEMS",
        2,
    )
    directory = ProductOperationProjectionDirectory(
        (_ProjectionSource("operation-a"), _ProjectionSource("operation-b"))
    )

    with pytest.raises(ValueError, match="directory is full"):
        directory.register(_ProjectionSource("operation-c"))

    assert directory.operation_ids() == ("operation-a", "operation-b")


def test_projection_directory_empty_and_restart_like_reconstruction():
    empty = ProductOperationProjectionDirectory()
    assert empty.operation_ids() == ()
    assert empty.operation_id_page().revision == 0
    assert empty.operation_id_page().generation.startswith("operation-directory:")

    sources = tuple(
        _ProjectionSource(operation_id)
        for operation_id in ("operation-3", "operation-1", "operation-2")
    )
    before_restart = ProductOperationProjectionDirectory(sources)
    after_restart = ProductOperationProjectionDirectory(tuple(reversed(sources)))

    expected = ("operation-1", "operation-2", "operation-3")
    assert before_restart.operation_ids() == expected
    assert after_restart.operation_ids() == expected
    assert (
        before_restart.operation_id_page().generation
        != after_restart.operation_id_page().generation
    )
    assert after_restart.snapshot("operation-2") is None


def test_projection_directory_generation_scopes_page_wide_monotonic_revision():
    sources = tuple(
        _ProjectionSource(operation_id)
        for operation_id in ("operation-c", "operation-a", "operation-b")
    )
    one_batch = ProductOperationProjectionDirectory(
        sources, generation="operation-directory:test-one"
    )
    three_batches = ProductOperationProjectionDirectory(
        generation="operation-directory:test-two"
    )
    for source in reversed(sources):
        three_batches.register(source)

    first_page = one_batch.operation_id_page(limit=2)
    second_page = one_batch.operation_id_page(
        after_operation_id=first_page.operation_ids[-1], limit=2
    )
    reconstructed = three_batches.operation_id_page()

    assert one_batch.operation_id_page().revision == 1
    assert reconstructed.revision == 3
    assert first_page.generation == second_page.generation
    assert first_page.revision == second_page.revision
    assert first_page.generation != reconstructed.generation

    three_batches.register(_ProjectionSource("operation-d"))
    changed = three_batches.operation_id_page()
    assert changed.generation == reconstructed.generation
    assert changed.revision == reconstructed.revision + 1


def test_projection_directory_page_revision_changes_once_per_successful_batch():
    directory = ProductOperationProjectionDirectory()

    initial = directory.operation_id_page(limit=2)
    directory.register_many(
        (
            _ProjectionSource("operation-c"),
            _ProjectionSource("operation-a"),
            _ProjectionSource("operation-b"),
        )
    )
    first = directory.operation_id_page(limit=2)
    second = directory.operation_id_page(
        after_operation_id=first.operation_ids[-1], limit=2
    )

    assert initial.revision == 0
    assert initial.operation_ids == ()
    assert first.revision == second.revision == 1
    assert first.operation_ids + second.operation_ids == (
        "operation-a",
        "operation-b",
        "operation-c",
    )
    with pytest.raises(ValueError, match="already registered"):
        directory.register(_ProjectionSource("operation-a"))
    assert directory.operation_id_page().revision == 1
    directory.register(_ProjectionSource("operation-d"))
    assert directory.operation_id_page().revision == 2


def test_projection_directory_reconciles_interruption_after_commit():
    directory = ProductOperationProjectionDirectory(
        generation="operation-directory:commit-edge"
    )
    source = _ProjectionSource("operation-commit-edge")
    connection = directory._index

    class _CommitInterruptingConnection:
        def __init__(self):
            self.interrupted = False

        def execute(self, sql, parameters=()):
            result = connection.execute(sql, parameters)
            if sql == "COMMIT" and not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt("injected after commit")
            return result

        def executemany(self, sql, parameters):
            return connection.executemany(sql, parameters)

        @property
        def in_transaction(self):
            return connection.in_transaction

    directory._index = _CommitInterruptingConnection()

    with pytest.raises(KeyboardInterrupt, match="injected after commit"):
        directory.register(source)

    page = directory.operation_id_page()
    assert page.generation == "operation-directory:commit-edge"
    assert page.revision == 1
    assert page.operation_ids == ("operation-commit-edge",)
    assert directory._sources["operation-commit-edge"] is source


def test_projection_directory_rolls_back_interruption_before_commit():
    directory = ProductOperationProjectionDirectory()
    connection = directory._index

    class _InsertInterruptingConnection:
        def execute(self, sql, parameters=()):
            return connection.execute(sql, parameters)

        def executemany(self, sql, parameters):
            connection.executemany(sql, parameters)
            raise KeyboardInterrupt("injected before commit")

        @property
        def in_transaction(self):
            return connection.in_transaction

    directory._index = _InsertInterruptingConnection()

    with pytest.raises(KeyboardInterrupt, match="injected before commit"):
        directory.register(_ProjectionSource("operation-rolled-back"))

    assert directory.operation_id_page().revision == 0
    assert directory.operation_ids() == ()
    assert directory._sources == {}


@pytest.mark.parametrize("after_operation_id", ("", "contains space", 7, False))
def test_projection_directory_rejects_invalid_keyset(after_operation_id):
    directory = ProductOperationProjectionDirectory()

    with pytest.raises(ValueError, match="after_operation_id"):
        directory.operation_ids(after_operation_id=after_operation_id)


@pytest.mark.parametrize(
    "limit",
    (0, -1, MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE + 1, True, 1.5, None),
)
def test_projection_directory_rejects_invalid_page_limit(limit):
    directory = ProductOperationProjectionDirectory()

    with pytest.raises(ValueError, match="limit must be between"):
        directory.operation_ids(limit=limit)


def test_projection_directory_concurrent_register_and_enumerate_is_safe():
    directory = ProductOperationProjectionDirectory()
    operation_ids = tuple(f"operation-concurrent-{index:03d}" for index in range(40))
    start = threading.Event()

    def register_partition(partition: tuple[str, ...]) -> None:
        start.wait()
        for operation_id in partition:
            directory.register(_ProjectionSource(operation_id))
            observed = directory.operation_ids(limit=100)
            assert observed == tuple(sorted(observed))
            assert len(observed) == len(set(observed))

    def enumerate_repeatedly() -> None:
        start.wait()
        for _ in range(100):
            observed = directory.operation_ids(limit=100)
            assert observed == tuple(sorted(observed))
            assert len(observed) == len(set(observed))

    partitions = tuple(operation_ids[offset::4] for offset in range(4))
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [
            executor.submit(register_partition, partition) for partition in partitions
        ]
        futures.append(executor.submit(enumerate_repeatedly))
        start.set()
        for future in futures:
            future.result()

    assert directory.operation_ids(limit=100) == operation_ids


def test_durable_graph_sources_restore_without_mixing_model_operation_streams(
    monkeypatch, tmp_path
):
    first = _authority(tmp_path)
    session = first.session
    second_request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="request-job-2",
        operation_id="operation-product-2",
        workload_id="job-2",
        workload_kind="model",
        owner_instance_id="capsule-rocko",
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(100, 1000, 1, 0, 0, {}),
        submitted_at_ns=100,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
    )
    second_graph = GlobalWorkGraph(
        schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        graph_id="graph-product-2",
        revision=1,
        items=(GlobalScheduledWork(second_request, (), 1, ()),),
    )
    second = DurableOperationGraphAuthority(
        first.event_store,
        first.artifact_store,
        session=session,
        operation_id="operation-product-2",
    )
    second.create(
        second_graph,
        owner_capsule_id="capsule-rocko",
        created_at_ns=100,
        command_id="create-product-operation-2",
    )
    model_stream = operation_stream_id(session, "model-turn-one")
    first.event_store.append_command(
        command_id="model-turn-command",
        command={"model_turn": True},
        stream_id=model_stream,
        stream_kind="operation",
        session=session,
        operation_id="model-turn-one",
        correlation_id="model-turn-one",
        events=(HarnessEventSpec("operation.started", {"model_turn": True}),),
    )

    directory = ProductOperationProjectionDirectory()
    batches = []
    register_many = directory.register_many

    def recording_register_many(sources):
        batch = tuple(sources)
        batches.append(batch)
        register_many(batch)

    monkeypatch.setattr(directory, "register_many", recording_register_many)
    restored = restore_durable_graph_projection_sources(
        directory, first.event_store, first.artifact_store
    )

    assert set(restored) == {"operation-product-1", "operation-product-2"}
    assert tuple(len(batch) for batch in batches) == (2,)
    assert directory.operation_ids() == (
        "operation-product-1",
        "operation-product-2",
    )
    assert directory.snapshot("model-turn-one") is None
