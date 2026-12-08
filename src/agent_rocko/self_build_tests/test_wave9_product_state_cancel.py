"""Wave 9 Bug 3: product-state cancellation must never be swallowed as a failure.

`ProductStateCollectionCancelled` raised inside the operation directory read
phases, the artifact provider or a supplemental provider propagates out of the
read without reaching the provider failure sink.  Ordinary provider failures
still degrade to unavailable or partial sections and reach the sink.
"""

from __future__ import annotations

import tempfile
import unittest
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import (
    PRODUCT_LIFECYCLE_PHASES,
    ProductLifecycleStep,
    ProductOperationProjectionDirectory,
    ProductOperationSnapshot,
)
from agent_rocko.product_state import (
    ProductArtifactStoreStateProvider,
    ProductOperationDirectoryStateProvider,
    ProductStateCollectionCancelled,
    ProductStateProjection,
    ProductStateReadRequest,
)

SUPPLEMENTAL_ID = "wave9-supplemental"


def _operation(operation_id: str) -> ProductOperationSnapshot:
    return ProductOperationSnapshot(
        schema_version=1,
        generation=f"gen-{operation_id}",
        operation_id=operation_id,
        owner_id="owner-test",
        source_authority="test-authority",
        source_revision=1,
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
        updated_at_ns=1,
        event_cursor=1,
    )


class _OperationSource:
    source_authority = "test-authority"

    def __init__(self, operation_id: str) -> None:
        self.operation_id = operation_id
        self.source_locator = f"locator:{operation_id}"

    def snapshot(self) -> ProductOperationSnapshot:
        return _operation(self.operation_id)

    def events(self, **_kwargs: object) -> object:
        raise AssertionError("product state must not read event history")


class _ScriptedDirectory(ProductOperationProjectionDirectory):
    """Real directory whose pin and per-operation reads follow a script."""

    def __init__(
        self,
        operation_ids: Sequence[str],
        *,
        session_result: bool | BaseException = True,
        snapshot_errors: dict[str, BaseException] | None = None,
    ) -> None:
        super().__init__(tuple(_OperationSource(item) for item in operation_ids))
        self.session_result = session_result
        self.snapshot_errors = dict(snapshot_errors or {})
        self.pinned = False
        self.snapshot_calls: list[tuple[str, bool]] = []

    @contextmanager
    def read_session(self, operation_ids: Sequence[str]) -> Iterator[bool]:
        if isinstance(self.session_result, BaseException):
            raise self.session_result
        self.pinned = self.session_result
        try:
            yield self.session_result
        finally:
            self.pinned = False

    def snapshot(self, operation_id: str) -> ProductOperationSnapshot | None:
        self.snapshot_calls.append((operation_id, self.pinned))
        error = self.snapshot_errors.get(operation_id)
        if error is not None:
            raise error
        return super().snapshot(operation_id)


class _RaisingArtifacts:
    provider_id = "product-artifact-store"

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def read_artifacts(self, **_kwargs: object) -> object:
        raise self.error


class _RaisingSupplemental:
    provider_id = SUPPLEMENTAL_ID

    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.calls = 0

    def read_supplemental(self, **_kwargs: object) -> object:
        self.calls += 1
        raise self.error


class _RaisingOperations:
    provider_id = "product-operation-directory"

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def read_operations(self, **_kwargs: object) -> object:
        raise self.error


def _cancelled() -> ProductStateCollectionCancelled:
    return ProductStateCollectionCancelled("product-state collection cancelled")


class _ProjectionCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="wave9-product-state-")
        self.addCleanup(temp.cleanup)
        self.store = ProductArtifactStore(Path(temp.name) / "artifacts")
        self.failures: list[tuple[str, str]] = []

    def _sink(self, provider_id: str, error: Exception, _observed: int) -> None:
        self.failures.append((provider_id, type(error).__name__))

    def _projection(
        self,
        operations: object,
        artifacts: object | None = None,
        supplemental: Sequence[object] = (),
    ) -> ProductStateProjection:
        return ProductStateProjection(
            operations,  # type: ignore[arg-type]
            artifacts or ProductArtifactStoreStateProvider(self.store),  # type: ignore[arg-type]
            supplemental_providers=tuple(supplemental),  # type: ignore[arg-type]
            clock_ns=lambda: 100,
            provider_failure_sink=self._sink,
        )


class ArtifactAndSupplementalCancellationTests(_ProjectionCase):
    def test_artifact_cancellation_propagates_without_failure_report(self) -> None:
        supplemental = _RaisingSupplemental(OSError("unreached"))
        projection = self._projection(
            ProductOperationDirectoryStateProvider(_ScriptedDirectory(("op-a",))),
            _RaisingArtifacts(_cancelled()),
            (supplemental,),
        )
        with self.assertRaises(ProductStateCollectionCancelled):
            projection.read()
        self.assertEqual(self.failures, [])
        self.assertEqual(supplemental.calls, 0)

    def test_supplemental_cancellation_propagates_without_failure_report(
        self,
    ) -> None:
        projection = self._projection(
            ProductOperationDirectoryStateProvider(_ScriptedDirectory(("op-a",))),
            supplemental=(_RaisingSupplemental(_cancelled()),),
        )
        with self.assertRaises(ProductStateCollectionCancelled):
            projection.read()
        self.assertEqual(self.failures, [])


class OperationDirectoryCancellationTests(_ProjectionCase):
    def _assert_cancels(self, directory: _ScriptedDirectory) -> None:
        provider = ProductOperationDirectoryStateProvider(directory)
        with self.assertRaises(ProductStateCollectionCancelled):
            provider.read_operations(
                after_operation_id=None, limit=5, observed_at_ns=100
            )
        with self.assertRaises(ProductStateCollectionCancelled):
            self._projection(provider).read()
        self.assertEqual(self.failures, [])

    def test_read_session_cancellation_propagates(self) -> None:
        directory = _ScriptedDirectory(("op-a", "op-b"), session_result=_cancelled())
        self._assert_cancels(directory)
        self.assertEqual(directory.snapshot_calls, [])

    def test_pinned_read_cancellation_propagates(self) -> None:
        directory = _ScriptedDirectory(
            ("op-a", "op-b"), snapshot_errors={"op-a": _cancelled()}
        )
        self._assert_cancels(directory)
        # Each read stops at the first pinned read; no unpinned retry follows.
        self.assertEqual(directory.snapshot_calls, [("op-a", True)] * 2)

    def test_unpinned_read_cancellation_propagates_when_not_pinned(self) -> None:
        directory = _ScriptedDirectory(
            ("op-a", "op-b"),
            session_result=False,
            snapshot_errors={"op-a": _cancelled()},
        )
        self._assert_cancels(directory)
        self.assertEqual(directory.snapshot_calls, [("op-a", False)] * 2)

    def test_unpinned_read_cancellation_propagates_after_pin_failure(
        self,
    ) -> None:
        directory = _ScriptedDirectory(
            ("op-a", "op-b"),
            session_result=OSError("pin unavailable"),
            snapshot_errors={"op-a": _cancelled()},
        )
        self._assert_cancels(directory)
        self.assertEqual(directory.snapshot_calls, [("op-a", False)] * 2)


class OrdinaryFailureTests(_ProjectionCase):
    def test_ordinary_pin_failure_falls_back_to_unpinned_reads(self) -> None:
        directory = _ScriptedDirectory(
            ("op-a", "op-b"), session_result=RuntimeError("pin unavailable")
        )
        section = ProductOperationDirectoryStateProvider(directory).read_operations(
            after_operation_id=None, limit=5, observed_at_ns=100
        )
        self.assertEqual(
            tuple(item.operation_id for item in section.operations),
            ("op-a", "op-b"),
        )
        self.assertEqual(section.health.state, "available")
        self.assertEqual(directory.snapshot_calls, [("op-a", False), ("op-b", False)])

    def test_ordinary_snapshot_failure_records_operation_read_failed(self) -> None:
        directory = _ScriptedDirectory(
            ("op-a", "op-b"), snapshot_errors={"op-a": OSError("disk")}
        )
        section = ProductOperationDirectoryStateProvider(directory).read_operations(
            after_operation_id=None, limit=5, observed_at_ns=100
        )
        self.assertEqual(
            tuple(item.operation_id for item in section.operations), ("op-b",)
        )
        self.assertEqual(section.omitted_item_count, 1)
        self.assertEqual(section.health.state, "partial")
        self.assertEqual(
            section.health.safe_error_code, "product_state.operation_read_failed"
        )
        # Pinned failure retried once unpinned before being recorded.
        self.assertEqual(
            directory.snapshot_calls,
            [("op-a", True), ("op-b", True), ("op-a", False)],
        )

    def test_ordinary_provider_failures_reach_sink_and_degrade(self) -> None:
        projection = self._projection(
            _RaisingOperations(RuntimeError("PRIVATE OPERATION FAILURE")),
            _RaisingArtifacts(OSError("PRIVATE ARTIFACT FAILURE")),
            (_RaisingSupplemental(RuntimeError("PRIVATE SUPPLEMENTAL FAILURE")),),
        )
        snapshot = projection.read()
        self.assertEqual(
            self.failures,
            [
                ("product-operation-directory", "RuntimeError"),
                ("product-artifact-store", "OSError"),
                (SUPPLEMENTAL_ID, "RuntimeError"),
            ],
        )
        self.assertEqual(snapshot.operations.health.state, "unavailable")
        self.assertEqual(
            snapshot.operations.health.safe_error_code,
            "product_state.operations_unavailable",
        )
        self.assertEqual(snapshot.artifacts.health.state, "unavailable")
        self.assertEqual(
            snapshot.artifacts.health.safe_error_code,
            "product_state.artifacts_unavailable",
        )
        (supplemental,) = snapshot.supplemental
        self.assertEqual(supplemental.health.state, "unavailable")
        self.assertEqual(
            supplemental.health.safe_error_code,
            "product_state.supplemental_unavailable",
        )
        self.assertEqual(snapshot.health.state, "unavailable")

    def test_ordinary_artifact_failure_leaves_partial_snapshot(self) -> None:
        projection = self._projection(
            ProductOperationDirectoryStateProvider(_ScriptedDirectory(("op-a",))),
            _RaisingArtifacts(RuntimeError("PRIVATE ARTIFACT FAILURE")),
        )
        snapshot = projection.read(ProductStateReadRequest(operations_limit=5))
        self.assertEqual(self.failures, [("product-artifact-store", "RuntimeError")])
        self.assertEqual(snapshot.operations.health.state, "available")
        self.assertEqual(snapshot.artifacts.health.state, "unavailable")
        self.assertEqual(snapshot.health.state, "partial")


if __name__ == "__main__":
    unittest.main()
