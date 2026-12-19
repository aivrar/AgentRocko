"""Explicit bindings for always-present Agent Rocko product services."""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping, Sequence
import time
from types import MappingProxyType
from typing import Any
from urllib.parse import quote

from .artifact_curation import ArtifactCurationBatch
from .distro_containment import DistroShutdownIncomplete
from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceAuditSink,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    ApplicationServiceStreamEvent,
    build_application_service_registry,
)
from .product_artifacts import (
    ARTIFACTS_READ_ACTIONS,
    MAX_ARTIFACT_CURATION_PAGE,
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactIntegrityError,
    ProductArtifactReference,
    ProductArtifactStore,
)
from .product_operation_contracts import ProductOperationProjectionDirectory
from .product_state import (
    MAX_PRODUCT_STATE_PAGE_SIZE,
    PRODUCT_STATE_POLL_REUSE_SECONDS,
    ProductStateCollectionCancelled,
    ProductStateProjection,
    ProductStateReadRequest,
    ProductStateArtifactSummary,
)


def _page_poll(context: ApplicationServiceContext) -> bool:
    """W7: whether the page's own timer made this request (the first-party UI marks it while in flight)."""
    try:
        from .first_party_ui import page_poll_request

        return page_poll_request(context.request_id) is True
    except Exception:
        return False


HealthProvider = Callable[[], Mapping[str, Any]]
ShutdownProvider = Callable[[], Mapping[str, Any] | None]
MAX_REMOTE_ARTIFACT_RANGE_BYTES = 1024 * 1024
MAX_REMOTE_BINARY_ARTIFACT_RANGE_BYTES = 64 * 1024 * 1024
PRODUCT_STATE_SUPPLEMENTAL_PROVIDER_SCOPES = MappingProxyType(
    {
        "global-resources": "resources:read",
        # This supplemental projection exposes only sanitized route role,
        # provider/model identity, privacy, and endpoint class.  Lifecycle and
        # configuration stay behind models:manage; observation belongs to the
        # existing operations read plane.
        "model-routes": "operations:read",
        "observability-telemetry": "observability:read",
        "optional-components": "components:read",
        "orchestrator-graph": "orchestrators:read",
        "private-workers": "resources:read",
        "self-build": "self-build:manage",
        "vme-projects": "vme:projects",
    }
)


def _integer(value: Any, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError as exc:
            raise ApplicationServiceError(
                "capability.invalid_request", f"{field} must be an integer"
            ) from exc
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ApplicationServiceError(
            "capability.invalid_request",
            f"{field} must be between {minimum} and {maximum}",
        )
    return value


def _required_text(payload: Mapping[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value:
        raise ApplicationServiceError(
            "capability.invalid_request", f"{field} is required"
        )
    return value


MEDIA_CLEANED_MESSAGE = (
    "Media cleaned: this file was removed to free space (by the keep settings, a storage cleanup or a deletion). "
    "The work that made it is still listed; its result file is gone."
)


def missing_artifact_error(artifact_store: Any, artifact_id: Any) -> ApplicationServiceError:
    """storage-keep: an item that was removed answers artifacts.cleaned (410) in plain words; one that never existed
    stays artifacts.not_found."""
    try:
        cleaned = artifact_store.cleaned_at_ns(artifact_id)
    except Exception:  # noqa: BLE001 - an unreadable tombstone reads as "not found", as before
        cleaned = None
    if cleaned is not None:
        return ApplicationServiceError("artifacts.cleaned", MEDIA_CLEANED_MESSAGE, status=410)
    return ApplicationServiceError("artifacts.not_found", "Artifact was not found", status=404)


def _optional_text(payload: Mapping[str, Any], field: str) -> str | None:
    value = payload.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ApplicationServiceError(
            "capability.invalid_request", f"{field} must be nonempty text or null"
        )
    return value


def _optional_boolean(payload: Mapping[str, Any], field: str) -> bool | None:
    value = payload.get(field)
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value in {"true", "false"}:
        return value == "true"
    raise ApplicationServiceError(
        "capability.invalid_request", f"{field} must be true, false, or null"
    )


# The actions manage_artifact() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
ARTIFACT_MANAGE_ACTIONS = frozenset({
    "add_reference", "curation_apply", "curation_preview", "delete", "export_bundle", "remove_reference",
    "retention_apply", "retention_preview", "staging_clear", "staging_preview", "storage_budget_update",
    "storage_categories", "verify",
})


def build_core_product_application_services(
    health_provider: HealthProvider,
    *,
    shutdown_provider: ShutdownProvider | None = None,
    operation_directory: ProductOperationProjectionDirectory | None = None,
    artifact_store: ProductArtifactStore | None = None,
    product_state_projection: ProductStateProjection | None = None,
    additional_bindings: Sequence[ApplicationServiceBinding] = (),
    audit_sink: ApplicationServiceAuditSink | None = None,
) -> ApplicationServiceRegistry:
    """Bind core health/shutdown without creating another lifecycle owner."""

    if not callable(health_provider):
        raise TypeError("health_provider must be callable")
    if shutdown_provider is not None and not callable(shutdown_provider):
        raise TypeError("shutdown_provider must be callable")
    if operation_directory is not None and not isinstance(
        operation_directory, ProductOperationProjectionDirectory
    ):
        raise TypeError(
            "operation_directory must be a ProductOperationProjectionDirectory or null"
        )
    if artifact_store is not None and not isinstance(
        artifact_store, ProductArtifactStore
    ):
        raise TypeError("artifact_store must be a ProductArtifactStore or null")
    if product_state_projection is not None and not isinstance(
        product_state_projection, ProductStateProjection
    ):
        raise TypeError(
            "product_state_projection must be ProductStateProjection or null"
        )
    if isinstance(additional_bindings, (str, bytes, bytearray)) or not isinstance(
        additional_bindings, Sequence
    ):
        raise TypeError("additional_bindings must be a sequence")
    if any(
        not isinstance(binding, ApplicationServiceBinding)
        for binding in additional_bindings
    ):
        raise TypeError("additional_bindings contains an invalid binding")

    def health(
        _context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if payload:
            raise ApplicationServiceError(
                "system.health.invalid_request",
                "System health does not accept request fields",
            )
        value = health_provider()
        if not isinstance(value, Mapping):
            raise TypeError("health provider returned a non-object")
        from .runtime_distro import runtime_distro
        return {**value, "linux_distro": runtime_distro()}

    bindings = [
        ApplicationServiceBinding(
            "system.health",
            health,
            lambda: ApplicationCapabilityStatus(
                "system.health",
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason="Core product health projection is available",
            ),
        )
    ]
    if shutdown_provider is not None:

        def shutdown(
            _context: ApplicationServiceContext,
            payload: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            if payload != {"confirmation": "shutdown-agent-rocko"}:
                raise ApplicationServiceError(
                    "system.shutdown.confirmation_required",
                    "Exact whole-product shutdown confirmation is required",
                    status=409,
                )
            try:
                result = shutdown_provider()
            except DistroShutdownIncomplete as exc:
                raise ApplicationServiceError(
                    "system.shutdown.incomplete",
                    "Agent Rocko could not confirm a clean shutdown. "
                    "Some work or cleanup remains unconfirmed; check its status before retrying.",
                    status=409,
                ) from exc
            if result is None:
                return {"status": "ready_to_close"}
            if not isinstance(result, Mapping):
                raise TypeError("shutdown provider returned a non-object")
            return result

        bindings.append(
            ApplicationServiceBinding(
                "system.shutdown",
                shutdown,
                lambda: ApplicationCapabilityStatus(
                    "system.shutdown",
                    "available",
                    "ready",
                    "qualified_with_limits",
                    True,
                    reason="Whole-product shutdown authority is available",
                ),
            )
        )
    if operation_directory is not None:

        def read_operation(
            _context: ApplicationServiceContext,
            payload: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            unexpected = set(payload) - {
                "operation_id",
                "after_cursor",
                "limit",
                "generation",
            }
            if unexpected:
                raise ApplicationServiceError(
                    "operations.invalid_request",
                    "Operation reads contain unsupported fields",
                )
            operation_id = _required_text(payload, "operation_id")
            snapshot = operation_directory.snapshot(operation_id)
            if snapshot is None:
                raise ApplicationServiceError(
                    "operations.not_found", "Operation was not found", status=404
                )
            after_cursor = _integer(
                payload.get("after_cursor", snapshot.event_cursor),
                "after_cursor",
                minimum=0,
                maximum=2**63 - 1,
            )
            limit = _integer(
                payload.get("limit", 1000),
                "limit",
                minimum=1,
                maximum=10_000,
            )
            generation = payload.get("generation")
            if generation is not None and not isinstance(generation, str):
                raise ApplicationServiceError(
                    "operations.invalid_request", "generation must be text"
                )
            events = operation_directory.events(
                operation_id,
                after_cursor=after_cursor,
                limit=limit,
                generation=generation,
            )
            return {"snapshot": snapshot.as_dict(), "event_page": events.as_dict()}

        def stream_operation(
            context: ApplicationServiceContext,
            payload: Mapping[str, Any],
            emit: Any,
        ) -> Mapping[str, Any]:
            if set(payload) - {
                "operation_id",
                "after_cursor",
                "limit",
                "generation",
            }:
                raise ApplicationServiceError(
                    "operations.invalid_request",
                    "Operation streams contain unsupported fields",
                )
            operation_id = _required_text(payload, "operation_id")
            after_cursor = _integer(
                payload.get("after_cursor", 0),
                "after_cursor",
                minimum=0,
                maximum=2**63 - 1,
            )
            limit = _integer(
                payload.get("limit", 1000),
                "limit",
                minimum=1,
                maximum=10_000,
            )
            generation = payload.get("generation")
            if generation is not None and not isinstance(generation, str):
                raise ApplicationServiceError(
                    "operations.invalid_request", "generation must be text"
                )
            try:
                page = operation_directory.events(
                    operation_id,
                    after_cursor=after_cursor,
                    limit=limit,
                    generation=generation,
                )
            except KeyError:
                raise ApplicationServiceError(
                    "operations.not_found", "Operation was not found", status=404
                ) from None
            delivered = 0
            if page.replacement_snapshot is not None:
                emit(
                    ApplicationServiceStreamEvent(
                        1,
                        "operations.snapshot_replaced",
                        {"snapshot": page.replacement_snapshot.as_dict()},
                    )
                )
                delivered = 1
            else:
                for sequence, event in enumerate(page.events, 1):
                    if context.cancelled() or context.deadline_expired():
                        break
                    if not emit(
                        ApplicationServiceStreamEvent(
                            sequence,
                            "operations.event",
                            event.as_dict(),
                        )
                    ):
                        break
                    delivered = sequence
            return {
                "generation": page.generation,
                "next_cursor": page.next_cursor,
                "has_more": page.has_more,
                "delivered_events": delivered,
            }

        bindings.append(
            ApplicationServiceBinding(
                "operations.read",
                read_operation,
                lambda: ApplicationCapabilityStatus(
                    "operations.read",
                    "available",
                    "ready",
                    "qualified_with_limits",
                    True,
                    reason="Read-only normalized operation projections are available",
                ),
                stream_operation,
            )
        )
    if product_state_projection is not None:

        def product_state_request(
            payload: Mapping[str, Any],
        ) -> ProductStateReadRequest:
            unexpected = set(payload) - {
                "operations_after",
                "artifacts_after",
                "supplemental_provider",
                "supplemental_after",
                "operations_limit",
                "artifacts_limit",
                "supplemental_limit",
            }
            if unexpected:
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "Product-state reads contain unsupported fields",
                )
            operations_after = payload.get("operations_after")
            artifacts_after = payload.get("artifacts_after")
            supplemental_provider = payload.get("supplemental_provider")
            supplemental_after = payload.get("supplemental_after")
            if operations_after is not None and not isinstance(operations_after, str):
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "operations_after must be text",
                )
            if artifacts_after is not None and not isinstance(artifacts_after, str):
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "artifacts_after must be text",
                )
            if supplemental_provider is not None and not isinstance(
                supplemental_provider, str
            ):
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "supplemental_provider must be text",
                )
            if supplemental_after is not None and not isinstance(
                supplemental_after, str
            ):
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "supplemental_after must be text",
                )
            try:
                request = ProductStateReadRequest(
                    operations_after=operations_after,
                    artifacts_after=artifacts_after,
                    supplemental_provider=supplemental_provider,
                    supplemental_after=supplemental_after,
                    operations_limit=_integer(
                        payload.get("operations_limit", 50),
                        "operations_limit",
                        minimum=1,
                        maximum=MAX_PRODUCT_STATE_PAGE_SIZE,
                    ),
                    artifacts_limit=_integer(
                        payload.get("artifacts_limit", 50),
                        "artifacts_limit",
                        minimum=1,
                        maximum=MAX_PRODUCT_STATE_PAGE_SIZE,
                    ),
                    supplemental_limit=_integer(
                        payload.get("supplemental_limit", 50),
                        "supplemental_limit",
                        minimum=1,
                        maximum=MAX_PRODUCT_STATE_PAGE_SIZE,
                    ),
                )
            except (TypeError, ValueError) as exc:
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "Product-state pagination is invalid",
                ) from exc
            if (
                request.supplemental_provider is not None
                and request.supplemental_provider
                not in product_state_projection.supplemental_provider_ids
            ):
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "The requested product-state provider is unavailable",
                )
            return request

        def require_supplemental_provider_scope(
            context: ApplicationServiceContext,
            provider_id: str,
        ) -> None:
            provider_scope = PRODUCT_STATE_SUPPLEMENTAL_PROVIDER_SCOPES.get(provider_id)
            if provider_scope is None:
                raise ApplicationServiceError(
                    "product_state.provider_scope_undefined",
                    "Supplemental provider has no declared authorization scope",
                    status=503,
                )
            if provider_scope not in context.principal.scopes:
                raise ApplicationServiceError(
                    "capability.forbidden",
                    "Caller lacks the supplemental provider scope",
                    status=403,
                )

        def authorized_product_state_request(
            context: ApplicationServiceContext,
            payload: Mapping[str, Any],
        ) -> tuple[ProductStateReadRequest, tuple[str, ...]]:
            request = product_state_request(payload)
            if request.supplemental_provider is not None:
                require_supplemental_provider_scope(
                    context, request.supplemental_provider
                )
                return request, (request.supplemental_provider,)
            authorized_provider_ids = tuple(
                provider_id
                for provider_id in product_state_projection.supplemental_provider_ids
                if PRODUCT_STATE_SUPPLEMENTAL_PROVIDER_SCOPES.get(provider_id)
                in context.principal.scopes
            )
            return request, authorized_provider_ids

        def collect_product_state(
            context: ApplicationServiceContext,
            request: ProductStateReadRequest,
            supplemental_provider_ids: tuple[str, ...],
        ) -> Any:
            # W7: only a page-timer poll may join an identical in-flight collection
            # or be given a snapshot completed in the last couple of seconds; any
            # other read collects afresh so it never misses an earlier change.
            def cancelled() -> bool:
                return context.cancelled() or context.deadline_expired()

            read_shared = getattr(product_state_projection, "read_shared", None)
            if not callable(read_shared):
                return product_state_projection.read(
                    request,
                    cancellation_requested=cancelled,
                    supplemental_provider_ids=supplemental_provider_ids,
                )
            return read_shared(
                request,
                cancellation_requested=cancelled,
                supplemental_provider_ids=supplemental_provider_ids,
                max_age_seconds=(
                    PRODUCT_STATE_POLL_REUSE_SECONDS if _page_poll(context) else 0.0
                ),
            )

        def read_product_state(
            context: ApplicationServiceContext,
            payload: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            if context.cancelled() or context.deadline_expired():
                raise ApplicationServiceError(
                    "product_state.cancelled",
                    "Product-state read was cancelled before collection",
                    status=408,
                )
            request, supplemental_provider_ids = authorized_product_state_request(
                context, payload
            )
            try:
                snapshot = collect_product_state(
                    context, request, supplemental_provider_ids
                )
            except ProductStateCollectionCancelled as exc:
                raise ApplicationServiceError(
                    "product_state.cancelled",
                    "Product-state read was cancelled during collection",
                    status=408,
                ) from exc
            if context.cancelled() or context.deadline_expired():
                raise ApplicationServiceError(
                    "product_state.cancelled",
                    "Product-state read was cancelled during collection",
                    status=408,
                )
            return snapshot.as_dict()

        def stream_product_state(
            context: ApplicationServiceContext,
            payload: Mapping[str, Any],
            emit: Any,
        ) -> Mapping[str, Any]:
            if context.cancelled() or context.deadline_expired():
                raise ApplicationServiceError(
                    "product_state.cancelled",
                    "Product-state stream was cancelled before collection",
                    status=408,
                )
            request, supplemental_provider_ids = authorized_product_state_request(
                context, payload
            )
            try:
                snapshot = collect_product_state(
                    context, request, supplemental_provider_ids
                )
            except ProductStateCollectionCancelled as exc:
                raise ApplicationServiceError(
                    "product_state.cancelled",
                    "Product-state stream was cancelled during collection",
                    status=408,
                ) from exc
            if context.cancelled() or context.deadline_expired():
                raise ApplicationServiceError(
                    "product_state.cancelled",
                    "Product-state stream was cancelled during collection",
                    status=408,
                )
            delivered = emit(
                ApplicationServiceStreamEvent(
                    1,
                    "product_state.snapshot",
                    snapshot.as_dict(),
                )
            )
            return {
                "delivery": "replacement_snapshot",
                "delivered_events": 1 if delivered else 0,
                "vector_watermark": snapshot.vector_watermark.as_dict(),
            }

        bindings.append(
            ApplicationServiceBinding(
                "product.state",
                read_product_state,
                lambda: ApplicationCapabilityStatus(
                    "product.state",
                    "available",
                    "ready",
                    "qualified_with_limits",
                    True,
                    reason=(
                        "Bounded read-only product-state vector projection is available"
                    ),
                ),
                stream_product_state,
            )
        )

        def supplemental_state_request(
            payload: Mapping[str, Any],
        ) -> tuple[str, str | None, int]:
            if set(payload) - {"provider_id", "after_item_id", "limit"}:
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "Supplemental product-state reads contain unsupported fields",
                )
            provider_id = payload.get("provider_id")
            after_item_id = payload.get("after_item_id")
            if not isinstance(provider_id, str) or not provider_id:
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "provider_id must be text",
                )
            if after_item_id is not None and not isinstance(after_item_id, str):
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "after_item_id must be text",
                )
            if provider_id not in product_state_projection.supplemental_provider_ids:
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "The requested product-state provider is unavailable",
                )
            return (
                provider_id,
                after_item_id,
                _integer(
                    payload.get("limit", 50),
                    "limit",
                    minimum=1,
                    maximum=MAX_PRODUCT_STATE_PAGE_SIZE,
                ),
            )

        def read_supplemental_state(
            context: ApplicationServiceContext,
            payload: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            if context.cancelled() or context.deadline_expired():
                raise ApplicationServiceError(
                    "product_state.cancelled",
                    "Supplemental product-state read was cancelled before collection",
                    status=408,
                )
            provider_id, after_item_id, limit = supplemental_state_request(payload)
            require_supplemental_provider_scope(context, provider_id)
            try:
                snapshot = product_state_projection.read_supplemental_page(
                    provider_id,
                    after_item_id=after_item_id,
                    limit=limit,
                    cancellation_requested=lambda: (
                        context.cancelled() or context.deadline_expired()
                    ),
                )
            except ProductStateCollectionCancelled as exc:
                raise ApplicationServiceError(
                    "product_state.cancelled",
                    "Supplemental product-state read was cancelled during collection",
                    status=408,
                ) from exc
            except (TypeError, ValueError) as exc:
                raise ApplicationServiceError(
                    "product_state.invalid_request",
                    "Supplemental product-state pagination is invalid",
                ) from exc
            return snapshot.as_dict()

        bindings.append(
            ApplicationServiceBinding(
                "product.state.supplemental",
                read_supplemental_state,
                lambda: ApplicationCapabilityStatus(
                    "product.state.supplemental",
                    "available",
                    "ready",
                    "qualified_with_limits",
                    True,
                    reason=(
                        "Bounded source-specific product-state continuation is "
                        "available without core-section rereads"
                    ),
                ),
            )
        )
    if artifact_store is not None:

        def read_artifact(
            context: ApplicationServiceContext,
            payload: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            try:
                action = payload.get("action")
                if action is None and "artifact_id" not in payload:
                    action = "curation_page"
                def cancellation_requested() -> bool:
                    return context.cancelled() or context.deadline_expired()
                if action == "capabilities":
                    if set(payload) != {"action"}:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request",
                            "Capabilities read requires only action",
                        )
                    return {"actions": list(ARTIFACTS_READ_ACTIONS)}
                if action == "storage_budget":
                    if set(payload) != {"action"}:
                        raise ApplicationServiceError("artifacts.storage_budget", "Storage budget read requires only action")
                    from .artifact_budget import budget_status
                    # Source286: name the store; harness evidence is a separate one.
                    return {**budget_status(artifact_store, cancel_check=cancellation_requested),
                            "store": "the media library (saved artifacts and imports); harness evidence is "
                                     "orchestrators.read storage"}
                if action == "image_validate":
                    if set(payload) != {"action", "artifact_id"}:
                        raise ApplicationServiceError("artifacts.invalid_request", "Image checks require only artifact_id")
                    from .image_artifact_validation import validate_image_artifact
                    try:
                        return validate_image_artifact(artifact_store, _required_text(payload, "artifact_id"),
                            cancel_check=cancellation_requested)
                    except ValueError as exc:
                        raise ApplicationServiceError("artifacts.image_invalid", str(exc)) from None
                if action is None:
                    if set(payload) != {"artifact_id"}:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request",
                            "Artifact reads require only artifact_id",
                        )
                    artifact_id = _required_text(payload, "artifact_id")
                    manifest = artifact_store.require(artifact_id)
                    curation = artifact_store.get_curation(
                        context.principal.principal_id,
                        artifact_id,
                        cancel_check=cancellation_requested,
                    )
                    return {
                        "manifest": manifest.as_dict(),
                        "curation": curation.as_dict(),
                        "transfer": {
                            "remote_content_path": (
                                "/api/v1/artifacts/"
                                + quote(manifest.artifact_id, safe="")
                                + "/content"
                            ),
                            "in_process_ranges_available": True,
                            "remote_ranges_available": True,
                            "remote_binary_available": True,
                            "remote_binary_accept": "application/octet-stream",
                            "remote_binary_range_header": "bytes",
                            "maximum_binary_range_bytes": (
                                MAX_REMOTE_BINARY_ARTIFACT_RANGE_BYTES
                            ),
                            "maximum_range_bytes": MAX_REMOTE_ARTIFACT_RANGE_BYTES,
                            "range_end_semantics": "exclusive",
                            "etag": f'"{manifest.sha256}"',
                            "size_bytes": manifest.size_bytes,
                        },
                    }
                if action == "media_page":
                    allowed = {"action", "query", "family", "after_artifact_id", "limit",
                               "source", "subdir", "prefix", "prompt_id", "since", "sort",
                               "tag", "collection", "pinned", "expected_artifact_inventory_revision",
                               "expected_curation_revision"}
                    if set(payload) - allowed:
                        raise ApplicationServiceError("artifacts.invalid_request", "Media page input is malformed")
                    limit = _integer(payload.get("limit", 24), "limit", minimum=1,
                                     maximum=MAX_ARTIFACT_CURATION_PAGE - 1)
                    page, curation_revision = artifact_store.enumerate_media_page(
                        context.principal.principal_id,
                        query=payload.get("query", ""),
                        family=payload.get("family", "all"),
                        source=payload.get("source", ""), subdir=payload.get("subdir", ""),
                        prefix=payload.get("prefix", ""), prompt_id=payload.get("prompt_id", ""),
                        since=payload.get("since"), sort=payload.get("sort", "newest"),
                        after_artifact_id=_optional_text(payload, "after_artifact_id"), limit=limit + 1,
                        tag=_optional_text(payload, "tag"), collection=_optional_text(payload, "collection"),
                        pinned=_optional_boolean(payload, "pinned"),
                        expected_artifact_inventory_revision=(
                            None if payload.get("expected_artifact_inventory_revision") is None
                            else _integer(payload["expected_artifact_inventory_revision"],
                                          "expected_artifact_inventory_revision", minimum=1, maximum=2**63 - 1)),
                        expected_curation_revision=(
                            None if payload.get("expected_curation_revision") is None
                            else _integer(payload["expected_curation_revision"],
                                          "expected_curation_revision", minimum=0, maximum=2**63 - 1)),
                        cancel_check=cancellation_requested,
                    )
                    has_more = len(page.manifests) > limit
                    items = page.manifests[:limit]
                    from .media_library_filters import media_name
                    return {"schema_version": 1, "artifact_inventory_revision": page.revision,
                            "curation_revision": curation_revision,
                            "names": {item.artifact_id: media_name(item) for item in items},
                            "artifacts": [ProductStateArtifactSummary.from_manifest(item).as_dict() for item in items],
                            "has_more": has_more,
                            "next_after_artifact_id": items[-1].artifact_id if has_more else None}
                if action == "curation_page":
                    allowed = {
                        "action",
                        "after_artifact_id",
                        "limit",
                        "tag",
                        "collection",
                        "pinned",
                        "expected_artifact_inventory_revision",
                        "expected_curation_revision",
                    }
                    if set(payload) - allowed:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request",
                            "Artifact curation page input is malformed",
                        )
                    expected_artifact_revision = payload.get(
                        "expected_artifact_inventory_revision"
                    )
                    expected_curation_revision = payload.get(
                        "expected_curation_revision"
                    )
                    return artifact_store.enumerate_curation_page(
                        context.principal.principal_id,
                        after_artifact_id=_optional_text(
                            payload,
                            "after_artifact_id",
                        ),
                        limit=_integer(
                            payload.get("limit", MAX_ARTIFACT_CURATION_PAGE),
                            "limit",
                            minimum=1,
                            maximum=MAX_ARTIFACT_CURATION_PAGE,
                        ),
                        tag=_optional_text(payload, "tag"),
                        collection=_optional_text(payload, "collection"),
                        pinned=_optional_boolean(payload, "pinned"),
                        expected_artifact_inventory_revision=(
                            None
                            if expected_artifact_revision is None
                            else _integer(
                                expected_artifact_revision,
                                "expected_artifact_inventory_revision",
                                minimum=1,
                                maximum=2**63 - 1,
                            )
                        ),
                        expected_curation_revision=(
                            None
                            if expected_curation_revision is None
                            else _integer(
                                expected_curation_revision,
                                "expected_curation_revision",
                                minimum=0,
                                maximum=2**63 - 1,
                            )
                        ),
                        cancel_check=cancellation_requested,
                    ).as_dict()
                if action == "curation_collections":
                    allowed = {
                        "action",
                        "after_collection",
                        "limit",
                        "expected_artifact_inventory_revision",
                        "expected_curation_revision",
                    }
                    if set(payload) - allowed:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request",
                            "Artifact collection count input is malformed",
                        )
                    expected_artifact_revision = payload.get(
                        "expected_artifact_inventory_revision"
                    )
                    expected_curation_revision = payload.get(
                        "expected_curation_revision"
                    )
                    return artifact_store.enumerate_curation_collection_counts(
                        context.principal.principal_id,
                        after_collection=_optional_text(
                            payload,
                            "after_collection",
                        ),
                        limit=_integer(
                            payload.get("limit", MAX_ARTIFACT_CURATION_PAGE),
                            "limit",
                            minimum=1,
                            maximum=MAX_ARTIFACT_CURATION_PAGE,
                        ),
                        expected_artifact_inventory_revision=(
                            None
                            if expected_artifact_revision is None
                            else _integer(
                                expected_artifact_revision,
                                "expected_artifact_inventory_revision",
                                minimum=1,
                                maximum=2**63 - 1,
                            )
                        ),
                        expected_curation_revision=(
                            None
                            if expected_curation_revision is None
                            else _integer(
                                expected_curation_revision,
                                "expected_curation_revision",
                                minimum=0,
                                maximum=2**63 - 1,
                            )
                        ),
                        cancel_check=cancellation_requested,
                    ).as_dict()
                raise ApplicationServiceError(
                    "artifacts.action_unsupported",
                    "Artifact read action is unsupported. For metadata, pass only "
                    "artifact_id, with no action. For media search use action=media_page. "
                    f"Supported actions: {', '.join(ARTIFACTS_READ_ACTIONS)}",
                )
            except ApplicationServiceError:
                raise
            except KeyError:
                raise missing_artifact_error(
                    artifact_store, payload.get("artifact_id")
                ) from None
            except ProductArtifactCancellationError:
                deadline = context.deadline_expired()
                raise ApplicationServiceError(
                    (
                        "artifacts.deadline_exceeded"
                        if deadline
                        else "artifacts.cancelled"
                    ),
                    "Artifact curation read was cancelled",
                    status=408 if deadline else 409,
                ) from None
            except ProductArtifactConflict:
                raise ApplicationServiceError(
                    "artifacts.conflict",
                    "Artifact curation collection revision is stale",
                    status=409,
                ) from None
            except ProductArtifactIntegrityError:
                raise ApplicationServiceError(
                    "artifacts.integrity_failed",
                    "Artifact integrity verification failed",
                    status=500,
                ) from None
            except (TypeError, ValueError):
                raise ApplicationServiceError(
                    "artifacts.invalid_request",
                    "Artifact read input is invalid",
                ) from None

        def read_artifact_content(
            context: ApplicationServiceContext,
            payload: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            if set(payload) - {"artifact_id", "start", "end_exclusive"}:
                raise ApplicationServiceError(
                    "artifacts.invalid_request",
                    "Artifact range reads contain unsupported fields",
                )
            artifact_id = _required_text(payload, "artifact_id")
            try:
                manifest = artifact_store.require(artifact_id)
                start = _integer(
                    payload.get("start", 0),
                    "start",
                    minimum=0,
                    maximum=max(manifest.size_bytes - 1, 0),
                )
                requested_end = payload.get("end_exclusive")
                end_exclusive = (
                    min(start + MAX_REMOTE_ARTIFACT_RANGE_BYTES, manifest.size_bytes)
                    if requested_end is None
                    else _integer(
                        requested_end,
                        "end_exclusive",
                        minimum=1,
                        maximum=manifest.size_bytes,
                    )
                )
                if end_exclusive <= start:
                    raise ValueError("artifact byte range is unsatisfiable")
                if end_exclusive - start > MAX_REMOTE_ARTIFACT_RANGE_BYTES:
                    raise ApplicationServiceError(
                        "artifacts.range_too_large",
                        "Artifact range exceeds the public transfer limit",
                        status=413,
                    )
                def cancellation_requested() -> bool:
                    return context.cancelled() or context.deadline_expired()

                content = b"".join(
                    artifact_store.iter_range(
                        artifact_id,
                        start=start,
                        end_exclusive=end_exclusive,
                        cancel_check=cancellation_requested,
                    )
                )
                if cancellation_requested():
                    raise ProductArtifactCancellationError("artifact range delivery was cancelled")
            except ApplicationServiceError:
                raise
            except KeyError:
                raise missing_artifact_error(artifact_store, artifact_id) from None
            except ProductArtifactCancellationError:
                if context.cancelled() or not context.deadline_expired():
                    raise ApplicationServiceError(
                        "capability.cancelled", "Capability request was cancelled", status=409
                    ) from None
                raise ApplicationServiceError(
                    "capability.deadline_exceeded", "Capability deadline expired", status=408
                ) from None
            except (TypeError, ValueError):
                raise ApplicationServiceError(
                    "artifacts.range_unsatisfiable",
                    "Artifact byte range is unsatisfiable",
                    status=416,
                ) from None
            except ProductArtifactIntegrityError:
                raise ApplicationServiceError(
                    "artifacts.integrity_failed",
                    "Artifact integrity verification failed",
                    status=500,
                ) from None
            return {
                "schema_version": 1,
                "artifact_id": manifest.artifact_id,
                "sha256": manifest.sha256,
                "media_type": manifest.media_type,
                "start": start,
                "end_exclusive": end_exclusive,
                "size_bytes": manifest.size_bytes,
                "complete": end_exclusive == manifest.size_bytes,
                "content_encoding": "base64",
                "content": base64.b64encode(content).decode("ascii"),
            }

        def manage_artifact(
            context: ApplicationServiceContext,
            payload: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            try:
                action = _required_text(payload, "action")
                if not isinstance(action, str) or action not in ARTIFACT_MANAGE_ACTIONS:
                    raise ApplicationServiceError(
                        "artifacts.action_unsupported", "Artifact action is unsupported"
                    )
                def cancellation_requested() -> bool:
                    return context.cancelled() or context.deadline_expired()
                if action == "storage_budget_update":
                    from .artifact_budget import budget_update
                    from .contract_spine.json_value import thaw_json_value
                    try:
                        if set(payload) != {"action", "policy", "expected_policy_sha256"}:
                            raise ValueError("Storage budget update fields are invalid")
                        return budget_update(artifact_store, thaw_json_value(payload["policy"]),
                            expected_policy_sha256=payload["expected_policy_sha256"], cancel_check=cancellation_requested)
                    except ValueError as exc:
                        raise ApplicationServiceError("artifacts.storage_budget", str(exc)) from None
                if action in {"staging_preview", "staging_clear"}:
                    from .artifact_staging import staging_preview, staging_apply
                    expected = {"action"} if action == "staging_preview" else {"action", "review_sha256"}
                    if set(payload) != expected:
                        raise ValueError("Interrupted import request fields are invalid")
                    if action == "staging_preview":
                        return staging_preview(artifact_store, cancel_check=cancellation_requested)
                    return staging_apply(artifact_store, payload["review_sha256"],
                                         cancel_check=cancellation_requested)
                if action == "curation_preview":
                    if set(payload) != {"action", "items"}:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request",
                            "Artifact curation preview input is malformed",
                        )
                    batch = ArtifactCurationBatch.from_sequence(payload.get("items"))
                    return dict(
                        artifact_store.preview_curation_batch(
                            context.principal.principal_id,
                            batch,
                            cancel_check=cancellation_requested,
                        )
                    )
                if action == "curation_apply":
                    if set(payload) != {"action", "items", "idempotency_key"}:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request",
                            "Artifact curation apply input is malformed",
                        )
                    batch = ArtifactCurationBatch.from_sequence(payload.get("items"))
                    return dict(
                        artifact_store.apply_curation_batch(
                            context.principal.principal_id,
                            batch,
                            idempotency_key=_required_text(
                                payload,
                                "idempotency_key",
                            ),
                            cancel_check=cancellation_requested,
                        )
                    )
                if action in {"export_bundle", "retention_preview", "retention_apply", "storage_categories"}:
                    from .artifact_archive import (
                        DEFAULT_EXPORT_BUNDLE_BYTES, MAX_RETENTION_ITEMS, ArtifactBundleTooLarge,
                        apply_retention, export_media_bundle, retention_plan, storage_categories,
                    )
                    allowed = {
                        "export_bundle": {"action", "artifact_ids", "name", "max_total_bytes"},
                        "retention_preview": {"action", "older_than_days", "max_total_gb", "category", "limit"},
                        "storage_categories": {"action"},
                        "retention_apply": {"action", "artifact_ids"},
                    }[action]
                    if not set(payload) <= allowed or (action not in {"retention_preview", "storage_categories"} and "artifact_ids" not in payload):
                        raise ApplicationServiceError(
                            "artifacts.invalid_request", "Artifact archive input is malformed"
                        )
                    if action == "storage_categories":
                        return storage_categories(artifact_store, cancel_check=cancellation_requested)
                    if action == "export_bundle":
                        try:
                            return export_media_bundle(
                                artifact_store, payload["artifact_ids"], name=payload.get("name"),
                                max_total_bytes=payload.get("max_total_bytes", DEFAULT_EXPORT_BUNDLE_BYTES),
                                cancel_check=cancellation_requested,
                            )
                        except ArtifactBundleTooLarge as error:
                            raise ApplicationServiceError(
                                "artifacts.bundle_too_large", str(error), status=413
                            ) from None
                    if action == "retention_preview":
                        return retention_plan(
                            artifact_store, older_than_days=payload.get("older_than_days"),
                            max_total_gb=payload.get("max_total_gb"),
                            category=payload.get("category", "all"),
                            limit=payload.get("limit", MAX_RETENTION_ITEMS), cancel_check=cancellation_requested,
                        )
                    removed = apply_retention(artifact_store, payload["artifact_ids"], cancel_check=cancellation_requested)
                    # The offer to give the freed space back to Windows (disk_shrink): library media is on the main disk.
                    note = None
                    if removed.get("freed_bytes"):
                        from .disk_shrink import delete_note
                        note = delete_note("app")
                    return {**removed, "give_back": note} if note else removed
                artifact_id = _required_text(payload, "artifact_id")
                if action == "verify":
                    if set(payload) != {"action", "artifact_id"}:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request", "Verify input is malformed"
                        )
                    return {
                        "verified": True,
                        "manifest": artifact_store.verify(artifact_id).as_dict(),
                    }
                if action == "add_reference":
                    if set(payload) != {
                        "action",
                        "artifact_id",
                        "reference_id",
                        "owner_kind",
                        "owner_id",
                        "purpose",
                        "retain_until_ns",
                    }:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request", "Reference input is malformed"
                        )
                    reference_id = _required_text(payload, "reference_id")
                    if reference_id.startswith("tts-vibevoice-pin:"):
                        raise ApplicationServiceError(
                            "artifacts.invalid_request",
                            "Reference identity is reserved to an internal authority",
                        )
                    reference = ProductArtifactReference(
                        reference_id=reference_id,
                        artifact_id=artifact_id,
                        owner_kind=_required_text(payload, "owner_kind"),
                        owner_id=_required_text(payload, "owner_id"),
                        purpose=_required_text(payload, "purpose"),
                        created_at_ns=time.time_ns(),
                        retain_until_ns=payload.get("retain_until_ns"),
                    )
                    return {
                        "reference": artifact_store.add_reference(reference).as_dict()
                    }
                if action == "remove_reference":
                    if set(payload) != {"action", "artifact_id", "reference_id"}:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request",
                            "Reference removal input is malformed",
                        )
                    reference_id = _required_text(payload, "reference_id")
                    if reference_id.startswith("tts-vibevoice-pin:"):
                        raise ApplicationServiceError(
                            "artifacts.invalid_request",
                            "Reference identity is reserved to an internal authority",
                        )
                    removed = artifact_store.remove_reference(
                        reference_id,
                        expected_artifact_id=artifact_id,
                    )
                    return {"removed": removed, "artifact_id": artifact_id}
                if action == "delete":
                    if set(payload) != {"action", "artifact_id", "confirmation"}:
                        raise ApplicationServiceError(
                            "artifacts.invalid_request", "Delete input is malformed"
                        )
                    return {
                        "deleted": artifact_store.delete(
                            artifact_id,
                            confirmation=_required_text(payload, "confirmation"),
                        ),
                        "artifact_id": artifact_id,
                    }
                raise ApplicationServiceError(
                    "artifacts.action_unsupported", "Artifact action is unsupported"
                )
            except ApplicationServiceError:
                raise
            except KeyError:
                raise ApplicationServiceError(
                    "artifacts.not_found", "Artifact was not found", status=404
                ) from None
            except ProductArtifactConflict:
                raise ApplicationServiceError(
                    "artifacts.conflict",
                    "Artifact state conflicts with this action",
                    status=409,
                ) from None
            except ProductArtifactCancellationError:
                deadline = context.deadline_expired()
                raise ApplicationServiceError(
                    (
                        "artifacts.deadline_exceeded"
                        if deadline
                        else "artifacts.cancelled"
                    ),
                    "Artifact curation action was cancelled",
                    status=408 if deadline else 409,
                ) from None
            except ProductArtifactIntegrityError:
                raise ApplicationServiceError(
                    "artifacts.integrity_failed",
                    "Artifact integrity verification failed",
                    status=500,
                ) from None
            except (TypeError, ValueError):
                raise ApplicationServiceError(
                    "artifacts.invalid_request", "Artifact action input is invalid"
                ) from None

        def ready_status(capability_id: str) -> ApplicationCapabilityStatus:
            return ApplicationCapabilityStatus(
                capability_id,
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason="Immutable product artifact authority is available",
            )

        bindings.extend(
            (
                ApplicationServiceBinding(
                    "artifacts.read",
                    read_artifact,
                    lambda: ready_status("artifacts.read"),
                ),
                ApplicationServiceBinding(
                    "artifacts.content",
                    read_artifact_content,
                    lambda: ready_status("artifacts.content"),
                ),
                ApplicationServiceBinding(
                    "artifacts.manage",
                    manage_artifact,
                    lambda: ready_status("artifacts.manage"),
                    actions=ARTIFACT_MANAGE_ACTIONS,
                ),
            )
        )
    return build_application_service_registry(
        (*bindings, *additional_bindings),
        audit_sink=audit_sink,
    )


__all__ = [
    "HealthProvider",
    "ShutdownProvider",
    "build_core_product_application_services",
]
