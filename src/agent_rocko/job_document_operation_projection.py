"""Read-only normalized projections over simple durable job documents.

The owning creator authorities remain responsible for every transition.  This
module only validates, enumerates, and projects their already-committed
documents into the product operation vocabulary.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .log_failure_note import note_failure
from .job_document_store import (
    MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
    MAX_JOB_DOCUMENT_HISTORY_PAGE,
    DurableJobDocumentStore,
    JobDocumentSnapshot,
)
from .product_operation_contracts import (
    PRODUCT_LIFECYCLE_PHASES,
    PRODUCT_OPERATION_SCHEMA_VERSION,
    ProductError,
    ProductEvent,
    ProductEventPage,
    ProductJobSnapshot,
    ProductLifecycleStep,
    ProductOperationProjectionDirectory,
    ProductOperationSnapshot,
    normalize_product_idempotency_key,
)


_SUPPORTED_DOCUMENT_STATES = frozenset(
    {"reserved", "completed", "rejected", "failed", "cancelled", "indeterminate"}
)
_TERMINAL_DOCUMENT_STATES = frozenset({"completed", "rejected", "failed", "cancelled"})


@dataclass(frozen=True)
class JobDocumentOperationProfile:
    """Explicit, non-reflective mapping for one owning document authority."""

    document_schema: str
    document_schema_version: int
    document_id_prefix: str
    source_authority: str
    mode: str = "job"

    def __post_init__(self) -> None:
        for field in ("document_schema", "document_id_prefix", "source_authority"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{field} must be nonempty text")
        if not self.document_schema[0].islower() or any(
            not (character.islower() or character.isdigit() or character in "_.-")
            for character in self.document_schema
        ):
            raise ValueError("document_schema is invalid")
        if not self.document_id_prefix.endswith(":"):
            raise ValueError("document_id_prefix must end with a colon")
        if any(
            not (character.isalnum() or character in "._:/-")
            for character in self.document_id_prefix
        ):
            raise ValueError("document_id_prefix is invalid")
        if not self.source_authority[0].isalnum() or any(
            not (character.isalnum() or character in "._:/-")
            for character in self.source_authority
        ):
            raise ValueError("source_authority is invalid")
        if (
            isinstance(self.document_schema_version, bool)
            or not isinstance(self.document_schema_version, int)
            or self.document_schema_version < 1
        ):
            raise ValueError("document_schema_version must be positive")
        if self.mode not in {"immediate", "job"}:
            raise ValueError("mode must be immediate or job")


def _document_operation_id(
    snapshot: JobDocumentSnapshot, profile: JobDocumentOperationProfile
) -> str:
    if snapshot.document_schema != profile.document_schema:
        raise ValueError("job document schema does not match its projection profile")
    if snapshot.document_schema_version != profile.document_schema_version:
        raise ValueError("job document schema version is unsupported by its projection")
    embedded_version = snapshot.document.get("schema_version")
    if isinstance(embedded_version, bool) or embedded_version != profile.document_schema_version:
        raise ValueError("embedded job document schema version is unsupported")
    value = snapshot.document.get("operation_id")
    if not isinstance(value, str) or not value:
        raise ValueError("job document operation_id is invalid")
    if snapshot.document_id != profile.document_id_prefix + value:
        raise ValueError("job document identity does not match its operation_id")
    return value


def _document_state(document: Mapping[str, Any]) -> str:
    value = document.get("state")
    if not isinstance(value, str) or value not in _SUPPORTED_DOCUMENT_STATES:
        raise ValueError("job document state is unsupported by its projection")
    failure_code = document.get("failure_code")
    if (
        value in {"rejected", "failed"}
        and isinstance(failure_code, str)
        and ".cancelled_before_" in failure_code
    ):
        return "cancelled"
    return str(value)


def _operation_state(state: str) -> str:
    return {
        # A durable one-attempt reservation does not prove that its effect is
        # still live after restart.  Only an owning authority reconciliation
        # may promote it out of this conservative state.
        "reserved": "indeterminate",
        "completed": "completed",
        "rejected": "failed",
        "failed": "failed",
        "cancelled": "cancelled",
        "indeterminate": "indeterminate",
    }[state]


def _job_state(state: str) -> str:
    return {
        "reserved": "indeterminate",
        "completed": "completed",
        "rejected": "failed",
        "failed": "failed",
        "cancelled": "cancelled",
        "indeterminate": "indeterminate",
    }[state]


def _phase(state: str) -> str:
    return {
        "reserved": "recover",
        "completed": "complete",
        "rejected": "fail",
        "failed": "fail",
        "cancelled": "cancel",
        "indeterminate": "recover",
    }[state]


def _lifecycle_state(state: str, phase: str) -> str:
    if phase == "validate":
        return "completed"
    if phase == "dry_run":
        return "not_applicable"
    if phase in {"submit", "admit"}:
        return "completed"
    if phase == "start":
        if state == "completed":
            return "completed"
        return "unknown"
    if phase == "progress":
        if state == "completed":
            return "completed"
        if state in {"rejected", "failed"}:
            return "failed"
        return "unknown"
    if phase == "persist":
        if state == "completed":
            return "completed"
        if state == "reserved":
            return "unknown"
        if state == "indeterminate":
            return "unknown"
        return "not_applicable"
    if phase == "verify":
        return "unknown"
    if phase == "review":
        return "not_applicable"
    if phase == "complete":
        return "completed" if state == "completed" else "not_applicable"
    if phase == "cancel":
        return "completed" if state == "cancelled" else "not_applicable"
    if phase == "fail":
        return "completed" if state in {"rejected", "failed"} else "not_applicable"
    if phase == "recover":
        return "unknown" if state in {"reserved", "indeterminate"} else "not_applicable"
    if phase == "cleanup":
        return "unknown"
    return "not_applicable"


def _failure(
    document: Mapping[str, Any], state: str, source_authority: str, operation_id: str
) -> ProductError | None:
    if state not in {"reserved", "rejected", "failed", "cancelled", "indeterminate"}:
        return None
    failure_code = document.get("failure_code")
    code = (
        failure_code
        if isinstance(failure_code, str) and failure_code
        else f"{source_authority}.outcome_unavailable"
    )
    return ProductError(
        code=code,
        message=(
            "The operation outcome is indeterminate; use its owning recovery action."
            if state in {"reserved", "indeterminate"}
            else "The operation did not complete; inspect authorized diagnostic evidence."
        ),
        retryable=False,
        truth_state=(
            "indeterminate" if state in {"reserved", "indeterminate"} else "known"
        ),
        context_id=operation_id,
    )


def _provenance(document: Mapping[str, Any]) -> Mapping[str, Any]:
    selected = {
        key: document[key]
        for key in ("capability_id", "action", "model", "engine_id")
        if key in document
        and (
            isinstance(document.get(key), (str, int, float, bool))
            or document.get(key) is None
        )
    }
    selected["donor_job_linked"] = bool(document.get("donor_job_id"))
    return MappingProxyType(selected)


def _resource_request(document: Mapping[str, Any]) -> Mapping[str, Any]:
    plan = document.get("plan")
    if not isinstance(plan, Mapping):
        return MappingProxyType({})
    estimated = plan.get("estimated_working_bytes")
    if isinstance(estimated, bool) or not isinstance(estimated, int) or estimated < 0:
        return MappingProxyType({})
    return MappingProxyType({"estimated_working_bytes": estimated})


class JobDocumentOperationSource:
    """One exact read-only product projection over an owning job document."""

    def __init__(
        self,
        store: DurableJobDocumentStore,
        profile: JobDocumentOperationProfile,
        *,
        document_id: str,
        operation_id: str,
    ) -> None:
        if not isinstance(store, DurableJobDocumentStore):
            raise TypeError("store must be DurableJobDocumentStore")
        if not isinstance(profile, JobDocumentOperationProfile):
            raise TypeError("profile must be JobDocumentOperationProfile")
        if document_id != profile.document_id_prefix + operation_id:
            raise ValueError("document_id does not match operation_id")
        self.store = store
        self.profile = profile
        self.document_id = document_id
        self.operation_id = operation_id
        self.source_authority = profile.source_authority
        self.source_locator = document_id

    @classmethod
    def from_snapshot(
        cls,
        store: DurableJobDocumentStore,
        profile: JobDocumentOperationProfile,
        snapshot: JobDocumentSnapshot,
    ) -> "JobDocumentOperationSource":
        operation_id = _document_operation_id(snapshot, profile)
        return cls(
            store,
            profile,
            document_id=snapshot.document_id,
            operation_id=operation_id,
        )

    @classmethod
    def for_operation(
        cls,
        store: DurableJobDocumentStore,
        profile: JobDocumentOperationProfile,
        operation_id: str,
    ) -> "JobDocumentOperationSource":
        if not isinstance(operation_id, str) or not operation_id:
            raise ValueError("operation_id must be nonempty text")
        return cls(
            store,
            profile,
            document_id=profile.document_id_prefix + operation_id,
            operation_id=operation_id,
        )

    def snapshot(self) -> ProductOperationSnapshot | None:
        try:
            stored = self.store.load(self.document_id)
        except KeyError:
            return None
        operation_id = _document_operation_id(stored, self.profile)
        if operation_id != self.operation_id:
            raise ValueError("projected operation identity changed")
        document = stored.document
        owner_id = document.get("owner_id")
        idempotency_key = document.get("idempotency_key")
        attempt = document.get("attempt", 0)
        artifact_ids = document.get("artifact_ids", ())
        if not isinstance(owner_id, str) or not owner_id:
            raise ValueError("job document owner_id is invalid")
        try:
            idempotency_key = normalize_product_idempotency_key(idempotency_key)
        except ValueError as exc:
            raise ValueError("job document idempotency_key is invalid") from exc
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 0:
            raise ValueError("job document attempt is invalid")
        if not isinstance(artifact_ids, (list, tuple)) or any(
            not isinstance(value, str) or not value for value in artifact_ids
        ):
            raise ValueError("job document artifact_ids are invalid")
        outputs = tuple(artifact_ids)
        state = _document_state(document)
        failure = _failure(
            document, state, self.profile.source_authority, self.operation_id
        )
        progress_truth = {
            "reserved": "indeterminate",
            "completed": "known",
            "rejected": "unknown",
            "failed": "unknown",
            "cancelled": "unknown",
            "indeterminate": "indeterminate",
        }[state]
        job = ProductJobSnapshot(
            schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
            job_id=self.document_id,
            operation_id=self.operation_id,
            owner_id=owner_id,
            source_authority=self.profile.source_authority,
            source_revision=stored.revision,
            state=_job_state(state),
            phase=_phase(state),
            attempt=attempt,
            progress_truth=progress_truth,
            progress_fraction=1.0 if state == "completed" else None,
            timeout_truth="unknown",
            cancellation_truth="known" if state == "cancelled" else "unknown",
            cleanup_truth="unknown",
            resource_request=_resource_request(document),
            output_artifact_ids=outputs,
            donor_provenance=_provenance(document),
            failure=failure,
            updated_at_ns=stored.updated_at_ns,
        )
        final_receipt = None
        if state in _TERMINAL_DOCUMENT_STATES:
            final_receipt = {
                "terminal_state": _operation_state(state),
                "source_revision": stored.revision,
                "output_artifact_ids": list(outputs),
                "cleanup_truth": "unknown",
            }
        return ProductOperationSnapshot(
            schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
            generation=stored.generation,
            operation_id=self.operation_id,
            owner_id=owner_id,
            source_authority=self.profile.source_authority,
            source_revision=stored.revision,
            mode=self.profile.mode,
            state=_operation_state(state),
            phase=_phase(state),
            lifecycle=tuple(
                ProductLifecycleStep(
                    phase,
                    _lifecycle_state(state, phase),
                    stored.updated_at_ns,
                )
                for phase in PRODUCT_LIFECYCLE_PHASES
            ),
            jobs=(job,),
            idempotency_key=idempotency_key,
            donor_provenance=_provenance(document),
            final_receipt=final_receipt,
            failure=failure,
            created_at_ns=stored.created_at_ns,
            updated_at_ns=stored.updated_at_ns,
            event_cursor=stored.revision,
        )

    def events(
        self,
        *,
        after_cursor: int,
        limit: int,
        generation: str | None,
    ) -> ProductEventPage:
        snapshot = self.snapshot()
        if snapshot is None:
            raise KeyError("job-document operation is missing")
        if generation is not None and generation != snapshot.generation:
            return ProductEventPage(
                generation=snapshot.generation,
                operation_id=self.operation_id,
                after_cursor=0,
                next_cursor=0,
                has_more=True,
                events=(),
                replacement_snapshot=snapshot,
            )
        bounded_limit = min(limit, MAX_JOB_DOCUMENT_HISTORY_PAGE)
        changes = self.store.history(
            self.document_id,
            after_revision=after_cursor,
            limit=bounded_limit,
        )
        projected = []
        for change in changes:
            if change.revision > snapshot.event_cursor:
                break
            if change.action == "create":
                phase = "submit"
            elif change.action == "recover":
                phase = "recover"
            elif change.action == "delete":
                phase = "cleanup"
            elif change.action in {"migrate", "mark_lkg"}:
                phase = "persist"
            else:
                phase = (
                    snapshot.phase
                    if change.revision == snapshot.source_revision
                    else "progress"
                )
            event_digest = hashlib.sha256(
                f"{self.profile.source_authority}\0{self.document_id}\0{change.revision}".encode(
                    "utf-8"
                )
            ).hexdigest()[:32]
            projected.append(
                ProductEvent(
                    schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
                    generation=snapshot.generation,
                    event_id=f"jobdoc-{event_digest}-{change.revision}",
                    operation_id=self.operation_id,
                    job_id=self.document_id,
                    cursor=change.revision,
                    event_type=f"{self.profile.source_authority}.{change.action}",
                    phase=phase,
                    occurred_at_ns=change.changed_at_ns,
                    causation_id=change.command_id,
                    correlation_id=self.operation_id,
                    payload={
                        "revision": change.revision,
                        "action": change.action,
                        "change_token": change.change_token,
                    },
                    source_authority=self.profile.source_authority,
                    source_event_hash=change.change_token,
                )
            )
        events = tuple(projected)
        next_cursor = events[-1].cursor if events else after_cursor
        return ProductEventPage(
            generation=snapshot.generation,
            operation_id=self.operation_id,
            after_cursor=after_cursor,
            next_cursor=next_cursor,
            has_more=next_cursor < snapshot.event_cursor,
            events=events,
        )


def restore_job_document_operation_sources(
    directory: ProductOperationProjectionDirectory,
    store: DurableJobDocumentStore,
    profile: JobDocumentOperationProfile,
    *,
    component: str = "job_document_operation_projection",
    operation_log: Any = None,
) -> tuple[str, ...]:
    """Register every current matching document through bounded keyset pages.

    One saved record never stops the owner's start: a record that fails the store's integrity
    check, one the projection rejects, or one the directory refuses (an operation id another
    authority owns), is noted and left unregistered and as saved, so the identity check still
    holds. A page the store cannot read at all is noted and listing stops there. Returns only
    the operation ids that were really registered.
    """

    if not isinstance(directory, ProductOperationProjectionDirectory):
        raise TypeError("directory must be ProductOperationProjectionDirectory")
    if not isinstance(store, DurableJobDocumentStore):
        raise TypeError("store must be DurableJobDocumentStore")
    if not isinstance(profile, JobDocumentOperationProfile):
        raise TypeError("profile must be JobDocumentOperationProfile")
    cursor = None
    restored: list[str] = []
    while True:
        try:
            page = store.enumerate_current_checked(
                after_document_id=cursor,
                document_schema=profile.document_schema,
                limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
            )
        except Exception as exc:
            note_failure(
                "job_document.saved_operations_unreadable",
                "Saved operations could not be listed at start; the ones after the unreadable page are not shown.",
                component=component,
                error=exc,
                code="job_document.saved_operations_unreadable",
                log=operation_log,
                source_authority=profile.source_authority,
            )
            break
        sources: list[JobDocumentOperationSource] = []
        for row in page:
            snapshot = row.snapshot
            if snapshot is None:
                note_failure(
                    "job_document.saved_record_damaged",
                    "A saved record failed its integrity check at start; it was left as saved and not used.",
                    component=component,
                    error=row.error,
                    code="job_document.saved_record_damaged",
                    correlation={"document_id": row.document_id},
                    log=operation_log,
                    collection=profile.document_schema,
                    source_authority=profile.source_authority,
                )
                continue
            try:
                sources.append(
                    JobDocumentOperationSource.from_snapshot(store, profile, snapshot)
                )
            except Exception as exc:
                note_failure(
                    "job_document.saved_operation_not_listed",
                    "A saved operation could not be listed at start; it stays saved but is not shown.",
                    component=component,
                    error=exc,
                    code="job_document.saved_operation_not_listed",
                    correlation={"document_id": snapshot.document_id},
                    log=operation_log,
                    source_authority=profile.source_authority,
                )
        if sources:
            try:
                directory.register_many(sources)
                restored.extend(source.operation_id for source in sources)
            except Exception:
                # The batch is all-or-nothing; register one by one to find the record that refused.
                for source in sources:
                    try:
                        directory.register(source)
                        restored.append(source.operation_id)
                    except Exception as exc:
                        note_failure(
                            "job_document.saved_operation_not_listed",
                            "A saved operation could not be listed at start; it stays saved but is not shown.",
                            component=component,
                            error=exc,
                            code="job_document.saved_operation_not_listed",
                            correlation={"document_id": source.document_id},
                            log=operation_log,
                            source_authority=profile.source_authority,
                        )
        if len(page) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE:
            break
        next_cursor = page[-1].cursor
        if next_cursor == cursor:
            raise RuntimeError("job-document restart discovery made no progress")
        cursor = next_cursor
    return tuple(restored)


__all__ = [
    "JobDocumentOperationProfile",
    "JobDocumentOperationSource",
    "restore_job_document_operation_sources",
]
