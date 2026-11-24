from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from agent_rocko.job_document_store import DurableJobDocumentStore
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
    ProductStateProjection,
)
from agent_rocko.product_state_domain_providers import (
    ModelRouteStateProvider,
    ObservabilityTelemetryStateProvider,
)


ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = (
    "product-operation-snapshot.schema.json",
    "product-event-page.schema.json",
    "product-artifact-manifest.schema.json",
    "job-document-snapshot.schema.json",
    "product-state-snapshot.schema.json",
    "product-state-supplemental-snapshot.schema.json",
)


def _schema(name: str):
    return json.loads(
        (ROOT / "contracts" / "product" / name).read_text(encoding="utf-8")
    )


def test_product_state_contract_schemas_are_valid_draft_2020_12():
    for name in SCHEMAS:
        Draft202012Validator.check_schema(_schema(name))


def test_artifact_and_job_document_runtime_values_match_published_schemas(tmp_path):
    artifact = ProductArtifactStore(tmp_path / "artifacts").put_bytes(
        b"schema fixture",
        media_type="text/plain",
        producer="schema-test",
    )
    Draft202012Validator(_schema("product-artifact-manifest.schema.json")).validate(
        artifact.as_dict()
    )

    document = DurableJobDocumentStore(tmp_path / "documents.sqlite3").create(
        "document-schema-fixture",
        {"value": 1},
        document_schema="test.document",
        document_schema_version=1,
        command_id="create-schema-fixture",
        created_at_ns=100,
    )
    Draft202012Validator(_schema("job-document-snapshot.schema.json")).validate(
        document.as_dict()
    )


class _ObservabilityFixture:
    @staticmethod
    def generation():
        return "schema-observability-generation"

    @staticmethod
    def collectors(*, now_ns: int):
        assert now_ns > 0
        return (
            {
                "state": "healthy",
                "freshness": "fresh",
                "completeness": "complete",
                "accepted_events": 1,
                "dropped_events": 0,
                "rejected_events": 0,
            },
        )


def test_product_state_runtime_value_matches_published_schema(tmp_path):
    harness = SimpleNamespace(
        runtime=SimpleNamespace(
            worker=SimpleNamespace(
                route=SimpleNamespace(
                    provider_id="schema.worker",
                    model="schema worker model",
                    privacy="local_only",
                    endpoint="http://127.0.0.1:9000/v1",
                )
            ),
            reviewer=SimpleNamespace(
                route=SimpleNamespace(
                    provider_id="schema.reviewer",
                    model="schema reviewer model",
                    privacy="remote_allowed",
                    endpoint="https://models.example.invalid/v1",
                )
            ),
        )
    )
    operation = ProductOperationSnapshot(
        schema_version=1,
        generation="schema-operation-generation",
        operation_id="schema-operation",
        owner_id="schema-owner",
        source_authority="schema-authority",
        source_revision=1,
        mode="job",
        state="queued",
        phase="submit",
        lifecycle=tuple(
            ProductLifecycleStep(
                phase=phase,
                state="completed" if phase == "submit" else "pending",
                observed_at_ns=100,
            )
            for phase in PRODUCT_LIFECYCLE_PHASES
        ),
        jobs=(),
        idempotency_key="schema-private-idempotency",
        donor_provenance={"private": "not projected"},
        final_receipt=None,
        failure=None,
        created_at_ns=100,
        updated_at_ns=100,
        event_cursor=1,
    )

    class _OperationSource:
        operation_id = operation.operation_id
        source_authority = operation.source_authority
        source_locator = "schema-operation-source"

        @staticmethod
        def snapshot():
            return operation

        @staticmethod
        def events(**_kwargs):
            raise AssertionError("product-state must not read event history")

    artifact_store = ProductArtifactStore(tmp_path / "state-artifacts")
    artifact_store.put_bytes(
        b"nonempty product-state artifact",
        media_type="text/plain",
        producer="schema-test",
    )
    projection = ProductStateProjection(
        ProductOperationDirectoryStateProvider(
            ProductOperationProjectionDirectory((_OperationSource(),))
        ),
        ProductArtifactStoreStateProvider(artifact_store),
        supplemental_providers=(
            ModelRouteStateProvider(harness),
            ObservabilityTelemetryStateProvider(_ObservabilityFixture()),
        ),
        clock_ns=lambda: 100,
    )

    serialized = projection.read().as_dict()
    assert len(serialized["operations"]["operations"]) == 1
    assert len(serialized["artifacts"]["artifacts"]) == 1
    assert "idempotency_key" not in serialized["operations"]["operations"][0]
    Draft202012Validator(_schema("product-state-snapshot.schema.json")).validate(
        serialized
    )
    supplemental = projection.read_supplemental_page("model-routes").as_dict()
    product_state_schema = _schema("product-state-snapshot.schema.json")
    registry = Registry().with_resource(
        product_state_schema["$id"],
        Resource.from_contents(product_state_schema),
    )
    Draft202012Validator(
        _schema("product-state-supplemental-snapshot.schema.json"),
        registry=registry,
    ).validate(supplemental)
