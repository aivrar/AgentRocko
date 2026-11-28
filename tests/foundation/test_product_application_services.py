from __future__ import annotations

import base64
import json
import threading

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
)
from agent_rocko.product_application_services import (
    PRODUCT_STATE_SUPPLEMENTAL_PROVIDER_SCOPES,
    build_core_product_application_services,
)
from agent_rocko.product_artifacts import ProductArtifactReference, ProductArtifactStore
from agent_rocko.product_operation_contracts import (
    ProductOperationProjectionDirectory,
)
from agent_rocko.product_state import (
    ProductArtifactStoreStateProvider,
    ProductOperationDirectoryStateProvider,
    ProductStateProjection,
)
from agent_rocko.product_state_domain_providers import OptionalComponentStateProvider


def _context(request_id, scope):
    scopes = (scope,) if isinstance(scope, str) else tuple(scope)
    return ApplicationServiceContext(
        request_id,
        ApplicationPrincipal(
            "operator-one",
            "http",
            scopes,
            True,
            True,
        ),
    )


def test_sanitized_model_route_projection_requires_read_not_manage_scope():
    assert PRODUCT_STATE_SUPPLEMENTAL_PROVIDER_SCOPES["model-routes"] == (
        "operations:read"
    )


def test_core_health_and_shutdown_are_shared_explicit_service_bindings(monkeypatch):
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    monkeypatch.setenv("AGENT_ROCKO_COPY_DISTRO", "linbox-Test")
    shutdown_calls = []
    registry = build_core_product_application_services(
        lambda: {"status": "ready", "service_id": "agent_rocko"},
        shutdown_provider=lambda: (
            shutdown_calls.append(True) or {"status": "ready_to_close", "survivors": 0}
        ),
    )

    health = registry.invoke(
        "system.health",
        _context("request-health", "system:read"),
        {},
    )
    assert health.ok
    assert health.as_dict()["result"] == {
        "linux_distro": {"state": "live", "name": "linbox-Test", "source": "AGENT_ROCKO_COPY_DISTRO"},
        "status": "ready",
        "service_id": "agent_rocko",
    }

    unconfirmed = registry.invoke(
        "system.shutdown",
        _context("request-unconfirmed", "system:shutdown"),
        {},
    )
    assert unconfirmed.status == 409
    assert shutdown_calls == []
    shutdown = registry.invoke(
        "system.shutdown",
        _context("request-shutdown", "system:shutdown"),
        {"confirmation": "shutdown-agent-rocko"},
    )
    assert shutdown.ok
    assert shutdown.as_dict()["result"]["survivors"] == 0
    assert shutdown_calls == [True]


def test_shutdown_remains_honestly_unavailable_without_owning_callback():
    registry = build_core_product_application_services(lambda: {"status": "ready"})
    result = registry.invoke(
        "system.shutdown",
        _context("request-shutdown", "system:shutdown"),
        {"confirmation": "shutdown-agent-rocko"},
    )
    assert result.status == 503
    assert result.error_code == "capability.unavailable"


def test_artifact_metadata_and_management_share_the_application_service_boundary(
    tmp_path,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = store.put_bytes(
        b"remote artifact fixture",
        media_type="text/plain",
        producer="service-test",
    )
    registry = build_core_product_application_services(
        lambda: {"status": "ready"},
        artifact_store=store,
    )

    read = registry.invoke(
        "artifacts.read",
        _context("request-artifact-read", "artifacts:read"),
        {"artifact_id": artifact.artifact_id},
    )
    assert read.ok
    assert read.result["manifest"]["sha256"] == artifact.sha256
    assert read.result["transfer"]["in_process_ranges_available"]
    assert read.result["transfer"]["remote_ranges_available"]
    assert read.result["transfer"]["remote_content_path"].endswith("/content")

    content = registry.invoke(
        "artifacts.content",
        _context("request-artifact-content", "artifacts:read"),
        {
            "artifact_id": artifact.artifact_id,
            "start": 7,
            "end_exclusive": 15,
        },
    )
    assert content.ok
    assert content.result["start"] == 7
    assert content.result["end_exclusive"] == 15
    assert base64.b64decode(content.result["content"]) == b"artifact"

    verified = registry.invoke(
        "artifacts.manage",
        _context("request-artifact-verify", "artifacts:manage"),
        {"action": "verify", "artifact_id": artifact.artifact_id},
    )
    assert verified.ok
    assert verified.result["verified"]


def test_public_artifact_management_reserves_tts_pin_reference_namespace(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = store.put_bytes(
        b"tts-pinned-artifact",
        media_type="audio/wav",
        producer="service-test",
    )
    registry = build_core_product_application_services(
        lambda: {"status": "ready"},
        artifact_store=store,
    )
    context = _context("request-tts-reference-guard", "artifacts:manage")
    internal_reference = ProductArtifactReference(
        reference_id="tts-vibevoice-pin:" + "a" * 64,
        artifact_id=artifact.artifact_id,
        owner_kind="job",
        owner_id="tts-internal-owner",
        purpose="model-retention",
        created_at_ns=artifact.created_at_ns,
        retain_until_ns=None,
    )
    store.add_reference(internal_reference)

    create = registry.invoke(
        "artifacts.manage",
        context,
        {
            "action": "add_reference",
            "artifact_id": artifact.artifact_id,
            "reference_id": "tts-vibevoice-pin:" + "b" * 64,
            "owner_kind": "job",
            "owner_id": "caller-owner",
            "purpose": "caller-purpose",
            "retain_until_ns": None,
        },
    )
    remove = registry.invoke(
        "artifacts.manage",
        context,
        {
            "action": "remove_reference",
            "artifact_id": artifact.artifact_id,
            "reference_id": internal_reference.reference_id,
        },
    )

    assert create.status == 400
    assert create.error_code == "artifacts.invalid_request"
    assert remove.status == 400
    assert remove.error_code == "artifacts.invalid_request"
    assert store.references(artifact.artifact_id) == (internal_reference,)
    assert store.remove_reference(
        internal_reference.reference_id,
        expected_artifact_id=artifact.artifact_id,
    )


def test_artifact_curation_uses_existing_scopes_and_principal_derived_isolation(
    tmp_path,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = store.put_bytes(
        b"curated artifact fixture",
        media_type="text/plain",
        producer="service-test",
    )
    registry = build_core_product_application_services(
        lambda: {"status": "ready"},
        artifact_store=store,
    )
    caller = _context(
        "request-curation-read",
        ("artifacts:manage", "artifacts:read"),
    )
    initial = registry.invoke(
        "artifacts.read",
        caller,
        {"artifact_id": artifact.artifact_id},
    )
    state = initial.result["curation"]
    item = {
        "artifact_id": artifact.artifact_id,
        "expected_revision": state["revision"],
        "expected_change_token": state["change_token"],
        "desired": {
            "tags": ["Favorite"],
            "collections": ["First Outputs"],
            "notes": "caller-only note",
            "pinned": True,
        },
    }

    preview = registry.invoke(
        "artifacts.manage",
        caller,
        {"action": "curation_preview", "items": [item]},
    )
    assert preview.ok
    assert preview.result["applied"] is False
    assert preview.result["effects"]["curation_mutated"] is False
    assert store.get_curation("operator-one", artifact.artifact_id).revision == 0

    applied = registry.invoke(
        "artifacts.manage",
        caller,
        {
            "action": "curation_apply",
            "items": [item],
            "idempotency_key": "service-curation-one",
        },
    )
    assert applied.ok
    assert applied.result["effects"]["curation_rows_changed"] == 1
    curation_reference = store.references(artifact.artifact_id)[0]
    reserved_creates = (
        ("caller-reference-one", "curation", "caller-owner-one"),
        ("curation-pin:caller-forgery", "job", "caller-owner-two"),
        ("caller-reference-three", "job", "curation-owner:caller-forgery"),
    )
    for reference_id, owner_kind, owner_id in reserved_creates:
        forged = registry.invoke(
            "artifacts.manage",
            caller,
            {
                "action": "add_reference",
                "artifact_id": artifact.artifact_id,
                "reference_id": reference_id,
                "owner_kind": owner_kind,
                "owner_id": owner_id,
                "purpose": "pin",
                "retain_until_ns": None,
            },
        )
        assert forged.status == 400
        assert forged.error_code == "artifacts.invalid_request"
    removed_internal = registry.invoke(
        "artifacts.manage",
        caller,
        {
            "action": "remove_reference",
            "artifact_id": artifact.artifact_id,
            "reference_id": curation_reference.reference_id,
        },
    )
    assert removed_internal.status == 400
    assert removed_internal.error_code == "artifacts.invalid_request"
    assert store.references(artifact.artifact_id) == (curation_reference,)
    page = registry.invoke(
        "artifacts.read",
        caller,
        {"action": "curation_page", "tag": "favorite", "pinned": "true"},
    )
    assert page.ok
    assert page.result["entries"][0]["manifest"]["artifact_id"] == (
        artifact.artifact_id
    )
    assert page.result["entries"][0]["curation"]["notes"] == "caller-only note"

    other = ApplicationServiceContext(
        "request-curation-other",
        ApplicationPrincipal(
            "operator-two",
            "http",
            ("artifacts:read",),
            True,
            True,
        ),
    )
    other_read = registry.invoke(
        "artifacts.read",
        other,
        {"artifact_id": artifact.artifact_id},
    )
    assert other_read.ok
    assert other_read.result["curation"]["revision"] == 0
    assert registry.invoke(
        "artifacts.read",
        other,
        {"action": "curation_page"},
    ).result["entries"] == ()

    injected_principal = registry.invoke(
        "artifacts.manage",
        caller,
        {
            "action": "curation_preview",
            "items": [item],
            "principal_id": "operator-two",
        },
    )
    assert injected_principal.status == 400
    assert injected_principal.error_code == "artifacts.invalid_request"


def test_maximum_shape_curation_preview_fits_existing_response_ceiling(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifacts = tuple(
        store.put_bytes(
            f"maximum-curation-{index}".encode(),
            media_type="application/octet-stream",
            producer="service-test",
        )
        for index in range(64)
    )
    registry = build_core_product_application_services(
        lambda: {"status": "ready"},
        artifact_store=store,
    )
    context = _context(
        "request-maximum-curation",
        ("artifacts:manage", "artifacts:read"),
    )
    maximum_tags = [f"tag-{index:02d}-" + "t" * 121 for index in range(64)]
    maximum_collections = [
        f"collection-{index:02d}-" + "c" * 114 for index in range(32)
    ]
    items = []
    for index, artifact in enumerate(artifacts):
        state = store.get_curation("operator-one", artifact.artifact_id)
        items.append(
            {
                "artifact_id": artifact.artifact_id,
                "expected_revision": state.revision,
                "expected_change_token": state.change_token,
                "desired": {
                    "tags": maximum_tags if index == 0 else [],
                    "collections": maximum_collections if index == 0 else [],
                    "notes": "n" * 4096 if index == 0 else "",
                    "pinned": False,
                },
            }
        )

    preview = registry.invoke(
        "artifacts.manage",
        context,
        {"action": "curation_preview", "items": items},
    )

    assert preview.ok
    assert len(preview.result["items"]) == 64
    assert len(
        json.dumps(
            preview.as_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ) < 4 * 1024 * 1024
    assert all(
        store.get_curation("operator-one", artifact.artifact_id).revision == 0
        for artifact in artifacts
    )


def test_artifact_curation_rejects_non_array_label_shapes_at_service_boundary(
    tmp_path,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = store.put_bytes(
        b"shape-validation",
        media_type="application/octet-stream",
        producer="service-test",
    )
    registry = build_core_product_application_services(
        lambda: {"status": "ready"},
        artifact_store=store,
    )
    context = _context("request-curation-shape", "artifacts:manage")
    state = store.get_curation("operator-one", artifact.artifact_id)
    malformed = (
        {"tags": "not-an-array", "collections": []},
        {"tags": {"not": "an array"}, "collections": []},
        {"tags": 7, "collections": []},
        {"tags": [], "collections": "not-an-array"},
        {"tags": [], "collections": {"not": "an array"}},
        {"tags": [], "collections": 7},
    )

    for labels in malformed:
        result = registry.invoke(
            "artifacts.manage",
            context,
            {
                "action": "curation_preview",
                "items": [
                    {
                        "artifact_id": artifact.artifact_id,
                        "expected_revision": state.revision,
                        "expected_change_token": state.change_token,
                        "desired": {
                            **labels,
                            "notes": "",
                            "pinned": False,
                        },
                    }
                ],
            },
        )
        assert result.status == 400
        assert result.error_code == "artifacts.invalid_request"
    assert store.get_curation("operator-one", artifact.artifact_id) == state


def test_product_state_exposes_aggregate_and_narrow_bounded_reads(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = store.put_bytes(
        b"product-state-output",
        media_type="application/octet-stream",
        producer="product-state-service-test",
    )
    directory = ProductOperationProjectionDirectory()

    class Components:
        catalog = {
            "components": [{"id": "component-one"}],
            "shared_dependency_groups": [],
        }

        @staticmethod
        def observe():
            return {
                "revision": 1,
                "change_token": "component-state-one",
                "catalog_changed": False,
                "components": {},
                "shared_dependency_groups": {},
            }

    projection = ProductStateProjection(
        ProductOperationDirectoryStateProvider(directory),
        ProductArtifactStoreStateProvider(store),
        supplemental_providers=(OptionalComponentStateProvider(Components()),),
    )
    registry = build_core_product_application_services(
        lambda: {"status": "ready"},
        operation_directory=directory,
        artifact_store=store,
        product_state_projection=projection,
    )
    curation_context = _context(
        "request-product-state-curation",
        ("artifacts:manage", "artifacts:read"),
    )
    initial_curation = registry.invoke(
        "artifacts.read",
        curation_context,
        {"artifact_id": artifact.artifact_id},
    ).result["curation"]
    curated = registry.invoke(
        "artifacts.manage",
        curation_context,
        {
            "action": "curation_apply",
            "idempotency_key": "product-state-curation",
            "items": [
                {
                    "artifact_id": artifact.artifact_id,
                    "expected_revision": initial_curation["revision"],
                    "expected_change_token": initial_curation["change_token"],
                    "desired": {
                        "tags": ["private-tag"],
                        "collections": ["private-collection"],
                        "notes": "private-curation-note",
                        "pinned": False,
                    },
                }
            ],
        },
    )
    assert curated.ok

    result = registry.invoke(
        "product.state",
        _context("request-product-state", "product-state:read"),
        {"operations_limit": 1, "artifacts_limit": 1},
    )

    assert result.ok
    assert result.result["collection"]["cross_provider_atomic"] is False
    assert result.result["operations"]["operations"] == ()
    assert result.result["artifacts"]["artifacts"][0]["artifact_id"] == (
        artifact.artifact_id
    )
    assert result.result["supplemental"] == {}
    assert "cursor" not in result.result
    product_state_text = repr(result.result)
    assert "private-curation-note" not in product_state_text
    assert "private-tag" not in product_state_text
    assert "private-collection" not in product_state_text

    aggregate_with_provider_scope = registry.invoke(
        "product.state",
        _context(
            "request-product-state-authorized-provider",
            ("components:read", "product-state:read"),
        ),
        {"supplemental_limit": 1},
    )
    assert aggregate_with_provider_scope.ok
    assert tuple(aggregate_with_provider_scope.result["supplemental"]) == (
        "optional-components",
    )

    aggregate_provider_denied = registry.invoke(
        "product.state",
        _context("request-product-state-provider-denied", "product-state:read"),
        {"supplemental_provider": "optional-components", "supplemental_limit": 1},
    )
    assert aggregate_provider_denied.status == 403
    assert aggregate_provider_denied.error_code == "capability.forbidden"

    supplemental = registry.invoke(
        "product.state.supplemental",
        _context(
            "request-product-state-supplemental",
            ("components:read", "product-state:read"),
        ),
        {"provider_id": "optional-components", "limit": 1},
    )
    assert supplemental.ok
    assert supplemental.result["section"]["provider_id"] == "optional-components"
    assert supplemental.result["section"]["items"][0]["component_id"] == (
        "component-one"
    )
    assert "operations" not in supplemental.result
    assert "artifacts" not in supplemental.result

    supplemental_denied = registry.invoke(
        "product.state.supplemental",
        _context("request-product-state-supplemental-denied", "product-state:read"),
        {"provider_id": "optional-components", "limit": 1},
    )
    assert supplemental_denied.status == 403
    assert supplemental_denied.error_code == "capability.forbidden"

    events = []
    streamed = registry.stream(
        "product.state",
        _context("request-product-state-stream", "product-state:read"),
        {"operations_limit": 1, "artifacts_limit": 1},
        lambda event: events.append(event) or True,
    )
    assert streamed.ok
    assert streamed.result["delivery"] == "replacement_snapshot"
    assert streamed.result["delivered_events"] == 1
    assert len(events) == 1
    assert events[0].sequence == 1
    assert events[0].event_type == "product_state.snapshot"
    assert events[0].data["artifacts"]["artifacts"][0]["artifact_id"] == (
        artifact.artifact_id
    )
    assert events[0].data["supplemental"] == {}
    assert streamed.result["vector_watermark"] == (events[0].data["vector_watermark"])

    denied = registry.invoke(
        "product.state",
        _context("request-product-state-denied", "system:read"),
        {},
    )
    assert denied.status == 403

    invalid = registry.invoke(
        "product.state",
        _context("request-product-state-invalid", "product-state:read"),
        {"artifacts_after": "not-an-artifact"},
    )
    assert invalid.status == 400
    assert invalid.error_code == "product_state.invalid_request"

    unknown_provider = registry.invoke(
        "product.state",
        _context("request-product-state-provider", "product-state:read"),
        {"supplemental_provider": "not-registered", "supplemental_limit": 1},
    )
    assert unknown_provider.status == 400
    assert unknown_provider.error_code == "product_state.invalid_request"

    unbound_cursor = registry.invoke(
        "product.state",
        _context("request-product-state-cursor", "product-state:read"),
        {"supplemental_after": "item-one"},
    )
    assert unbound_cursor.status == 400
    assert unbound_cursor.error_code == "product_state.invalid_request"

    cancel_event = threading.Event()
    cancel_event.set()
    cancelled_context = ApplicationServiceContext(
        "request-product-state-cancelled",
        ApplicationPrincipal(
            "operator-one",
            "http",
            ("product-state:read",),
            True,
            True,
        ),
        cancel_event=cancel_event,
    )
    cancelled = registry.invoke("product.state", cancelled_context, {})
    assert cancelled.status == 409
    assert cancelled.error_code == "capability.cancelled"
