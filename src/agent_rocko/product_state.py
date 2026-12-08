"""Bounded read-only product-state projection over explicit source adapters.

This module composes read models only.  It has no transition methods and owns
no lifecycle state.  Each source retains its own generation, revision,
sequence, change token, and pagination position; those independent coordinates
are reported as a vector rather than collapsed into a fictional global cursor.
"""

from __future__ import annotations

import contextlib
import hashlib
import itertools
import json
import math
import os
import re
import secrets
import stat
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .durable_operation_graph import DurableOperationGraphAuthority

from .product_artifacts import (
    MAX_ARTIFACT_DIRECTORY_PAGE,
    ProductArtifactManifest,
    ProductArtifactStore,
)
from .product_operation_contracts import (
    MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE,
    PRODUCT_LIFECYCLE_PHASES,
    PRODUCT_OPERATION_MODES,
    PRODUCT_OPERATION_STATES,
    DurableGraphProjectionSource,
    ProductOperationProjectionDirectory,
    ProductOperationSnapshot,
)


PRODUCT_STATE_SCHEMA_VERSION = 1
MAX_PRODUCT_STATE_SUPPLEMENTAL_PROVIDERS = 128
MAX_PRODUCT_STATE_PAGE_SIZE = (
    min(
        MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE,
        MAX_ARTIFACT_DIRECTORY_PAGE,
    )
    - 1
)
PRODUCT_STATE_AVAILABILITY_STATES = ("available", "partial", "unavailable")
PRODUCT_STATE_FRESHNESS_STATES = ("fresh", "stale", "unknown")
PRODUCT_STATE_COMPLETENESS_STATES = ("complete", "partial", "unknown")
# W7: how old a completed snapshot a page-timer poll may be given (read_shared max_age_seconds).
PRODUCT_STATE_POLL_REUSE_SECONDS = 2.0
MAX_PRODUCT_STATE_REUSE_SECONDS = 60.0
_SHARED_READ_WAIT_SECONDS = 0.02
_MAX_RECENT_PRODUCT_STATE_READS = 16

_OPAQUE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_PROVIDER_ID = re.compile(r"^[a-z][a-z0-9._-]{0,127}$")
_SAFE_ERROR_CODE = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")


class ProductStateCollectionCancelled(RuntimeError):
    """Raised when a bounded collection cooperatively observes cancellation."""


def _raise_if_cancelled(
    cancellation_requested: Callable[[], bool] | None,
) -> None:
    if cancellation_requested is not None and cancellation_requested():
        raise ProductStateCollectionCancelled("product-state collection cancelled")


def _opaque_id(value: object, field: str) -> str:
    if not isinstance(value, str) or _OPAQUE_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _provider_id(value: object) -> str:
    if not isinstance(value, str) or _PROVIDER_ID.fullmatch(value) is None:
        raise ValueError("provider_id must be a lowercase bounded identifier")
    return value


def _artifact_id(value: object, field: str) -> str:
    if not isinstance(value, str) or _ARTIFACT_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a sha256 content identity")
    return value


def _positive(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _nonnegative(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _page_limit(value: object, field: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_PRODUCT_STATE_PAGE_SIZE
    ):
        raise ValueError(f"{field} must be between 1 and {MAX_PRODUCT_STATE_PAGE_SIZE}")
    return value


@dataclass(frozen=True)
class ProductStateProviderHealth:
    """Availability, freshness, and completeness for one exact provider read."""

    provider_id: str
    state: str
    freshness: str
    completeness: str
    observed_at_ns: int
    safe_error_code: str | None = None

    def __post_init__(self) -> None:
        _provider_id(self.provider_id)
        if self.state not in PRODUCT_STATE_AVAILABILITY_STATES:
            raise ValueError("provider availability state is unsupported")
        if self.freshness not in PRODUCT_STATE_FRESHNESS_STATES:
            raise ValueError("provider freshness is unsupported")
        if self.completeness not in PRODUCT_STATE_COMPLETENESS_STATES:
            raise ValueError("provider completeness is unsupported")
        _positive(self.observed_at_ns, "observed_at_ns")
        if self.safe_error_code is not None and (
            not isinstance(self.safe_error_code, str)
            or _SAFE_ERROR_CODE.fullmatch(self.safe_error_code) is None
        ):
            raise ValueError("safe_error_code is invalid")
        if self.state == "available" and self.safe_error_code is not None:
            raise ValueError("available provider health cannot carry an error")
        if self.state != "available" and self.safe_error_code is None:
            raise ValueError("non-available provider health requires a safe error")
        if self.state == "unavailable" and (
            self.freshness != "unknown" or self.completeness != "unknown"
        ):
            raise ValueError("unavailable provider truth must remain unknown")

    def as_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "state": self.state,
            "freshness": self.freshness,
            "completeness": self.completeness,
            "observed_at_ns": self.observed_at_ns,
            "safe_error_code": self.safe_error_code,
        }


@dataclass(frozen=True)
class ProductStateItemWatermark:
    """Source-native coordinates for one item in a bounded provider page."""

    item_id: str
    generation: str | None = None
    revision: int | None = None
    sequence: int | None = None
    change_token: str | None = None

    def __post_init__(self) -> None:
        _opaque_id(self.item_id, "item_id")
        if self.generation is not None:
            _opaque_id(self.generation, "generation")
        if self.revision is not None:
            _nonnegative(self.revision, "revision")
        if self.sequence is not None:
            _nonnegative(self.sequence, "sequence")
        if self.change_token is not None and (
            not isinstance(self.change_token, str)
            or not self.change_token
            or len(self.change_token.encode("utf-8")) > 256
            or any(character in self.change_token for character in "\r\n\0")
        ):
            raise ValueError("change_token must be bounded text")
        if all(
            value is None
            for value in (
                self.generation,
                self.revision,
                self.sequence,
                self.change_token,
            )
        ):
            raise ValueError("item watermark requires a source-native coordinate")

    def as_dict(self) -> dict[str, object]:
        return {
            "item_id": self.item_id,
            "generation": self.generation,
            "revision": self.revision,
            "sequence": self.sequence,
            "change_token": self.change_token,
        }


@dataclass(frozen=True)
class ProductStateProviderWatermark:
    """One provider's independent source and keyset coordinates."""

    provider_id: str
    page_after: str | None
    page_next: str | None
    has_more: bool
    item_watermarks: tuple[ProductStateItemWatermark, ...]
    generation: str | None = None
    revision: int | None = None
    sequence: int | None = None
    change_token: str | None = None

    def __post_init__(self) -> None:
        _provider_id(self.provider_id)
        if self.page_after is not None:
            _opaque_id(self.page_after, "page_after")
        if self.page_next is not None:
            _opaque_id(self.page_next, "page_next")
        if not isinstance(self.has_more, bool):
            raise TypeError("has_more must be boolean")
        items = tuple(self.item_watermarks)
        if any(not isinstance(item, ProductStateItemWatermark) for item in items):
            raise TypeError("item_watermarks must contain ProductStateItemWatermark")
        items = tuple(sorted(items, key=lambda item: item.item_id))
        if len(items) > MAX_PRODUCT_STATE_PAGE_SIZE:
            raise ValueError("provider watermark exceeds the item bound")
        if len({item.item_id for item in items}) != len(items):
            raise ValueError("provider watermark item identities must be unique")
        object.__setattr__(self, "item_watermarks", items)
        if self.generation is not None:
            _opaque_id(self.generation, "generation")
        if self.revision is not None:
            _nonnegative(self.revision, "revision")
        if self.sequence is not None:
            _nonnegative(self.sequence, "sequence")
        if self.change_token is not None and (
            not isinstance(self.change_token, str)
            or not self.change_token
            or len(self.change_token.encode("utf-8")) > 256
            or any(character in self.change_token for character in "\r\n\0")
        ):
            raise ValueError("change_token must be bounded text")
        if self.has_more and self.page_next is None:
            raise ValueError("a continuing provider page requires page_next")

    def as_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "page": {
                "after": self.page_after,
                "next": self.page_next,
                "has_more": self.has_more,
            },
            "generation": self.generation,
            "revision": self.revision,
            "sequence": self.sequence,
            "change_token": self.change_token,
            "items": [item.as_dict() for item in self.item_watermarks],
        }


@dataclass(frozen=True)
class ProductStateVectorWatermark:
    """Stable vector of independent provider watermarks, never a total cursor."""

    providers: tuple[ProductStateProviderWatermark, ...]

    def __post_init__(self) -> None:
        providers = tuple(self.providers)
        if any(
            not isinstance(item, ProductStateProviderWatermark) for item in providers
        ):
            raise TypeError("providers must contain ProductStateProviderWatermark")
        providers = tuple(sorted(providers, key=lambda item: item.provider_id))
        if len(providers) > MAX_PRODUCT_STATE_SUPPLEMENTAL_PROVIDERS + 2:
            raise ValueError("vector watermark exceeds the provider bound")
        if len({item.provider_id for item in providers}) != len(providers):
            raise ValueError("vector watermark provider identities must be unique")
        object.__setattr__(self, "providers", providers)

    def for_provider(self, provider_id: str) -> ProductStateProviderWatermark | None:
        normalized = _provider_id(provider_id)
        return next(
            (item for item in self.providers if item.provider_id == normalized), None
        )

    def as_dict(self) -> dict[str, object]:
        return {"providers": [provider.as_dict() for provider in self.providers]}


@dataclass(frozen=True)
class ProductStateReadRequest:
    operations_after: str | None = None
    artifacts_after: str | None = None
    supplemental_provider: str | None = None
    supplemental_after: str | None = None
    operations_limit: int = 50
    artifacts_limit: int = 50
    supplemental_limit: int = 50

    def __post_init__(self) -> None:
        if self.operations_after is not None:
            _opaque_id(self.operations_after, "operations_after")
        if self.artifacts_after is not None:
            _artifact_id(self.artifacts_after, "artifacts_after")
        if self.supplemental_after is not None and self.supplemental_provider is None:
            raise ValueError("supplemental_after requires supplemental_provider")
        if self.supplemental_provider is not None:
            _provider_id(self.supplemental_provider)
        if self.supplemental_after is not None:
            _opaque_id(self.supplemental_after, "supplemental_after")
        _page_limit(self.operations_limit, "operations_limit")
        _page_limit(self.artifacts_limit, "artifacts_limit")
        _page_limit(self.supplemental_limit, "supplemental_limit")


class ProductStateSupplementalItem:
    """Marker base for immutable, explicitly typed supplemental summaries."""

    item_id: str

    def as_dict(self) -> dict[str, object]:
        raise NotImplementedError


@dataclass(frozen=True)
class ProductStateArtifactSummary:
    """Least-privilege immutable output identity without private manifest data."""

    schema_version: int
    artifact_id: str
    sha256: str
    size_bytes: int
    media_type: str
    created_at_ns: int
    producer: str
    operation_id: str | None
    job_id: str | None
    parent_artifact_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_STATE_SCHEMA_VERSION:
            raise ValueError("artifact summary schema_version is unsupported")
        _artifact_id(self.artifact_id, "artifact_id")
        if self.artifact_id != f"sha256:{self.sha256}":
            raise ValueError("artifact summary identity and hash disagree")
        _positive(self.size_bytes, "size_bytes")
        if (
            not isinstance(self.media_type, str)
            or not self.media_type
            or len(self.media_type.encode("utf-8")) > 255
            or any(character in self.media_type for character in "\r\n\0")
        ):
            raise ValueError("media_type must be bounded text")
        _positive(self.created_at_ns, "created_at_ns")
        _opaque_id(self.producer, "producer")
        if self.operation_id is not None:
            _opaque_id(self.operation_id, "operation_id")
        if self.job_id is not None:
            _opaque_id(self.job_id, "job_id")
        parents = tuple(self.parent_artifact_ids)
        if len(set(parents)) != len(parents):
            raise ValueError("parent artifact identities must be unique")
        for parent in parents:
            _artifact_id(parent, "parent_artifact_id")
        object.__setattr__(self, "parent_artifact_ids", parents)

    @classmethod
    def from_manifest(
        cls, manifest: ProductArtifactManifest
    ) -> "ProductStateArtifactSummary":
        if not isinstance(manifest, ProductArtifactManifest):
            raise TypeError("manifest must be ProductArtifactManifest")
        return cls(
            schema_version=PRODUCT_STATE_SCHEMA_VERSION,
            artifact_id=manifest.artifact_id,
            sha256=manifest.sha256,
            size_bytes=manifest.size_bytes,
            media_type=manifest.media_type,
            created_at_ns=manifest.created_at_ns,
            producer=manifest.producer,
            operation_id=manifest.operation_id,
            job_id=manifest.job_id,
            parent_artifact_ids=manifest.parent_artifact_ids,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "artifact_id": self.artifact_id,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "media_type": self.media_type,
            "created_at_ns": self.created_at_ns,
            "producer": self.producer,
            "operation_id": self.operation_id,
            "job_id": self.job_id,
            "parent_artifact_ids": list(self.parent_artifact_ids),
        }


@dataclass(frozen=True)
class ProductStateOperationSummary:
    """Least-privilege operation row for broad product-state inventory reads.

    Caller-supplied idempotency text, resource requests, provenance, receipts,
    job documents, and diagnostic messages deliberately remain behind the
    separately authorized full-operation read surface.
    """

    schema_version: int
    generation: str
    operation_id: str
    source_authority: str
    source_revision: int
    mode: str
    state: str
    phase: str
    job_count: int
    failed_job_count: int
    output_artifact_count: int
    failure_code: str | None
    created_at_ns: int
    updated_at_ns: int
    event_cursor: int

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_STATE_SCHEMA_VERSION:
            raise ValueError("operation summary schema_version is unsupported")
        for field in ("generation", "operation_id", "source_authority"):
            _opaque_id(getattr(self, field), field)
        _positive(self.source_revision, "source_revision")
        if self.mode not in PRODUCT_OPERATION_MODES:
            raise ValueError("operation summary mode is unsupported")
        if self.state not in PRODUCT_OPERATION_STATES:
            raise ValueError("operation summary state is unsupported")
        if self.phase not in PRODUCT_LIFECYCLE_PHASES:
            raise ValueError("operation summary phase is unsupported")
        _nonnegative(self.job_count, "job_count")
        failed = _nonnegative(self.failed_job_count, "failed_job_count")
        if failed > self.job_count:
            raise ValueError("failed_job_count cannot exceed job_count")
        _nonnegative(self.output_artifact_count, "output_artifact_count")
        if self.failure_code is not None and (
            not isinstance(self.failure_code, str)
            or _SAFE_ERROR_CODE.fullmatch(self.failure_code) is None
        ):
            raise ValueError("failure_code must be a stable safe code")
        _positive(self.created_at_ns, "created_at_ns")
        _positive(self.updated_at_ns, "updated_at_ns")
        if self.updated_at_ns < self.created_at_ns:
            raise ValueError("updated_at_ns cannot precede created_at_ns")
        _nonnegative(self.event_cursor, "event_cursor")

    @classmethod
    def from_snapshot(
        cls, snapshot: ProductOperationSnapshot
    ) -> "ProductStateOperationSummary":
        if not isinstance(snapshot, ProductOperationSnapshot):
            raise TypeError("snapshot must be ProductOperationSnapshot")
        job_failure_codes = tuple(
            job.failure.code for job in snapshot.jobs if job.failure is not None
        )
        failure_code = (
            snapshot.failure.code
            if snapshot.failure is not None
            else min(job_failure_codes, default=None)
        )
        return cls(
            schema_version=PRODUCT_STATE_SCHEMA_VERSION,
            generation=snapshot.generation,
            operation_id=snapshot.operation_id,
            source_authority=snapshot.source_authority,
            source_revision=snapshot.source_revision,
            mode=snapshot.mode,
            state=snapshot.state,
            phase=snapshot.phase,
            job_count=len(snapshot.jobs),
            failed_job_count=len(job_failure_codes),
            output_artifact_count=sum(
                len(job.output_artifact_ids) for job in snapshot.jobs
            ),
            failure_code=failure_code,
            created_at_ns=snapshot.created_at_ns,
            updated_at_ns=snapshot.updated_at_ns,
            event_cursor=snapshot.event_cursor,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "generation": self.generation,
            "operation_id": self.operation_id,
            "source_authority": self.source_authority,
            "source_revision": self.source_revision,
            "mode": self.mode,
            "state": self.state,
            "phase": self.phase,
            "job_count": self.job_count,
            "failed_job_count": self.failed_job_count,
            "output_artifact_count": self.output_artifact_count,
            "failure_code": self.failure_code,
            "created_at_ns": self.created_at_ns,
            "updated_at_ns": self.updated_at_ns,
            "event_cursor": self.event_cursor,
        }


@dataclass(frozen=True)
class ProductStateOperationSection:
    provider_id: str
    after_operation_id: str | None
    next_operation_id: str | None
    has_more: bool
    requested_limit: int
    operations: tuple[ProductStateOperationSummary, ...]
    omitted_item_count: int
    health: ProductStateProviderHealth
    watermark: ProductStateProviderWatermark

    def __post_init__(self) -> None:
        _provider_id(self.provider_id)
        if self.after_operation_id is not None:
            _opaque_id(self.after_operation_id, "after_operation_id")
        if self.next_operation_id is not None:
            _opaque_id(self.next_operation_id, "next_operation_id")
        if not isinstance(self.has_more, bool):
            raise TypeError("has_more must be boolean")
        limit = _page_limit(self.requested_limit, "requested_limit")
        operations = tuple(self.operations)
        if any(
            not isinstance(item, ProductStateOperationSummary) for item in operations
        ):
            raise TypeError("operations must contain ProductStateOperationSummary")
        operations = tuple(sorted(operations, key=lambda item: item.operation_id))
        if len(operations) > limit:
            raise ValueError("operation section exceeds its requested limit")
        if len({item.operation_id for item in operations}) != len(operations):
            raise ValueError("operation section identities must be unique")
        object.__setattr__(self, "operations", operations)
        omitted = _nonnegative(self.omitted_item_count, "omitted_item_count")
        if len(operations) + omitted > limit:
            raise ValueError("operation section attempts exceed its requested limit")
        if not isinstance(self.health, ProductStateProviderHealth):
            raise TypeError("operation section health is invalid")
        if self.health.provider_id != self.provider_id:
            raise ValueError("operation section health belongs to another provider")
        if not isinstance(self.watermark, ProductStateProviderWatermark):
            raise TypeError("operation section watermark is invalid")
        if self.watermark.provider_id != self.provider_id:
            raise ValueError("operation section watermark belongs to another provider")
        if self.watermark.page_after != self.after_operation_id:
            raise ValueError("operation section after cursor differs from watermark")
        if self.watermark.page_next != self.next_operation_id:
            raise ValueError("operation section next cursor differs from watermark")
        if self.watermark.has_more != self.has_more:
            raise ValueError("operation section paging differs from watermark")
        if {item.item_id for item in self.watermark.item_watermarks} != {
            item.operation_id for item in operations
        }:
            raise ValueError("operation section items differ from watermark")
        if (
            self.has_more
            and self.health.state != "unavailable"
            and self.health.completeness != "partial"
        ):
            raise ValueError("a continuing operation page cannot be complete")
        if omitted and self.health.state == "available":
            raise ValueError("an operation section with omissions cannot be available")

    def as_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "page": {
                "after_operation_id": self.after_operation_id,
                "next_operation_id": self.next_operation_id,
                "has_more": self.has_more,
                "requested_limit": self.requested_limit,
            },
            "operations": [operation.as_dict() for operation in self.operations],
            "omitted_item_count": self.omitted_item_count,
            "health": self.health.as_dict(),
            "watermark": self.watermark.as_dict(),
        }


@dataclass(frozen=True)
class ProductStateArtifactSection:
    provider_id: str
    after_artifact_id: str | None
    next_artifact_id: str | None
    has_more: bool
    requested_limit: int
    artifacts: tuple[ProductStateArtifactSummary, ...]
    health: ProductStateProviderHealth
    watermark: ProductStateProviderWatermark

    def __post_init__(self) -> None:
        _provider_id(self.provider_id)
        if self.after_artifact_id is not None:
            _artifact_id(self.after_artifact_id, "after_artifact_id")
        if self.next_artifact_id is not None:
            _artifact_id(self.next_artifact_id, "next_artifact_id")
        if not isinstance(self.has_more, bool):
            raise TypeError("has_more must be boolean")
        limit = _page_limit(self.requested_limit, "requested_limit")
        artifacts = tuple(self.artifacts)
        if any(not isinstance(item, ProductStateArtifactSummary) for item in artifacts):
            raise TypeError("artifacts must contain ProductStateArtifactSummary")
        artifacts = tuple(sorted(artifacts, key=lambda item: item.artifact_id))
        if len(artifacts) > limit:
            raise ValueError("artifact section exceeds its requested limit")
        if len({item.artifact_id for item in artifacts}) != len(artifacts):
            raise ValueError("artifact section identities must be unique")
        object.__setattr__(self, "artifacts", artifacts)
        if not isinstance(self.health, ProductStateProviderHealth):
            raise TypeError("artifact section health is invalid")
        if self.health.provider_id != self.provider_id:
            raise ValueError("artifact section health belongs to another provider")
        if not isinstance(self.watermark, ProductStateProviderWatermark):
            raise TypeError("artifact section watermark is invalid")
        if self.watermark.provider_id != self.provider_id:
            raise ValueError("artifact section watermark belongs to another provider")
        if self.watermark.page_after != self.after_artifact_id:
            raise ValueError("artifact section after cursor differs from watermark")
        if self.watermark.page_next != self.next_artifact_id:
            raise ValueError("artifact section next cursor differs from watermark")
        if self.watermark.has_more != self.has_more:
            raise ValueError("artifact section paging differs from watermark")
        if {item.item_id for item in self.watermark.item_watermarks} != {
            item.artifact_id for item in artifacts
        }:
            raise ValueError("artifact section items differ from watermark")
        expected_next = (
            artifacts[-1].artifact_id if artifacts else self.after_artifact_id
        )
        if self.next_artifact_id != expected_next:
            raise ValueError("artifact section next cursor is not its page tail")
        if self.has_more and self.health.completeness != "partial":
            raise ValueError("a continuing artifact page cannot be complete")

    def as_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "page": {
                "after_artifact_id": self.after_artifact_id,
                "next_artifact_id": self.next_artifact_id,
                "has_more": self.has_more,
                "requested_limit": self.requested_limit,
            },
            "artifacts": [artifact.as_dict() for artifact in self.artifacts],
            "health": self.health.as_dict(),
            "watermark": self.watermark.as_dict(),
        }


@dataclass(frozen=True)
class ProductStateSupplementalSection:
    """One bounded domain-specific read with no generic mapping pass-through."""

    provider_id: str
    after_item_id: str | None
    next_item_id: str | None
    requested_limit: int
    items: tuple[ProductStateSupplementalItem, ...]
    omitted_item_count: int
    has_more: bool
    health: ProductStateProviderHealth
    watermark: ProductStateProviderWatermark

    def __post_init__(self) -> None:
        _provider_id(self.provider_id)
        if self.after_item_id is not None:
            _opaque_id(self.after_item_id, "after_item_id")
        if self.next_item_id is not None:
            _opaque_id(self.next_item_id, "next_item_id")
        limit = _page_limit(self.requested_limit, "requested_limit")
        items = tuple(self.items)
        if any(not isinstance(item, ProductStateSupplementalItem) for item in items):
            raise TypeError(
                "supplemental items must use explicit ProductStateSupplementalItem contracts"
            )
        items = tuple(sorted(items, key=lambda item: item.item_id))
        if len(items) > limit:
            raise ValueError("supplemental section exceeds its requested limit")
        if len({item.item_id for item in items}) != len(items):
            raise ValueError("supplemental section identities must be unique")
        for item in items:
            _opaque_id(item.item_id, "supplemental item_id")
        object.__setattr__(self, "items", items)
        omitted = _nonnegative(self.omitted_item_count, "omitted_item_count")
        if len(items) + omitted > limit:
            raise ValueError("supplemental section attempts exceed its requested limit")
        if not isinstance(self.has_more, bool):
            raise TypeError("has_more must be boolean")
        if not isinstance(self.health, ProductStateProviderHealth):
            raise TypeError("supplemental section health is invalid")
        if self.health.provider_id != self.provider_id:
            raise ValueError("supplemental section health belongs to another provider")
        if not isinstance(self.watermark, ProductStateProviderWatermark):
            raise TypeError("supplemental section watermark is invalid")
        if self.watermark.provider_id != self.provider_id:
            raise ValueError(
                "supplemental section watermark belongs to another provider"
            )
        if self.watermark.page_after != self.after_item_id:
            raise ValueError("supplemental section after cursor differs from watermark")
        expected_next = items[-1].item_id if items else self.after_item_id
        if self.next_item_id != expected_next:
            raise ValueError("supplemental section next cursor is not its page tail")
        if self.watermark.page_next != self.next_item_id:
            raise ValueError("supplemental section next cursor differs from watermark")
        if self.watermark.has_more != self.has_more:
            raise ValueError("supplemental section paging differs from watermark")
        if {item.item_id for item in self.watermark.item_watermarks} != {
            item.item_id for item in items
        }:
            raise ValueError("supplemental section items differ from watermark")
        if self.has_more and self.health.completeness != "partial":
            raise ValueError("a truncated supplemental section cannot be complete")
        if omitted and self.health.state == "available":
            raise ValueError(
                "a supplemental section with omissions cannot be available"
            )

    def as_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "page": {
                "after_item_id": self.after_item_id,
                "next_item_id": self.next_item_id,
                "requested_limit": self.requested_limit,
                "has_more": self.has_more,
            },
            "items": [item.as_dict() for item in self.items],
            "omitted_item_count": self.omitted_item_count,
            "health": self.health.as_dict(),
            "watermark": self.watermark.as_dict(),
        }


@dataclass(frozen=True)
class ProductStateSupplementalSnapshot:
    """One bounded supplemental-provider page without core-section rereads."""

    schema_version: int
    collection_started_at_ns: int
    collection_completed_at_ns: int
    section: ProductStateSupplementalSection

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_STATE_SCHEMA_VERSION:
            raise ValueError("product-state schema_version is unsupported")
        _positive(self.collection_started_at_ns, "collection_started_at_ns")
        _positive(self.collection_completed_at_ns, "collection_completed_at_ns")
        if self.collection_completed_at_ns < self.collection_started_at_ns:
            raise ValueError("product-state collection interval is reversed")
        if not isinstance(self.section, ProductStateSupplementalSection):
            raise TypeError("section must be ProductStateSupplementalSection")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "collection_started_at_ns": self.collection_started_at_ns,
            "collection_completed_at_ns": self.collection_completed_at_ns,
            "section": self.section.as_dict(),
        }


class ProductStateOperationProvider(Protocol):
    provider_id: str

    def read_operations(
        self,
        *,
        after_operation_id: str | None,
        limit: int,
        observed_at_ns: int,
        cancellation_requested: Callable[[], bool] | None = None,
    ) -> ProductStateOperationSection: ...


class ProductStateArtifactProvider(Protocol):
    provider_id: str

    def read_artifacts(
        self,
        *,
        after_artifact_id: str | None,
        limit: int,
        observed_at_ns: int,
    ) -> ProductStateArtifactSection: ...


class ProductStateSupplementalProvider(Protocol):
    provider_id: str

    def read_supplemental(
        self,
        *,
        after_item_id: str | None,
        limit: int,
        observed_at_ns: int,
    ) -> ProductStateSupplementalSection: ...


def _page_health(
    provider_id: str,
    *,
    observed_at_ns: int,
    has_more: bool,
) -> ProductStateProviderHealth:
    return ProductStateProviderHealth(
        provider_id=provider_id,
        state="available",
        freshness="fresh",
        completeness="partial" if has_more else "complete",
        observed_at_ns=observed_at_ns,
    )


_TERMINAL_OPERATION_STATES = frozenset({"completed", "failed", "cancelled"})
TERMINAL_SUMMARY_CACHE_SCHEMA_VERSION = 1
MAX_TERMINAL_SUMMARY_CACHE_ENTRIES = 4096
MAX_TERMINAL_SUMMARY_CACHE_BYTES = 8 * 1024 * 1024
_MAX_TERMINAL_SUMMARY_CACHE_FILES = 64
_MAX_PROJECTION_SOURCE_BYTES = 4 * 1024 * 1024
_STREAM_HEAD_HASH = re.compile(r"^[0-9a-f]{64}$")
_SUMMARY_FIELDS = frozenset(ProductStateOperationSummary.__dataclass_fields__)
_CACHE_ENTRY_FIELDS = frozenset(
    {"operation_id", "stream_id", "stream_sequence", "stream_head_hash", "summary"}
)
_CACHE_ENVELOPE_FIELDS = frozenset(
    {"schema_version", "projection", "history", "entries", "sha256"}
)
_projection_fingerprint_lock = threading.Lock()
_projection_fingerprint_value: list[str | None] = []


def _projection_fingerprint() -> str | None:
    """Wave 10: digest of the code that turns an operation stream into a summary.

    A cached terminal summary is valid only for the projection code that wrote
    it, so a source update invalidates the whole cache. Unreadable source
    disables the cache (fail closed).
    """

    with _projection_fingerprint_lock:
        if not _projection_fingerprint_value:
            value: str | None
            try:
                from . import (
                    durable_operation_graph,
                    operation_graph_contracts,
                    product_operation_contracts,
                )

                digest = hashlib.sha256()
                for module in (
                    sys.modules[__name__],
                    product_operation_contracts,
                    durable_operation_graph,
                    operation_graph_contracts,
                ):
                    path = getattr(module, "__file__", None)
                    if not isinstance(path, str) or not path.endswith(".py"):
                        raise ValueError("projection source is unavailable")
                    with open(path, "rb") as handle:
                        data = handle.read(_MAX_PROJECTION_SOURCE_BYTES + 1)
                    if len(data) > _MAX_PROJECTION_SOURCE_BYTES:
                        raise ValueError("projection source exceeds its bound")
                    name = module.__name__.encode("utf-8")
                    digest.update(len(name).to_bytes(4, "big") + name)
                    digest.update(len(data).to_bytes(8, "big") + data)
                value = digest.hexdigest()
            except Exception:
                value = None
            _projection_fingerprint_value.append(value)
        return _projection_fingerprint_value[0]


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("utf-8")


def _cached_terminal_summary(
    operation_id: str, stream_id: str, entry: object
) -> ProductStateOperationSummary | None:
    """Rebuild one cached terminal summary, or None unless every binding checks out."""

    if not isinstance(entry, dict) or set(entry) != _CACHE_ENTRY_FIELDS:
        return None
    if entry["operation_id"] != operation_id or entry["stream_id"] != stream_id:
        return None
    sequence = entry["stream_sequence"]
    head_hash = entry["stream_head_hash"]
    data = entry["summary"]
    if type(sequence) is not int or sequence < 1:
        return None
    if not isinstance(head_hash, str) or _STREAM_HEAD_HASH.fullmatch(head_hash) is None:
        return None
    if not isinstance(data, dict) or set(data) != _SUMMARY_FIELDS:
        return None
    summary = ProductStateOperationSummary(**data)
    if (
        summary.operation_id != operation_id
        or summary.state not in _TERMINAL_OPERATION_STATES
        or summary.source_authority != "durable_operation_graph"
        or summary.event_cursor != sequence
        or _canonical_json(summary.as_dict()) != _canonical_json(data)
    ):
        return None
    return summary


class _TerminalSummaryCacheFile:
    """Wave 10: one persisted, advisory terminal-operation summary file.

    Entries bind an operation to its exact (stream_id, stream_sequence,
    stream_head_hash); readers verify that against the live stream before use.
    The envelope binds the store's (store_id, inode, schema, history revision),
    so an out-of-band UPDATE/DELETE that leaves the stream heads unchanged still
    invalidates every entry. The file is reparsed only when its (mtime_ns, size,
    inode) changes, and a corrupt, oversized, tampered or foreign-projection file
    reads as empty.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._signature: object = None
        self._loaded = False
        self._history: object = None
        self._entries: dict[str, object] = {}

    def entries(self, history: list[object]) -> dict[str, object]:
        # The returned mapping is replaced, never mutated, so callers may hold it.
        with self._lock:
            self._refresh_locked()
            return self._entries if self._history == history else {}

    def _refresh_locked(self) -> None:
        try:
            status = os.lstat(self.path)
        except FileNotFoundError:
            signature: object = "missing"
        except OSError:
            self._signature, self._loaded, self._entries = None, False, {}
            return
        else:
            signature = (status.st_mtime_ns, status.st_size, status.st_ino)
        if self._loaded and signature == self._signature:
            return
        self._signature = signature
        self._loaded = True
        self._history, self._entries = None, {}
        if signature == "missing":
            return
        try:
            if not stat.S_ISREG(status.st_mode) or status.st_size > MAX_TERMINAL_SUMMARY_CACHE_BYTES:
                return
            # No symlink TOCTOU: never follow a link, and read only the regular file lstat saw.
            descriptor = os.open(
                self.path,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0),
            )
            try:
                handle = os.fdopen(descriptor, "rb")
            except BaseException:
                os.close(descriptor)
                raise
            with handle:
                opened = os.fstat(handle.fileno())
                if (
                    not stat.S_ISREG(opened.st_mode)
                    or (opened.st_dev, opened.st_ino) != (status.st_dev, status.st_ino)
                    or opened.st_size > MAX_TERMINAL_SUMMARY_CACHE_BYTES
                ):
                    return
                raw = handle.read(MAX_TERMINAL_SUMMARY_CACHE_BYTES + 1)
            if len(raw) > MAX_TERMINAL_SUMMARY_CACHE_BYTES:
                return
            envelope = json.loads(raw.decode("utf-8"))
            fingerprint = _projection_fingerprint()
            if (
                fingerprint is None
                or not isinstance(envelope, dict)
                or set(envelope) != _CACHE_ENVELOPE_FIELDS
                or type(envelope["schema_version"]) is not int
                or envelope["schema_version"] != TERMINAL_SUMMARY_CACHE_SCHEMA_VERSION
                or envelope["projection"] != fingerprint
                or not isinstance(envelope["history"], list)
                or not isinstance(envelope["entries"], dict)
                or len(envelope["entries"]) > MAX_TERMINAL_SUMMARY_CACHE_ENTRIES
                or envelope["sha256"]
                != hashlib.sha256(_canonical_json(envelope["entries"])).hexdigest()
            ):
                return
            self._history, self._entries = envelope["history"], envelope["entries"]
        except Exception:
            self._history, self._entries = None, {}

    def write(
        self,
        staged: dict[str, dict[str, object]],
        stale: dict[str, object],
        history: list[object],
    ) -> None:
        """Merge and atomically replace the file. Best effort: errors leave it as it was.

        Entries recorded under another store history are dropped, never merged.
        """

        with self._lock:
            fingerprint = _projection_fingerprint()
            if fingerprint is None:
                return
            self._refresh_locked()
            current = self._entries if self._history == history else {}
            merged = dict(current)
            for operation_id, entry in stale.items():
                if merged.get(operation_id) == entry:
                    del merged[operation_id]
            merged.update(staged)
            if merged == current and self._history == history:
                return
            if len(merged) > MAX_TERMINAL_SUMMARY_CACHE_ENTRIES:

                def recency(item: tuple[str, object]) -> tuple[int, str]:
                    entry = item[1]
                    summary = entry.get("summary") if isinstance(entry, dict) else None
                    updated = summary.get("updated_at_ns") if isinstance(summary, dict) else None
                    return (updated if type(updated) is int else 0, item[0])

                kept = sorted(merged.items(), key=recency)[-MAX_TERMINAL_SUMMARY_CACHE_ENTRIES:]
                merged = dict(kept)
            body = _canonical_json(merged)
            data = _canonical_json({
                "schema_version": TERMINAL_SUMMARY_CACHE_SCHEMA_VERSION,
                "projection": fingerprint,
                "history": history,
                "entries": merged,
                "sha256": hashlib.sha256(body).hexdigest(),
            })
            if len(data) > MAX_TERMINAL_SUMMARY_CACHE_BYTES:
                return
            temporary = self.path.parent / (
                f".{self.path.name}.{os.getpid()}.{threading.get_ident()}."
                f"{secrets.token_hex(6)}.tmp"
            )
            flags = (
                os.O_WRONLY | os.O_CREAT | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            )
            try:
                descriptor = os.open(temporary, flags, 0o600)
                try:
                    handle = os.fdopen(descriptor, "wb")
                except BaseException:
                    os.close(descriptor)
                    raise
                with handle:
                    handle.write(data)
                    handle.flush()
                os.replace(temporary, self.path)
            except OSError:
                with contextlib.suppress(OSError):
                    os.unlink(temporary)
                return
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(temporary)
                raise
            self._history, self._entries = history, merged
            try:
                status = os.lstat(self.path)
                self._signature = (status.st_mtime_ns, status.st_size, status.st_ino)
            except OSError:
                self._loaded = False


_terminal_cache_files: OrderedDict[str, _TerminalSummaryCacheFile] = OrderedDict()
_terminal_cache_files_lock = threading.Lock()


def _terminal_summary_cache_path(event_store: object) -> Path | None:
    database_path = getattr(event_store, "database_path", None)
    if database_path is None:
        return None
    database_path = Path(os.fspath(database_path))
    return database_path.parent / f"{database_path.stem}.terminal-operation-summaries.json"


def _terminal_summary_cache_for(event_store: object) -> _TerminalSummaryCacheFile | None:
    path = _terminal_summary_cache_path(event_store)
    if path is None:
        return None
    key = os.path.normcase(os.path.abspath(path))
    with _terminal_cache_files_lock:
        cache = _terminal_cache_files.get(key)
        if cache is None:
            cache = _TerminalSummaryCacheFile(Path(key))
            _terminal_cache_files[key] = cache
            while len(_terminal_cache_files) > _MAX_TERMINAL_SUMMARY_CACHE_FILES:
                _terminal_cache_files.popitem(last=False)
        else:
            _terminal_cache_files.move_to_end(key)
        return cache


def _store_history_token(event_store: object) -> list[object] | None:
    """The store's (store_id, inode, schema, history revision) as JSON, or None to disable the cache."""

    read_history = getattr(event_store, "context_history_revision", None)
    if not callable(read_history):
        return None
    try:
        token = read_history()
    except Exception:
        return None
    if (
        not isinstance(token, tuple)
        or len(token) != 4
        or not isinstance(token[0], str)
        or not token[0]
        or any(type(item) is not int for item in token[1:])
    ):
        return None
    return list(token)


def _terminal_summary_cache_writable(event_store: object, path: Path) -> bool:
    if getattr(event_store, "read_only", False):
        return False
    try:
        return os.access(path.parent, os.W_OK) and (
            not os.path.lexists(path) or os.access(path, os.W_OK)
        )
    except OSError:
        return False


def _unmodified(instance: object, name: str, function: object) -> bool:
    """True only when instance.name is the stock method: no subclass or instance override."""

    return getattr(getattr(instance, name, None), "__func__", None) is function


class _TerminalSummaryPass:
    """Wave 10: one read_operations pass over the persisted terminal summary cache.

    Only unmodified directory/source/authority types take part, so scripted or
    overridden readers keep their exact behavior. Every failure is a cache miss
    except product-state cancellation, which always propagates.
    """

    def __init__(self, directory: ProductOperationProjectionDirectory) -> None:
        self._directory = directory
        self._enabled = (
            _unmodified(directory, "snapshot", ProductOperationProjectionDirectory.snapshot)
            and _projection_fingerprint() is not None
        )
        self._attempted: set[str] = set()
        self._files: dict[
            int,
            tuple[object, _TerminalSummaryCacheFile | None, dict[str, object], list[object] | None],
        ] = {}
        self._staged: dict[int, dict[str, dict[str, object]]] = {}
        self._stale: dict[int, dict[str, object]] = {}

    def _authority(self, operation_id: str) -> DurableOperationGraphAuthority | None:
        if not self._enabled:
            return None
        sources = getattr(self._directory, "_sources", None)
        lock = getattr(self._directory, "_lock", None)
        if not isinstance(sources, dict) or lock is None:
            return None
        with lock:
            source = sources.get(operation_id)
        if not isinstance(source, DurableGraphProjectionSource) or not _unmodified(
            source, "snapshot", DurableGraphProjectionSource.snapshot
        ):
            return None
        authority = source.authority
        if (
            not isinstance(authority, DurableOperationGraphAuthority)
            or authority.operation_id != operation_id
            or not _unmodified(
                authority,
                "snapshot_with_stream_position",
                DurableOperationGraphAuthority.snapshot_with_stream_position,
            )
        ):
            return None
        return authority

    def _file(
        self, authority: DurableOperationGraphAuthority
    ) -> tuple[object, _TerminalSummaryCacheFile | None, dict[str, object], list[object] | None]:
        # One history read per store per pass; without a verifiable history the cache is off.
        store = authority.event_store
        found = self._files.get(id(store))
        if found is None or found[0] is not store:
            cache = _terminal_summary_cache_for(store)
            history = None if cache is None else _store_history_token(store)
            if history is None:
                cache = None
            found = (store, cache, {} if cache is None else cache.entries(history), history)
            self._files[id(store)] = found
        return found

    def lookup(
        self, operation_id: str
    ) -> tuple[ProductStateOperationSummary, ProductStateItemWatermark] | None:
        if operation_id in self._attempted:
            return None
        self._attempted.add(operation_id)
        try:
            authority = self._authority(operation_id)
            if authority is None:
                return None
            store, cache, entries, _history = self._file(authority)
            entry = entries.get(operation_id) if cache is not None else None
            if entry is None:
                return None
            summary = _cached_terminal_summary(operation_id, authority.stream_id, entry)
            if summary is None:
                return None
            head = authority.read_stream_head(expected_sequence=summary.event_cursor)
            if (
                head is None
                or head[0] != summary.event_cursor
                or head[1] != entry["stream_head_hash"]
            ):
                self._stale.setdefault(id(store), {})[operation_id] = entry
                return None
            return summary, ProductStateItemWatermark(
                item_id=summary.operation_id,
                generation=summary.generation,
                revision=summary.source_revision,
                sequence=summary.event_cursor,
            )
        except ProductStateCollectionCancelled:
            raise
        except Exception:
            return None

    def remember(self, operation_id: str, summary: ProductStateOperationSummary) -> None:
        try:
            if (
                summary.operation_id != operation_id
                or summary.state not in _TERMINAL_OPERATION_STATES
                or summary.source_authority != "durable_operation_graph"
            ):
                return
            authority = self._authority(operation_id)
            if authority is None:
                return
            position = authority.cached_stream_position()
            if position is None:
                return
            sequence, head_hash = position
            if (
                type(sequence) is not int
                or sequence < 1
                or summary.event_cursor != sequence
                or not isinstance(head_hash, str)
                or _STREAM_HEAD_HASH.fullmatch(head_hash) is None
            ):
                return
            store, cache, entries, _history = self._file(authority)
            if cache is None:
                return
            entry: dict[str, object] = {
                "operation_id": operation_id,
                "stream_id": authority.stream_id,
                "stream_sequence": sequence,
                "stream_head_hash": head_hash,
                "summary": summary.as_dict(),
            }
            if entries.get(operation_id) != entry:
                self._staged.setdefault(id(store), {})[operation_id] = entry
        except ProductStateCollectionCancelled:
            raise
        except Exception:
            return

    def flush(self) -> None:
        """Persist this pass's changes once per store; never fails the read."""

        for key, (store, cache, _entries, history) in self._files.items():
            staged = self._staged.get(key, {})
            stale = self._stale.get(key, {})
            if cache is None or history is None or (not staged and not stale):
                continue
            try:
                if _terminal_summary_cache_writable(store, cache.path):
                    cache.write(staged, stale, history)
            except Exception:
                continue


class _OperationMissing(LookupError):
    """A registered operation returned no snapshot of its own identity."""


class ProductOperationDirectoryStateProvider:
    """Explicit bounded adapter over registered normalized operations."""

    provider_id = "product-operation-directory"

    def __init__(self, directory: ProductOperationProjectionDirectory) -> None:
        if not isinstance(directory, ProductOperationProjectionDirectory):
            raise TypeError("directory must be ProductOperationProjectionDirectory")
        self._directory = directory

    def _read_operation(
        self, operation_id: str
    ) -> tuple[ProductOperationSnapshot, ProductStateItemWatermark]:
        snapshot = self._directory.snapshot(operation_id)
        if (
            not isinstance(snapshot, ProductOperationSnapshot)
            or snapshot.operation_id != operation_id
        ):
            raise _OperationMissing(operation_id)
        return snapshot, ProductStateItemWatermark(
            item_id=snapshot.operation_id,
            generation=snapshot.generation,
            revision=snapshot.source_revision,
            sequence=snapshot.event_cursor,
        )

    def read_operations(
        self,
        *,
        after_operation_id: str | None,
        limit: int,
        observed_at_ns: int,
        cancellation_requested: Callable[[], bool] | None = None,
    ) -> ProductStateOperationSection:
        requested_limit = _page_limit(limit, "limit")
        observed = _positive(observed_at_ns, "observed_at_ns")
        if cancellation_requested is not None and not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable or null")
        _raise_if_cancelled(cancellation_requested)
        directory_page = self._directory.operation_id_page(
            after_operation_id=after_operation_id,
            limit=requested_limit + 1,
        )
        page = directory_page.operation_ids
        has_more = len(page) > requested_limit
        selected_ids = page[:requested_limit]
        next_operation_id = selected_ids[-1] if selected_ids else after_operation_id
        operations: list[ProductStateOperationSummary] = []
        watermarks: list[ProductStateItemWatermark] = []
        failure_codes: set[str] = set()
        # Read the page through one pinned event-store snapshot so it shares a
        # connection instead of opening one per operation.  Anything that does
        # not read cleanly under the pin is read again on its own, exactly as
        # before, so a pin older than another thread's cache costs one retry
        # and never a result.
        # Wave 10: an unchanged terminal operation is served from its persisted
        # summary once its live stream head matches; anything else is read as before.
        terminal_cache = _TerminalSummaryPass(self._directory)
        pinned_reads: dict[
            str,
            tuple[
                ProductOperationSnapshot | ProductStateOperationSummary,
                ProductStateItemWatermark,
            ],
        ] = {}
        # Wave 11: summaries verified before a cancellation are persisted, so a
        # cancelled cold poll still advances the next one. The flush runs after
        # the pinned session has closed and can never mask the real outcome.
        try:
            if selected_ids:
                with ExitStack() as session:
                    try:
                        pinned = session.enter_context(
                            self._directory.read_session(selected_ids)
                        )
                    except ProductStateCollectionCancelled:
                        raise
                    except Exception:
                        # No pin: every operation is read on its own below.
                        pinned = False
                    if pinned:
                        for operation_id in selected_ids:
                            _raise_if_cancelled(cancellation_requested)
                            cached = terminal_cache.lookup(operation_id)
                            if cached is not None:
                                pinned_reads[operation_id] = cached
                                continue
                            try:
                                snapshot, item_watermark = self._read_operation(
                                    operation_id
                                )
                            except ProductStateCollectionCancelled:
                                raise
                            except Exception:
                                continue
                            pinned_summary = ProductStateOperationSummary.from_snapshot(
                                snapshot
                            )
                            terminal_cache.remember(operation_id, pinned_summary)
                            pinned_reads[operation_id] = (pinned_summary, item_watermark)
            for operation_id in selected_ids:
                result = pinned_reads.get(operation_id)
                if result is None:
                    _raise_if_cancelled(cancellation_requested)
                    result = terminal_cache.lookup(operation_id)
                if result is None:
                    try:
                        result = self._read_operation(operation_id)
                    except _OperationMissing:
                        failure_codes.add("product_state.operation_missing")
                        continue
                    except ProductStateCollectionCancelled:
                        raise
                    except Exception:
                        failure_codes.add("product_state.operation_read_failed")
                        continue
                item, watermark = result
                if isinstance(item, ProductStateOperationSummary):
                    summary = item
                else:
                    summary = ProductStateOperationSummary.from_snapshot(item)
                    terminal_cache.remember(operation_id, summary)
                operations.append(summary)
                watermarks.append(watermark)
            _raise_if_cancelled(cancellation_requested)
        finally:
            try:
                terminal_cache.flush()
            except Exception:
                pass
        omitted = len(selected_ids) - len(operations)
        if omitted:
            state = "partial" if operations else "unavailable"
            health = ProductStateProviderHealth(
                provider_id=self.provider_id,
                state=state,
                freshness="unknown",
                completeness="partial" if operations else "unknown",
                observed_at_ns=observed,
                safe_error_code=sorted(failure_codes)[0],
            )
        else:
            health = _page_health(
                self.provider_id,
                observed_at_ns=observed,
                has_more=has_more,
            )
        watermark = ProductStateProviderWatermark(
            provider_id=self.provider_id,
            page_after=after_operation_id,
            page_next=next_operation_id,
            has_more=has_more,
            item_watermarks=tuple(watermarks),
            generation=directory_page.generation,
            revision=directory_page.revision,
        )
        return ProductStateOperationSection(
            provider_id=self.provider_id,
            after_operation_id=after_operation_id,
            next_operation_id=next_operation_id,
            has_more=has_more,
            requested_limit=requested_limit,
            operations=tuple(operations),
            omitted_item_count=omitted,
            health=health,
            watermark=watermark,
        )


class ProductArtifactStoreStateProvider:
    """Explicit bounded adapter over immutable product artifact manifests."""

    provider_id = "product-artifact-store"

    def __init__(self, store: ProductArtifactStore) -> None:
        if not isinstance(store, ProductArtifactStore):
            raise TypeError("store must be ProductArtifactStore")
        self._store = store

    def read_artifacts(
        self,
        *,
        after_artifact_id: str | None,
        limit: int,
        observed_at_ns: int,
    ) -> ProductStateArtifactSection:
        requested_limit = _page_limit(limit, "limit")
        observed = _positive(observed_at_ns, "observed_at_ns")
        directory_page = self._store.enumerate_manifest_page(
            after_artifact_id=after_artifact_id,
            limit=requested_limit + 1,
        )
        page = directory_page.manifests
        has_more = len(page) > requested_limit
        artifacts = tuple(
            ProductStateArtifactSummary.from_manifest(manifest)
            for manifest in page[:requested_limit]
        )
        next_artifact_id = artifacts[-1].artifact_id if artifacts else after_artifact_id
        health = _page_health(
            self.provider_id,
            observed_at_ns=observed,
            has_more=has_more,
        )
        watermark = ProductStateProviderWatermark(
            provider_id=self.provider_id,
            page_after=after_artifact_id,
            page_next=next_artifact_id,
            has_more=has_more,
            item_watermarks=tuple(
                ProductStateItemWatermark(
                    item_id=manifest.artifact_id,
                    change_token=manifest.sha256,
                )
                for manifest in artifacts
            ),
            revision=directory_page.revision,
        )
        return ProductStateArtifactSection(
            provider_id=self.provider_id,
            after_artifact_id=after_artifact_id,
            next_artifact_id=next_artifact_id,
            has_more=has_more,
            requested_limit=requested_limit,
            artifacts=artifacts,
            health=health,
            watermark=watermark,
        )


@dataclass(frozen=True)
class ProductStateSnapshot:
    """One non-atomic bounded read across independent product authorities."""

    schema_version: int
    collection_started_at_ns: int
    collection_completed_at_ns: int
    cross_provider_atomic: bool
    health: ProductStateProviderHealth
    operations: ProductStateOperationSection
    artifacts: ProductStateArtifactSection
    vector_watermark: ProductStateVectorWatermark
    supplemental: tuple[ProductStateSupplementalSection, ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_STATE_SCHEMA_VERSION:
            raise ValueError("product-state schema_version is unsupported")
        _positive(self.collection_started_at_ns, "collection_started_at_ns")
        _positive(self.collection_completed_at_ns, "collection_completed_at_ns")
        if self.collection_completed_at_ns < self.collection_started_at_ns:
            raise ValueError("product-state collection interval is reversed")
        if self.cross_provider_atomic is not False:
            raise ValueError("cross-provider product state cannot claim atomicity")
        if not isinstance(self.health, ProductStateProviderHealth):
            raise TypeError("aggregate health is invalid")
        if self.health.provider_id != "product-state":
            raise ValueError("aggregate health provider_id is invalid")
        if self.health.observed_at_ns != self.collection_completed_at_ns:
            raise ValueError("aggregate health timestamp differs from collection end")
        if not isinstance(self.operations, ProductStateOperationSection):
            raise TypeError("aggregate operation section is invalid")
        if not isinstance(self.artifacts, ProductStateArtifactSection):
            raise TypeError("aggregate artifact section is invalid")
        if not isinstance(self.vector_watermark, ProductStateVectorWatermark):
            raise TypeError("aggregate vector watermark is invalid")
        supplemental = tuple(self.supplemental)
        if any(
            not isinstance(item, ProductStateSupplementalSection)
            for item in supplemental
        ):
            raise TypeError("aggregate supplemental sections are invalid")
        supplemental = tuple(sorted(supplemental, key=lambda item: item.provider_id))
        if len(supplemental) > MAX_PRODUCT_STATE_SUPPLEMENTAL_PROVIDERS:
            raise ValueError("aggregate supplemental providers exceed their bound")
        if len({item.provider_id for item in supplemental}) != len(supplemental):
            raise ValueError("supplemental provider identities must be unique")
        object.__setattr__(self, "supplemental", supplemental)
        for observed_at_ns in (
            self.operations.health.observed_at_ns,
            self.artifacts.health.observed_at_ns,
            *(item.health.observed_at_ns for item in supplemental),
        ):
            if (
                not self.collection_started_at_ns
                <= observed_at_ns
                <= self.collection_completed_at_ns
            ):
                raise ValueError(
                    "provider observation falls outside collection interval"
                )
        expected = {
            self.operations.provider_id: self.operations.watermark,
            self.artifacts.provider_id: self.artifacts.watermark,
            **{item.provider_id: item.watermark for item in supplemental},
        }
        if len(expected) != 2 + len(supplemental):
            raise ValueError("product-state providers must use distinct identities")
        if {
            item.provider_id: item for item in self.vector_watermark.providers
        } != expected:
            raise ValueError("vector watermark differs from product-state sections")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "collection": {
                "started_at_ns": self.collection_started_at_ns,
                "completed_at_ns": self.collection_completed_at_ns,
                "cross_provider_atomic": self.cross_provider_atomic,
            },
            "health": self.health.as_dict(),
            "operations": self.operations.as_dict(),
            "artifacts": self.artifacts.as_dict(),
            "supplemental": {
                item.provider_id: item.as_dict() for item in self.supplemental
            },
            "vector_watermark": self.vector_watermark.as_dict(),
        }


def _unavailable_operation_section(
    provider_id: str,
    request: ProductStateReadRequest,
    observed_at_ns: int,
) -> ProductStateOperationSection:
    health = ProductStateProviderHealth(
        provider_id=provider_id,
        state="unavailable",
        freshness="unknown",
        completeness="unknown",
        observed_at_ns=observed_at_ns,
        safe_error_code="product_state.operations_unavailable",
    )
    watermark = ProductStateProviderWatermark(
        provider_id=provider_id,
        page_after=request.operations_after,
        page_next=request.operations_after,
        has_more=False,
        item_watermarks=(),
    )
    return ProductStateOperationSection(
        provider_id=provider_id,
        after_operation_id=request.operations_after,
        next_operation_id=request.operations_after,
        has_more=False,
        requested_limit=request.operations_limit,
        operations=(),
        omitted_item_count=0,
        health=health,
        watermark=watermark,
    )


def _unavailable_artifact_section(
    provider_id: str,
    request: ProductStateReadRequest,
    observed_at_ns: int,
) -> ProductStateArtifactSection:
    health = ProductStateProviderHealth(
        provider_id=provider_id,
        state="unavailable",
        freshness="unknown",
        completeness="unknown",
        observed_at_ns=observed_at_ns,
        safe_error_code="product_state.artifacts_unavailable",
    )
    watermark = ProductStateProviderWatermark(
        provider_id=provider_id,
        page_after=request.artifacts_after,
        page_next=request.artifacts_after,
        has_more=False,
        item_watermarks=(),
    )
    return ProductStateArtifactSection(
        provider_id=provider_id,
        after_artifact_id=request.artifacts_after,
        next_artifact_id=request.artifacts_after,
        has_more=False,
        requested_limit=request.artifacts_limit,
        artifacts=(),
        health=health,
        watermark=watermark,
    )


def _unavailable_supplemental_section(
    provider_id: str,
    after_item_id: str | None,
    requested_limit: int,
    observed_at_ns: int,
) -> ProductStateSupplementalSection:
    health = ProductStateProviderHealth(
        provider_id=provider_id,
        state="unavailable",
        freshness="unknown",
        completeness="unknown",
        observed_at_ns=observed_at_ns,
        safe_error_code="product_state.supplemental_unavailable",
    )
    watermark = ProductStateProviderWatermark(
        provider_id=provider_id,
        page_after=after_item_id,
        page_next=after_item_id,
        has_more=False,
        item_watermarks=(),
    )
    return ProductStateSupplementalSection(
        provider_id=provider_id,
        after_item_id=after_item_id,
        next_item_id=after_item_id,
        requested_limit=requested_limit,
        items=(),
        omitted_item_count=0,
        has_more=False,
        health=health,
        watermark=watermark,
    )


def _aggregate_health(
    health: tuple[ProductStateProviderHealth, ...], observed_at_ns: int
) -> ProductStateProviderHealth:
    states = tuple(item.state for item in health)
    if all(state == "available" for state in states):
        state, error = "available", None
    elif all(state == "unavailable" for state in states):
        state, error = "unavailable", "product_state.unavailable"
    else:
        state, error = "partial", "product_state.partial"
    freshness_values = tuple(item.freshness for item in health)
    if all(value == "fresh" for value in freshness_values):
        freshness = "fresh"
    elif "unknown" in freshness_values:
        freshness = "unknown"
    else:
        freshness = "stale"
    completeness_values = tuple(item.completeness for item in health)
    if all(value == "complete" for value in completeness_values):
        completeness = "complete"
    elif all(value == "unknown" for value in completeness_values):
        completeness = "unknown"
    else:
        completeness = "partial"
    return ProductStateProviderHealth(
        provider_id="product-state",
        state=state,
        freshness=freshness,
        completeness=completeness,
        observed_at_ns=observed_at_ns,
        safe_error_code=error,
    )


class _SharedProductStateRead:
    """One in-flight collection that identical concurrent reads wait for."""

    __slots__ = ("done", "snapshot", "error", "waiters", "started_order")

    def __init__(self, started_order: int) -> None:
        self.done = threading.Event()
        # Start order of this collection (taken under the shared lock); a
        # collection never replaces a recent result from one that started later.
        self.started_order = started_order
        self.snapshot: ProductStateSnapshot | None = None
        self.error: BaseException | None = None
        # Each waiting caller's own cancellation check (None: it never cancels).
        self.waiters: dict[object, Callable[[], bool] | None] = {}


class ProductStateProjection:
    """Stateless composition of explicit, independently-watermarked providers."""

    def __init__(
        self,
        operation_provider: ProductStateOperationProvider,
        artifact_provider: ProductStateArtifactProvider,
        *,
        supplemental_providers: Sequence[ProductStateSupplementalProvider] = (),
        clock_ns: Callable[[], int] = time.time_ns,
        provider_failure_sink: Callable[[str, Exception, int], None] | None = None,
    ) -> None:
        operation_provider_id = _provider_id(operation_provider.provider_id)
        artifact_provider_id = _provider_id(artifact_provider.provider_id)
        if isinstance(
            supplemental_providers, (str, bytes, bytearray)
        ) or not isinstance(supplemental_providers, Sequence):
            raise TypeError("supplemental_providers must be a sequence")
        supplemental = tuple(
            sorted(supplemental_providers, key=lambda item: item.provider_id)
        )
        if len(supplemental) > MAX_PRODUCT_STATE_SUPPLEMENTAL_PROVIDERS:
            raise ValueError("supplemental_providers exceed the provider bound")
        supplemental_ids = tuple(
            _provider_id(provider.provider_id) for provider in supplemental
        )
        all_provider_ids = (
            operation_provider_id,
            artifact_provider_id,
            *supplemental_ids,
        )
        if len(all_provider_ids) != len(set(all_provider_ids)):
            raise ValueError("product-state providers must use distinct identities")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        if provider_failure_sink is not None and not callable(provider_failure_sink):
            raise TypeError("provider_failure_sink must be callable or null")
        self._operation_provider = operation_provider
        self._artifact_provider = artifact_provider
        self._operation_provider_id = operation_provider_id
        self._artifact_provider_id = artifact_provider_id
        self._supplemental_providers = supplemental
        self._supplemental_provider_ids = supplemental_ids
        self._supplemental_by_id = dict(
            zip(supplemental_ids, supplemental, strict=True)
        )
        self._clock_ns = clock_ns
        self._provider_failure_sink = provider_failure_sink
        # read_shared only: in-flight collections and recent results, by request.
        self._shared_lock = threading.Lock()
        self._shared_reads: dict[object, _SharedProductStateRead] = {}
        # key -> (completed monotonic time, snapshot, collection start order).
        self._recent_reads: OrderedDict[
            object, tuple[float, ProductStateSnapshot, int]
        ] = OrderedDict()
        self._shared_read_order = itertools.count(1)

    @property
    def supplemental_provider_ids(self) -> tuple[str, ...]:
        return self._supplemental_provider_ids

    def _time(self, floor: int = 1) -> int:
        return max(_positive(self._clock_ns(), "clock_ns result"), floor)

    def _report_failure(
        self, provider_id: str, error: Exception, observed_at_ns: int
    ) -> None:
        sink = self._provider_failure_sink
        if sink is None:
            return
        try:
            sink(provider_id, error, observed_at_ns)
        except Exception:
            pass

    def read_supplemental_page(
        self,
        provider_id: str,
        *,
        after_item_id: str | None = None,
        limit: int = 50,
        cancellation_requested: Callable[[], bool] | None = None,
    ) -> ProductStateSupplementalSnapshot:
        """Read exactly one supplemental page and no operation/artifact rows."""

        validated_provider_id = _provider_id(provider_id)
        provider = self._supplemental_by_id.get(validated_provider_id)
        if provider is None:
            raise ValueError("supplemental provider is not registered")
        if after_item_id is not None:
            _opaque_id(after_item_id, "after_item_id")
        requested_limit = _page_limit(limit, "limit")
        if cancellation_requested is not None and not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable or null")
        _raise_if_cancelled(cancellation_requested)
        started_at_ns = self._time()
        observed_at_ns = self._time(started_at_ns)
        try:
            section = provider.read_supplemental(
                after_item_id=after_item_id,
                limit=requested_limit,
                observed_at_ns=observed_at_ns,
            )
            if (
                not isinstance(section, ProductStateSupplementalSection)
                or section.provider_id != validated_provider_id
                or section.after_item_id != after_item_id
                or section.requested_limit != requested_limit
            ):
                raise TypeError("supplemental provider returned an invalid section")
        except ProductStateCollectionCancelled:
            raise
        except Exception as exc:
            self._report_failure(validated_provider_id, exc, observed_at_ns)
            section = _unavailable_supplemental_section(
                validated_provider_id,
                after_item_id,
                requested_limit,
                observed_at_ns,
            )
        _raise_if_cancelled(cancellation_requested)
        completed_at_ns = self._time(observed_at_ns)
        return ProductStateSupplementalSnapshot(
            schema_version=PRODUCT_STATE_SCHEMA_VERSION,
            collection_started_at_ns=started_at_ns,
            collection_completed_at_ns=completed_at_ns,
            section=section,
        )

    def read_shared(
        self,
        request: ProductStateReadRequest | None = None,
        *,
        cancellation_requested: Callable[[], bool] | None = None,
        supplemental_provider_ids: Sequence[str] | None = None,
        max_age_seconds: float = 0.0,
    ) -> ProductStateSnapshot:
        """`read`, with identical concurrent polls sharing one collection.

        `max_age_seconds` > 0 (page-timer polls): the read may return an
        identical read's (same request and provider selection) snapshot
        completed at most that long ago, or wait for an identical collection
        already in flight instead of starting another, so slow sources are read
        once rather than once per waiting poll.

        `max_age_seconds` == 0 (the default): the read never returns a
        completed snapshot and never joins a collection that started before
        it, so a read that starts after a change never misses it.  It collects
        afresh; later polls may join that collection while it runs (when no
        older one is in flight) and may reuse its result once it completes.

        The first caller collects on its own thread; the collection stops at a
        cancellation point only once every waiting caller is cancelled.  Any
        caller whose own cancellation is requested raises
        `ProductStateCollectionCancelled`, even when the collection finished
        for the others; a joined caller stops waiting at once.  If the
        collection a caller joined was cancelled for everyone else, it collects
        again for itself.  A result never replaces a newer collection's result
        for later polls.  `read` itself is unchanged and never shares.
        """
        if request is None:
            request = ProductStateReadRequest()
        if cancellation_requested is not None and not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable or null")
        if (
            isinstance(max_age_seconds, bool)
            or not isinstance(max_age_seconds, (int, float))
            or not math.isfinite(max_age_seconds)
            or not 0 <= max_age_seconds <= MAX_PRODUCT_STATE_REUSE_SECONDS
        ):
            raise ValueError("max_age_seconds must be a finite number from 0 to 60")
        if supplemental_provider_ids is None:
            selection: tuple[str, ...] | None = None
        elif isinstance(
            supplemental_provider_ids, (str, bytes, bytearray)
        ) or not isinstance(supplemental_provider_ids, Sequence):
            selection = None
        else:
            selection = tuple(supplemental_provider_ids)
        key = (request, selection)
        try:
            hash(key)
        except TypeError:
            key = None
        if not isinstance(request, ProductStateReadRequest) or key is None or (
            selection is None and supplemental_provider_ids is not None
        ):
            # Invalid input: `read` raises exactly as it always has.
            return self.read(
                request,
                cancellation_requested=cancellation_requested,
                supplemental_provider_ids=supplemental_provider_ids,
            )
        while True:
            _raise_if_cancelled(cancellation_requested)
            token = object()
            with self._shared_lock:
                in_flight = self._shared_reads.get(key)
                if max_age_seconds > 0:
                    recent = self._recent_reads.get(key)
                    if recent is not None and time.monotonic() - recent[0] <= max_age_seconds:
                        return recent[1]
                    shared = in_flight
                else:
                    # Never join a collection that started before this read.
                    shared = None
                leading = shared is None
                if shared is None:
                    shared = _SharedProductStateRead(next(self._shared_read_order))
                    if in_flight is None:
                        # Later polls may coalesce onto this collection; an
                        # older in-flight one keeps its slot until it ends.
                        self._shared_reads[key] = shared
                shared.waiters[token] = cancellation_requested
            if leading:
                return self._collect_shared(
                    key, shared, request, selection, cancellation_requested
                )
            while not shared.done.wait(_SHARED_READ_WAIT_SECONDS):
                if cancellation_requested is not None and cancellation_requested():
                    with self._shared_lock:
                        shared.waiters.pop(token, None)
                    raise ProductStateCollectionCancelled(
                        "product-state collection cancelled"
                    )
            if cancellation_requested is not None and cancellation_requested():
                with self._shared_lock:
                    shared.waiters.pop(token, None)
                raise ProductStateCollectionCancelled(
                    "product-state collection cancelled"
                )
            if shared.error is None and shared.snapshot is not None:
                return shared.snapshot
            if shared.error is not None and not isinstance(
                shared.error, ProductStateCollectionCancelled
            ):
                raise shared.error
            # Everyone else gave up meanwhile; this caller has not, so collect again.

    def _collect_shared(
        self,
        key: object,
        shared: _SharedProductStateRead,
        request: ProductStateReadRequest,
        selection: tuple[str, ...] | None,
        cancellation_requested: Callable[[], bool] | None,
    ) -> ProductStateSnapshot:
        def everyone_cancelled() -> bool:
            with self._shared_lock:
                waiters = tuple(shared.waiters.values())
            return all(check is not None and check() for check in waiters)

        try:
            snapshot = self.read(
                request,
                cancellation_requested=everyone_cancelled,
                supplemental_provider_ids=selection,
            )
        except BaseException as exc:
            shared.error = exc
            raise
        else:
            shared.snapshot = snapshot
        finally:
            with self._shared_lock:
                if self._shared_reads.get(key) is shared:
                    del self._shared_reads[key]
                stored = self._recent_reads.get(key)
                if shared.snapshot is not None and (
                    stored is None or shared.started_order >= stored[2]
                ):
                    self._recent_reads[key] = (
                        time.monotonic(),
                        shared.snapshot,
                        shared.started_order,
                    )
                    self._recent_reads.move_to_end(key)
                    while len(self._recent_reads) > _MAX_RECENT_PRODUCT_STATE_READS:
                        self._recent_reads.popitem(last=False)
            shared.done.set()
        # The collection finished for the callers still waiting; a leader that
        # was itself cancelled meanwhile does not receive the snapshot.
        _raise_if_cancelled(cancellation_requested)
        return snapshot

    def read(
        self,
        request: ProductStateReadRequest | None = None,
        *,
        cancellation_requested: Callable[[], bool] | None = None,
        supplemental_provider_ids: Sequence[str] | None = None,
    ) -> ProductStateSnapshot:
        if request is None:
            request = ProductStateReadRequest()
        if not isinstance(request, ProductStateReadRequest):
            raise TypeError("request must be ProductStateReadRequest or null")
        if cancellation_requested is not None and not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable or null")
        if supplemental_provider_ids is None:
            selected_supplemental_provider_ids = self._supplemental_provider_ids
        else:
            if isinstance(
                supplemental_provider_ids, (str, bytes, bytearray)
            ) or not isinstance(supplemental_provider_ids, Sequence):
                raise TypeError("supplemental_provider_ids must be a sequence or null")
            selected_supplemental_provider_ids = tuple(
                _provider_id(provider_id) for provider_id in supplemental_provider_ids
            )
            if len(selected_supplemental_provider_ids) != len(
                set(selected_supplemental_provider_ids)
            ):
                raise ValueError("supplemental_provider_ids must be unique")
            if any(
                provider_id not in self._supplemental_by_id
                for provider_id in selected_supplemental_provider_ids
            ):
                raise ValueError(
                    "supplemental_provider_ids contains an unregistered provider"
                )
        if (
            request.supplemental_provider is not None
            and request.supplemental_provider not in self._supplemental_provider_ids
        ):
            raise ValueError("supplemental_provider is not registered")
        if (
            request.supplemental_provider is not None
            and request.supplemental_provider not in selected_supplemental_provider_ids
        ):
            raise ValueError("supplemental_provider is not selected")
        _raise_if_cancelled(cancellation_requested)
        started_at_ns = self._time()
        operation_observed_at_ns = self._time(started_at_ns)
        try:
            operations = self._operation_provider.read_operations(
                after_operation_id=request.operations_after,
                limit=request.operations_limit,
                observed_at_ns=operation_observed_at_ns,
                cancellation_requested=cancellation_requested,
            )
            if (
                not isinstance(operations, ProductStateOperationSection)
                or operations.provider_id != self._operation_provider_id
                or operations.after_operation_id != request.operations_after
                or operations.requested_limit != request.operations_limit
            ):
                raise TypeError("operation provider returned an invalid section")
        except ProductStateCollectionCancelled:
            raise
        except Exception as exc:
            self._report_failure(
                self._operation_provider_id, exc, operation_observed_at_ns
            )
            operations = _unavailable_operation_section(
                self._operation_provider_id,
                request,
                operation_observed_at_ns,
            )
        _raise_if_cancelled(cancellation_requested)
        artifact_observed_at_ns = self._time(operation_observed_at_ns)
        try:
            artifacts = self._artifact_provider.read_artifacts(
                after_artifact_id=request.artifacts_after,
                limit=request.artifacts_limit,
                observed_at_ns=artifact_observed_at_ns,
            )
            if (
                not isinstance(artifacts, ProductStateArtifactSection)
                or artifacts.provider_id != self._artifact_provider_id
                or artifacts.after_artifact_id != request.artifacts_after
                or artifacts.requested_limit != request.artifacts_limit
            ):
                raise TypeError("artifact provider returned an invalid section")
        except ProductStateCollectionCancelled:
            raise
        except Exception as exc:
            self._report_failure(
                self._artifact_provider_id, exc, artifact_observed_at_ns
            )
            artifacts = _unavailable_artifact_section(
                self._artifact_provider_id,
                request,
                artifact_observed_at_ns,
            )
        _raise_if_cancelled(cancellation_requested)
        supplemental_sections: list[ProductStateSupplementalSection] = []
        last_observed_at_ns = artifact_observed_at_ns
        supplemental_reads = tuple(
            (provider, provider_id)
            for provider, provider_id in zip(
                self._supplemental_providers,
                self._supplemental_provider_ids,
                strict=True,
            )
            if provider_id in selected_supplemental_provider_ids
            if request.supplemental_provider in (None, provider_id)
        )
        for provider, provider_id in supplemental_reads:
            _raise_if_cancelled(cancellation_requested)
            provider_observed_at_ns = self._time(last_observed_at_ns)
            after_item_id = (
                request.supplemental_after
                if request.supplemental_provider == provider_id
                else None
            )
            try:
                section = provider.read_supplemental(
                    after_item_id=after_item_id,
                    limit=request.supplemental_limit,
                    observed_at_ns=provider_observed_at_ns,
                )
                if (
                    not isinstance(section, ProductStateSupplementalSection)
                    or section.provider_id != provider_id
                    or section.after_item_id != after_item_id
                    or section.requested_limit != request.supplemental_limit
                ):
                    raise TypeError("supplemental provider returned an invalid section")
            except ProductStateCollectionCancelled:
                raise
            except Exception as exc:
                self._report_failure(provider_id, exc, provider_observed_at_ns)
                section = _unavailable_supplemental_section(
                    provider_id,
                    after_item_id,
                    request.supplemental_limit,
                    provider_observed_at_ns,
                )
            supplemental_sections.append(section)
            last_observed_at_ns = provider_observed_at_ns
            _raise_if_cancelled(cancellation_requested)
        completed_at_ns = self._time(last_observed_at_ns)
        vector = ProductStateVectorWatermark(
            (
                operations.watermark,
                artifacts.watermark,
                *(item.watermark for item in supplemental_sections),
            )
        )
        health = _aggregate_health(
            (
                operations.health,
                artifacts.health,
                *(item.health for item in supplemental_sections),
            ),
            completed_at_ns,
        )
        return ProductStateSnapshot(
            schema_version=PRODUCT_STATE_SCHEMA_VERSION,
            collection_started_at_ns=started_at_ns,
            collection_completed_at_ns=completed_at_ns,
            cross_provider_atomic=False,
            health=health,
            operations=operations,
            artifacts=artifacts,
            vector_watermark=vector,
            supplemental=tuple(supplemental_sections),
        )


__all__ = [
    "MAX_PRODUCT_STATE_PAGE_SIZE",
    "MAX_PRODUCT_STATE_SUPPLEMENTAL_PROVIDERS",
    "PRODUCT_STATE_AVAILABILITY_STATES",
    "PRODUCT_STATE_COMPLETENESS_STATES",
    "PRODUCT_STATE_FRESHNESS_STATES",
    "PRODUCT_STATE_POLL_REUSE_SECONDS",
    "PRODUCT_STATE_SCHEMA_VERSION",
    "ProductArtifactStoreStateProvider",
    "ProductOperationDirectoryStateProvider",
    "ProductStateArtifactProvider",
    "ProductStateArtifactSection",
    "ProductStateArtifactSummary",
    "ProductStateCollectionCancelled",
    "ProductStateItemWatermark",
    "ProductStateOperationProvider",
    "ProductStateOperationSection",
    "ProductStateOperationSummary",
    "ProductStateProjection",
    "ProductStateProviderHealth",
    "ProductStateProviderWatermark",
    "ProductStateReadRequest",
    "ProductStateSnapshot",
    "ProductStateSupplementalItem",
    "ProductStateSupplementalProvider",
    "ProductStateSupplementalSection",
    "ProductStateSupplementalSnapshot",
    "ProductStateVectorWatermark",
]
