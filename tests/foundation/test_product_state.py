from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import pytest

from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import (
    PRODUCT_LIFECYCLE_PHASES,
    ProductError,
    ProductJobSnapshot,
    ProductLifecycleStep,
    ProductOperationProjectionDirectory,
    ProductOperationSnapshot,
)
from agent_rocko.product_state import (
    MAX_PRODUCT_STATE_PAGE_SIZE,
    MAX_PRODUCT_STATE_SUPPLEMENTAL_PROVIDERS,
    ProductArtifactStoreStateProvider,
    ProductOperationDirectoryStateProvider,
    ProductStateCollectionCancelled,
    ProductStateProjection,
    ProductStateProviderHealth,
    ProductStateReadRequest,
)


def _operation(operation_id: str, *, revision: int = 1) -> ProductOperationSnapshot:
    return ProductOperationSnapshot(
        schema_version=1,
        generation=f"gen-{operation_id}",
        operation_id=operation_id,
        owner_id="owner-test",
        source_authority="test-authority",
        source_revision=revision,
        mode="job",
        state="queued",
        phase="submit",
        lifecycle=tuple(
            ProductLifecycleStep(
                phase=phase,
                state="completed" if phase == "submit" else "pending",
                observed_at_ns=1,
            )
            for phase in PRODUCT_LIFECYCLE_PHASES
        ),
        jobs=(),
        idempotency_key=None,
        donor_provenance={},
        final_receipt=None,
        failure=None,
        created_at_ns=1,
        updated_at_ns=revision,
        event_cursor=revision,
    )


class _OperationSource:
    source_authority = "test-authority"

    def __init__(self, operation_id: str, *, broken: bool = False) -> None:
        self.operation_id = operation_id
        self.source_locator = f"locator:{operation_id}"
        self._broken = broken

    def snapshot(self) -> ProductOperationSnapshot:
        if self._broken:
            raise RuntimeError("private donor failure detail")
        return _operation(self.operation_id)

    def events(self, **_kwargs):
        raise AssertionError("aggregate state must not read operation event history")


def _directory(*operation_ids: str) -> ProductOperationProjectionDirectory:
    return ProductOperationProjectionDirectory(
        tuple(_OperationSource(operation_id) for operation_id in operation_ids)
    )


def _artifact_store(tmp_path, count: int) -> ProductArtifactStore:
    store = ProductArtifactStore(tmp_path / "artifacts")
    for index in range(count):
        store.put_bytes(
            f"artifact-{index}".encode(),
            media_type="application/octet-stream",
            producer="product-state-test",
            provenance={"private_source": "must-not-project"},
            metadata={"private_prompt": "must-not-project"},
        )
    return store


def _projection(directory, store, *, clock=lambda: 100):
    return ProductStateProjection(
        ProductOperationDirectoryStateProvider(directory),
        ProductArtifactStoreStateProvider(store),
        clock_ns=clock,
    )


def test_product_state_pages_sources_independently_and_reports_a_vector(tmp_path):
    directory = _directory("operation-z", "operation-a", "operation-m")
    store = _artifact_store(tmp_path, 3)
    projection = _projection(directory, store)

    first = projection.read(
        ProductStateReadRequest(operations_limit=2, artifacts_limit=2)
    )

    assert tuple(item.operation_id for item in first.operations.operations) == (
        "operation-a",
        "operation-m",
    )
    expected_artifact_ids = tuple(
        sorted(item.artifact_id for item in store.enumerate_manifests(limit=3))
    )
    assert (
        tuple(item.artifact_id for item in first.artifacts.artifacts)
        == (expected_artifact_ids[:2])
    )
    assert first.operations.has_more is True
    assert first.artifacts.has_more is True
    assert first.operations.health.as_dict() == {
        "provider_id": "product-operation-directory",
        "state": "available",
        "freshness": "fresh",
        "completeness": "partial",
        "observed_at_ns": 100,
        "safe_error_code": None,
    }
    assert first.health.state == "available"
    assert first.health.completeness == "partial"
    assert tuple(item.provider_id for item in first.vector_watermark.providers) == (
        "product-artifact-store",
        "product-operation-directory",
    )
    operation_watermark = first.vector_watermark.for_provider(
        "product-operation-directory"
    )
    assert operation_watermark is not None
    assert tuple(item.generation for item in operation_watermark.item_watermarks) == (
        "gen-operation-a",
        "gen-operation-m",
    )
    assert tuple(item.sequence for item in operation_watermark.item_watermarks) == (
        1,
        1,
    )
    directory_page = directory.operation_id_page()
    assert operation_watermark.generation == directory_page.generation
    assert operation_watermark.revision == directory_page.revision
    assert operation_watermark.change_token is None
    artifact_watermark = first.vector_watermark.for_provider("product-artifact-store")
    assert artifact_watermark is not None
    assert artifact_watermark.revision == store.enumerate_manifest_page().revision
    serialized = first.as_dict()
    assert serialized["collection"]["cross_provider_atomic"] is False
    assert "cursor" not in serialized
    assert "generation" not in serialized
    encoded = json.dumps(serialized["artifacts"])
    assert "relative_path" not in encoded
    assert "provenance" not in encoded
    assert "metadata" not in encoded
    assert "must-not-project" not in encoded

    second = projection.read(
        ProductStateReadRequest(
            operations_after=first.operations.next_operation_id,
            artifacts_after=first.artifacts.next_artifact_id,
            operations_limit=2,
            artifacts_limit=2,
        )
    )
    assert tuple(item.operation_id for item in second.operations.operations) == (
        "operation-z",
    )
    assert tuple(item.artifact_id for item in second.artifacts.artifacts) == (
        expected_artifact_ids[2],
    )
    assert second.operations.has_more is False
    assert second.artifacts.has_more is False
    assert second.health.completeness == "complete"


def test_vector_watermark_excludes_projection_clock_observation_time(tmp_path):
    now = 100

    def clock():
        nonlocal now
        now += 1
        return now

    projection = ProductStateProjection(
        ProductOperationDirectoryStateProvider(_directory("operation-a")),
        ProductArtifactStoreStateProvider(_artifact_store(tmp_path, 1)),
        clock_ns=clock,
    )

    first = projection.read()
    second = projection.read()

    assert first.collection_completed_at_ns < second.collection_started_at_ns
    assert first.health.observed_at_ns != second.health.observed_at_ns
    assert first.vector_watermark.as_dict() == second.vector_watermark.as_dict()


def test_operation_item_failure_is_omitted_and_reported_without_secret_text(tmp_path):
    directory = ProductOperationProjectionDirectory()
    directory.register(_OperationSource("operation-a", broken=True))
    directory.register(_OperationSource("operation-b"))
    projection = _projection(directory, _artifact_store(tmp_path, 0))

    snapshot = projection.read(
        ProductStateReadRequest(operations_limit=10, artifacts_limit=10)
    )

    assert tuple(item.operation_id for item in snapshot.operations.operations) == (
        "operation-b",
    )
    assert snapshot.operations.omitted_item_count == 1
    assert snapshot.operations.health.state == "partial"
    assert snapshot.operations.health.freshness == "unknown"
    assert snapshot.operations.health.completeness == "partial"
    assert (
        snapshot.operations.health.safe_error_code
        == "product_state.operation_read_failed"
    )
    assert snapshot.health.state == "partial"
    assert "private donor failure detail" not in json.dumps(snapshot.as_dict())


def test_operation_inventory_is_a_least_privilege_summary(tmp_path):
    secret = "PRIVATE caller text, endpoint body, token, prompt, and path"
    failure = ProductError(
        code="test.private_failure",
        message=secret,
        retryable=False,
        details={"private": secret},
    )
    operation_id = "operation-sensitive"
    job = ProductJobSnapshot(
        schema_version=1,
        job_id="job-sensitive",
        operation_id=operation_id,
        owner_id="owner-test",
        source_authority="test-authority",
        source_revision=2,
        state="failed",
        phase="fail",
        attempt=1,
        progress_truth="unknown",
        progress_fraction=None,
        timeout_truth="unknown",
        cancellation_truth="unknown",
        cleanup_truth="unknown",
        resource_request={"private_workspace": secret},
        output_artifact_ids=("artifact-safe",),
        donor_provenance={"private_endpoint": secret},
        failure=failure,
        updated_at_ns=2,
    )
    full_snapshot = replace(
        _operation(operation_id, revision=2),
        state="failed",
        phase="fail",
        jobs=(job,),
        idempotency_key=secret,
        donor_provenance={"private_provenance": secret},
        final_receipt={"private_receipt": secret},
        failure=failure,
    )

    class _SensitiveSource(_OperationSource):
        def snapshot(self):
            return full_snapshot

    directory = ProductOperationProjectionDirectory((_SensitiveSource(operation_id),))
    projected = _projection(directory, _artifact_store(tmp_path, 0)).read(
        ProductStateReadRequest(operations_limit=10, artifacts_limit=10)
    )

    summary = projected.operations.operations[0]
    assert summary.operation_id == operation_id
    assert summary.job_count == 1
    assert summary.failed_job_count == 1
    assert summary.output_artifact_count == 1
    assert summary.failure_code == "test.private_failure"
    encoded = json.dumps(projected.as_dict())
    assert secret not in encoded
    for excluded_field in (
        "idempotency_key",
        "resource_request",
        "donor_provenance",
        "final_receipt",
        "message",
        "details",
    ):
        assert excluded_field not in encoded
    assert directory.snapshot(operation_id).idempotency_key == secret


def test_operation_inventory_checks_cancellation_between_items():
    provider = ProductOperationDirectoryStateProvider(
        _directory("operation-a", "operation-b", "operation-c")
    )
    checks = iter((False, False, True))

    with pytest.raises(ProductStateCollectionCancelled):
        provider.read_operations(
            after_operation_id=None,
            limit=3,
            observed_at_ns=100,
            cancellation_requested=lambda: next(checks),
        )


class _UnavailableOperations:
    provider_id = "unavailable-operations"

    def read_operations(self, **_kwargs):
        raise RuntimeError("private operations exception")


class _UnavailableArtifacts:
    provider_id = "unavailable-artifacts"

    def read_artifacts(self, **_kwargs):
        raise RuntimeError("private artifacts exception")


def test_provider_failure_is_isolated_and_uses_only_safe_codes(tmp_path):
    artifact_provider = ProductArtifactStoreStateProvider(_artifact_store(tmp_path, 1))
    projection = ProductStateProjection(
        _UnavailableOperations(), artifact_provider, clock_ns=lambda: 200
    )

    snapshot = projection.read()

    assert snapshot.operations.health.state == "unavailable"
    assert snapshot.operations.health.freshness == "unknown"
    assert snapshot.operations.health.completeness == "unknown"
    assert (
        snapshot.operations.health.safe_error_code
        == "product_state.operations_unavailable"
    )
    assert snapshot.artifacts.health.state == "available"
    assert snapshot.health.state == "partial"
    assert snapshot.health.safe_error_code == "product_state.partial"
    encoded = json.dumps(snapshot.as_dict())
    assert "private operations exception" not in encoded


def test_all_provider_failures_make_only_the_aggregate_unavailable():
    projection = ProductStateProjection(
        _UnavailableOperations(), _UnavailableArtifacts(), clock_ns=lambda: 300
    )

    snapshot = projection.read()

    assert snapshot.operations.health.state == "unavailable"
    assert snapshot.artifacts.health.state == "unavailable"
    assert snapshot.health == ProductStateProviderHealth(
        provider_id="product-state",
        state="unavailable",
        freshness="unknown",
        completeness="unknown",
        observed_at_ns=300,
        safe_error_code="product_state.unavailable",
    )


def test_maximum_page_overfetch_stays_within_source_bounds(tmp_path):
    operation_ids = tuple(
        f"operation-{index:03d}" for index in range(MAX_PRODUCT_STATE_PAGE_SIZE + 1)
    )
    projection = _projection(_directory(*operation_ids), _artifact_store(tmp_path, 0))

    snapshot = projection.read(
        ProductStateReadRequest(
            operations_limit=MAX_PRODUCT_STATE_PAGE_SIZE,
            artifacts_limit=1,
        )
    )

    assert len(snapshot.operations.operations) == MAX_PRODUCT_STATE_PAGE_SIZE
    assert snapshot.operations.has_more is True
    assert snapshot.operations.health.completeness == "partial"


def test_projection_reads_are_concurrency_safe_and_stably_ordered(tmp_path):
    projection = _projection(
        _directory("operation-c", "operation-a", "operation-b"),
        _artifact_store(tmp_path, 3),
    )

    with ThreadPoolExecutor(max_workers=8) as executor:
        snapshots = tuple(executor.map(lambda _index: projection.read(), range(64)))

    operation_orders = {
        tuple(item.operation_id for item in snapshot.operations.operations)
        for snapshot in snapshots
    }
    artifact_orders = {
        tuple(item.artifact_id for item in snapshot.artifacts.artifacts)
        for snapshot in snapshots
    }
    assert operation_orders == {("operation-a", "operation-b", "operation-c")}
    assert len(artifact_orders) == 1
    assert {snapshot.health.state for snapshot in snapshots} == {"available"}


def test_contracts_are_immutable_and_reject_invalid_limits(tmp_path):
    projection = _projection(_directory("operation-a"), _artifact_store(tmp_path, 1))
    snapshot = projection.read()

    with pytest.raises(FrozenInstanceError):
        snapshot.health.state = "unavailable"
    with pytest.raises(FrozenInstanceError):
        snapshot.operations.operations = ()
    with pytest.raises(ValueError, match="operations_limit"):
        ProductStateReadRequest(operations_limit=0)
    with pytest.raises(ValueError, match="artifacts_limit"):
        ProductStateReadRequest(artifacts_limit=MAX_PRODUCT_STATE_PAGE_SIZE + 1)
    with pytest.raises(ValueError, match="sha256"):
        ProductStateReadRequest(artifacts_after="not-an-artifact")


def test_projection_rejects_duplicate_provider_identity(tmp_path):
    operation_provider = ProductOperationDirectoryStateProvider(_directory())
    artifact_provider = ProductArtifactStoreStateProvider(_artifact_store(tmp_path, 0))
    artifact_provider.provider_id = operation_provider.provider_id

    with pytest.raises(ValueError, match="distinct"):
        ProductStateProjection(operation_provider, artifact_provider)


def test_projection_rejects_unbounded_supplemental_provider_sets(tmp_path):
    supplemental = tuple(
        SimpleNamespace(provider_id=f"provider-{index:03d}")
        for index in range(MAX_PRODUCT_STATE_SUPPLEMENTAL_PROVIDERS + 1)
    )

    with pytest.raises(ValueError, match="provider bound"):
        ProductStateProjection(
            ProductOperationDirectoryStateProvider(_directory()),
            ProductArtifactStoreStateProvider(_artifact_store(tmp_path, 0)),
            supplemental_providers=supplemental,
        )
