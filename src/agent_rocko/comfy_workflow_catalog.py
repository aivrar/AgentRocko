"""Durable, path-free reusable Comfy workflow catalog.

Workflow graph bytes belong to the singular product artifact CAS.  This module
owns only the mutable catalog metadata and exact revision history needed to
name, discover, update, and retire those immutable graphs.  It never imports
ComfyUI, opens a donor path, starts a process, or performs network I/O.
"""

from __future__ import annotations

from .comfy_placement import normalize_policy

import hashlib
import json
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json
from .comfy_api import (
    MAX_COMFY_WORKFLOW_BYTES,
    ComfyWorkflowAnalysis,
    validate_comfy_api_workflow,
)
from .comfy_workflow_recovery import (
    ComfyWorkflowRecoveryConflict,
    ComfyWorkflowRecoveryError,
    ComfyWorkflowRecoveryJournal,
    ComfyWorkflowRecoveryTransaction,
    ComfyWorkflowReferenceIntent,
)
from .job_document_store import (
    DurableJobDocumentStore,
    JobDocumentConflict,
    JobDocumentError,
    JobDocumentIntegrityError,
    JobDocumentSnapshot,
)
from .log_failure_note import note_failure
from .operation_debug_log import OperationDebugLog
from .product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactReference,
    ProductArtifactStore,
)
from .product_operation_contracts import normalize_product_idempotency_key


COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA = "comfy.workflow.catalog"
COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION = 1
COMFY_WORKFLOW_CATALOG_MEDIA_TYPE = "application/vnd.agent-rocko.comfy-workflow+json"
MAX_COMFY_WORKFLOW_CATALOG_PAGE = 100
MAX_COMFY_WORKFLOW_CATALOG_EVENTS = 1000
MAX_COMFY_WORKFLOW_CATALOG_RESULT_BYTES = MAX_COMFY_WORKFLOW_BYTES - (64 * 1024)
MAX_COMFY_WORKFLOW_CATALOG_SEARCH_GRAPH_BYTES = 16 * 1024 * 1024
MAX_COMFY_WORKFLOW_CATALOG_SEARCH_TEXT_BYTES = 2 * 1024 * 1024
MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ENTRY_TEXT_BYTES = 64 * 1024
MAX_COMFY_WORKFLOW_CATALOG_SEARCH_VALUE_BYTES = 4 * 1024
MAX_COMFY_WORKFLOW_CATALOG_SEARCH_DEPTH = 24
MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ITEMS = 10_000

_WORKFLOW_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_REFERENCE_ID = re.compile(
    r"^comfy-workflow:(?P<workflow_id>[A-Za-z0-9][A-Za-z0-9._-]{0,127}):"
    r"r(?P<revision>[1-9][0-9]*):(?P<digest>[0-9a-f]{16})$"
)
_SEARCH_FIELDS = (
    "workflow_id",
    "name",
    "description",
    "tags",
    "node_classes",
    "model_references",
    "node_titles",
    "notes",
)
_SENSITIVE_SEARCH_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "auth",
        "authorization",
        "cookie",
        "credential",
        "credentials",
        "password",
        "private_key",
        "refresh_token",
        "secret",
        "token",
    }
)
_DOCUMENT_FIELDS = frozenset(
    {
        "schema_version",
        "workflow_id",
        "owner_id",
        "name",
        "description",
        "tags",
        "workflow_artifact_id",
        "artifact_reference_id",
        "workflow_sha256",
        "size_bytes",
        "node_count",
        "class_types",
        "model_references",
        "created_at_ns",
        "updated_at_ns",
        "last_idempotency_key",
        "last_request_sha256",
    }
)


class ComfyWorkflowCatalogError(RuntimeError):
    """Base error for reusable workflow catalog operations."""


class ComfyWorkflowCatalogConflict(ComfyWorkflowCatalogError):
    """A workflow revision or idempotency identity conflicts."""


def _workflow_id(value: Any) -> str:
    if not isinstance(value, str) or _WORKFLOW_ID.fullmatch(value) is None:
        raise ValueError("workflow_id must be a bounded opaque identifier")
    return value


def _owner_id(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or not value.isprintable()
        or len(value.encode("utf-8")) > 256
    ):
        raise ValueError("owner_id must be bounded control-free text")
    return value


def _text(
    value: Any,
    field: str,
    *,
    maximum: int,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be text")
    normalized = " ".join(value.split())
    if (not normalized and not allow_empty) or len(
        normalized.encode("utf-8")
    ) > maximum:
        raise ValueError(f"{field} is empty or exceeds its byte limit")
    if any(ord(character) < 32 or ord(character) == 127 for character in normalized):
        raise ValueError(f"{field} contains control characters")
    return normalized


def _tags(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise TypeError("tags must be an array of text")
    if len(value) > 32:
        raise ValueError("tags exceed their item limit")
    normalized = tuple(_text(item, "tag", maximum=64).casefold() for item in value)
    if len(normalized) != len(set(normalized)):
        raise ValueError("tags must be unique")
    return tuple(sorted(normalized))


def _search_query(value: Any) -> str:
    normalized = _text(value, "query", maximum=512, allow_empty=True)
    if len(normalized) > 200:
        raise ValueError("query exceeds its character limit")
    return normalized


def _sensitive_search_key(value: Any) -> bool:
    if not isinstance(value, str):
        return True
    if len(value) > 256:
        return True
    normalized = value.casefold().replace("-", "_")
    return normalized in _SENSITIVE_SEARCH_KEYS or any(
        marker in normalized
        for marker in (
            "api_key",
            "auth",
            "bearer",
            "cookie",
            "credential",
            "password",
            "private_key",
            "secret",
            "token",
        )
    )


def _check_search_cancel(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise ProductArtifactCancellationError(
            "workflow catalog search was cancelled"
        )


def _workflow_search_fields(
    document: Mapping[str, Any],
    workflow: Mapping[str, Any],
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[dict[str, tuple[str, ...]], int, bool]:
    """Build one bounded, non-returned text projection for saved-graph search."""

    fields: dict[str, list[str]] = {field: [] for field in _SEARCH_FIELDS}
    seen: dict[str, set[str]] = {field: set() for field in _SEARCH_FIELDS}
    text_bytes = 0
    item_count = 0
    truncated = False
    item_budget_exhausted = False

    def add(field: str, value: Any) -> None:
        nonlocal text_bytes, truncated
        if not isinstance(value, str):
            return
        prefix = value[: MAX_COMFY_WORKFLOW_CATALOG_SEARCH_VALUE_BYTES + 1]
        if len(prefix) != len(value):
            truncated = True
        normalized = " ".join(prefix.split())
        if not normalized or normalized in seen[field]:
            return
        encoded = normalized.encode("utf-8")
        if len(encoded) > MAX_COMFY_WORKFLOW_CATALOG_SEARCH_VALUE_BYTES:
            encoded = encoded[:MAX_COMFY_WORKFLOW_CATALOG_SEARCH_VALUE_BYTES]
            normalized = encoded.decode("utf-8", "ignore")
            encoded = normalized.encode("utf-8")
            truncated = True
        remaining = MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ENTRY_TEXT_BYTES - text_bytes
        if remaining < 1:
            truncated = True
            return
        if len(encoded) > remaining:
            encoded = encoded[:remaining]
            normalized = encoded.decode("utf-8", "ignore")
            encoded = normalized.encode("utf-8")
            truncated = True
        if not normalized:
            return
        seen[field].add(normalized)
        fields[field].append(normalized)
        text_bytes += len(encoded)

    add("workflow_id", document["workflow_id"])
    add("name", document["name"])
    add("description", document["description"])
    for value in document["tags"]:
        add("tags", value)
    for value in document["class_types"]:
        add("node_classes", value)
    for value in document["model_references"]:
        add("model_references", value)

    def walk_note(value: Any, *, depth: int) -> None:
        nonlocal item_budget_exhausted, item_count, truncated
        if item_budget_exhausted:
            return
        _check_search_cancel(cancel_check)
        if item_count >= MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ITEMS:
            item_budget_exhausted = True
            truncated = True
            return
        item_count += 1
        if depth > MAX_COMFY_WORKFLOW_CATALOG_SEARCH_DEPTH:
            truncated = True
            return
        if isinstance(value, Mapping):
            for key, child in value.items():
                if _sensitive_search_key(key):
                    continue
                walk_note(child, depth=depth + 1)
                if (
                    item_budget_exhausted
                    or text_bytes
                    >= MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ENTRY_TEXT_BYTES
                ):
                    return
            return
        if isinstance(value, Sequence) and not isinstance(
            value, (str, bytes, bytearray)
        ):
            for item in value:
                walk_note(item, depth=depth + 1)
                if (
                    item_budget_exhausted
                    or text_bytes
                    >= MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ENTRY_TEXT_BYTES
                ):
                    return
            return
        add("notes", value)

    for node_id, node in workflow.items():
        _check_search_cancel(cancel_check)
        if item_count >= MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ITEMS:
            item_budget_exhausted = True
            truncated = True
            break
        item_count += 1
        if not isinstance(node, Mapping):
            raise ComfyWorkflowCatalogError("workflow artifact node is invalid")
        class_type = node.get("class_type")
        meta = node.get("_meta")
        title = meta.get("title") if isinstance(meta, Mapping) else node.get("title")
        add("node_titles", title)
        is_note = any(
            isinstance(value, str) and "note" in value.casefold()
            for value in (class_type, title)
        )
        if is_note:
            walk_note(node.get("inputs", {}), depth=0)
        if text_bytes >= MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ENTRY_TEXT_BYTES:
            break

    return (
        {field: tuple(values) for field, values in fields.items()},
        text_bytes,
        truncated,
    )


def _workflow_search_matches(
    query: str, fields: Mapping[str, Sequence[str]]
) -> tuple[str, ...]:
    if not query:
        return ("tags",)
    needle = query.casefold()
    return tuple(
        field
        for field in _SEARCH_FIELDS
        if any(needle in value.casefold() for value in fields[field])
    )


def _positive(value: Any, field: str, *, allow_zero: bool = False) -> int:
    minimum = 0 if allow_zero else 1
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        qualifier = "nonnegative" if allow_zero else "positive"
        raise ValueError(f"{field} must be a {qualifier} integer")
    return value


def _plain_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain_json(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_plain_json(item) for item in value]
    return value


def _canonical_json(value: Any, *, maximum: int) -> bytes:
    try:
        encoded = json.dumps(
            _plain_json(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("value must contain finite JSON") from exc
    if not encoded or len(encoded) > maximum:
        raise ValueError("JSON value exceeds its byte limit")
    return encoded


def _request_sha256(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        _canonical_json(value, maximum=MAX_COMFY_WORKFLOW_BYTES)
    ).hexdigest()


def _command_id(action: str, workflow_id: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(
        f"{workflow_id}\0{idempotency_key}".encode("utf-8")
    ).hexdigest()[:32]
    return f"comfy-catalog-{action}-{digest}"


def _delete_command_id(
    workflow_id: str,
    idempotency_key: str,
    expected_revision: int,
    confirmation: str,
) -> str:
    digest = hashlib.sha256(
        (
            f"{workflow_id}\0{idempotency_key}\0{expected_revision}\0{confirmation}"
        ).encode("utf-8")
    ).hexdigest()[:32]
    return f"comfy-catalog-delete-{digest}"


def _now_after(prior: int = 0) -> int:
    return max(time.time_ns(), prior + 1, 1)


class ComfyWorkflowCatalog:
    """Reusable API-format graphs with CAS bytes and durable metadata."""

    def __init__(
        self,
        store: DurableJobDocumentStore,
        artifact_store: ProductArtifactStore,
        *,
        operation_log: OperationDebugLog | None = None,
        recovery_database_path: str | Path | None = None,
    ) -> None:
        if not isinstance(store, DurableJobDocumentStore):
            raise TypeError("store must be DurableJobDocumentStore")
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be OperationDebugLog or null")
        self.store = store
        self.artifact_store = artifact_store
        self.operation_log = operation_log
        recovery_path = (
            store.database_path.with_name(
                store.database_path.stem + "-recovery.sqlite3"
            )
            if recovery_database_path is None
            else recovery_database_path
        )
        self._mutation_lock = threading.RLock()
        self.recovery_journal = ComfyWorkflowRecoveryJournal(recovery_path)
        self.recover_pending_references()

    def save(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        name: str,
        description: str,
        tags: Sequence[str],
        workflow: Mapping[str, Any],
        expected_revision: int,
        idempotency_key: str,
        placement_policy=None,
    ) -> Mapping[str, Any]:
        """Create at revision zero or replace one exact current revision."""

        with self._mutation_lock:
            return self._save_locked(
                workflow_id=workflow_id,
                owner_id=owner_id,
                name=name,
                description=description,
                tags=tags,
                workflow=workflow,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
                placement_policy=placement_policy,
            )

    def _save_locked(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        name: str,
        description: str,
        tags: Sequence[str],
        workflow: Mapping[str, Any],
        expected_revision: int,
        idempotency_key: str,
        placement_policy=None,
    ) -> Mapping[str, Any]:

        catalog_id = _workflow_id(workflow_id)
        owner = _owner_id(owner_id)
        display_name = _text(name, "name", maximum=256)
        detail = _text(
            description,
            "description",
            maximum=4096,
            allow_empty=True,
        )
        normalized_tags = _tags(tags)
        placement_policy = normalize_policy(placement_policy) if placement_policy is not None else None
        revision = _positive(expected_revision, "expected_revision", allow_zero=True)
        key = normalize_product_idempotency_key(idempotency_key)
        self._recover_pending(skip_damaged=False)
        analysis = validate_comfy_api_workflow(workflow)
        workflow_bytes = _canonical_json(workflow, maximum=MAX_COMFY_WORKFLOW_BYTES)
        if hashlib.sha256(workflow_bytes).hexdigest() != analysis.workflow_sha256:
            raise ComfyWorkflowCatalogError(
                "canonical workflow identity disagrees with validation"
            )
        try:
            _canonical_json(
                {
                    "workflow_id": catalog_id,
                    "owner_id": owner,
                    "name": display_name,
                    "description": detail,
                    "tags": list(normalized_tags),
                    "analysis": analysis.as_dict(),
                    **({"placement_policy": placement_policy} if placement_policy is not None else {}),
                    "workflow": workflow,
                },
                maximum=MAX_COMFY_WORKFLOW_CATALOG_RESULT_BYTES,
            )
        except ValueError as exc:
            raise ValueError(
                "workflow catalog entry exceeds its service response bound"
            ) from exc
        request_sha256 = _request_sha256(
            {
                "workflow_id": catalog_id,
                "owner_id": owner,
                "name": display_name,
                "description": detail,
                "tags": list(normalized_tags),
                "workflow_sha256": analysis.workflow_sha256,
                "expected_revision": revision,
                **({"placement_policy": placement_policy} if placement_policy is not None else {}),
            }
        )

        current = self._optional_current(catalog_id)
        if current is not None:
            current_document = self._validated_document(current)
            if current_document["last_idempotency_key"] == key:
                if current_document["last_request_sha256"] != request_sha256:
                    raise ComfyWorkflowCatalogConflict(
                        "idempotency_key was reused with different workflow input"
                    )
                return self._project(current, include_workflow=False)
            if revision != current.revision:
                raise ComfyWorkflowCatalogConflict(
                    f"workflow revision mismatch; current revision is {current.revision}"
                )
        elif revision != 0:
            raise ComfyWorkflowCatalogConflict(
                "new workflow creation requires expected_revision zero"
            )
        release_reference = (
            None if current is None else self._reference_from_document(current_document)
        )

        manifest = self._ensure_workflow_artifact(
            workflow_bytes,
            analysis,
        )
        next_revision = 1 if current is None else current.revision + 1
        reference = ProductArtifactReference(
            reference_id=(
                f"comfy-workflow:{catalog_id}:r{next_revision}:"
                f"{analysis.workflow_sha256[:16]}"
            ),
            artifact_id=manifest.artifact_id,
            owner_kind="system",
            owner_id=f"comfy-workflow:{catalog_id}",
            purpose="catalog-revision",
            created_at_ns=manifest.created_at_ns,
            retain_until_ns=None,
        )
        observed_at = _now_after(0 if current is None else current.updated_at_ns)
        created_at = observed_at if current is None else current.created_at_ns
        document = {
            "schema_version": COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION,
            "workflow_id": catalog_id,
            "owner_id": owner,
            "name": display_name,
            "description": detail,
            "tags": list(normalized_tags),
            "workflow_artifact_id": manifest.artifact_id,
            "artifact_reference_id": reference.reference_id,
            "workflow_sha256": analysis.workflow_sha256,
            "size_bytes": analysis.size_bytes,
            "node_count": analysis.node_count,
            "class_types": list(analysis.class_types),
            "model_references": list(analysis.model_references),
            "created_at_ns": created_at,
            "updated_at_ns": observed_at,
            "last_idempotency_key": key,
            "last_request_sha256": request_sha256,
            **({"placement_policy": placement_policy} if placement_policy is not None else {}),
        }
        command_id = _command_id("save", catalog_id, key)
        document_sha256 = hashlib.sha256(
            _canonical_json(document, maximum=MAX_COMFY_WORKFLOW_BYTES)
        ).hexdigest()
        intent = ComfyWorkflowReferenceIntent.create(
            operation="save",
            workflow_id=catalog_id,
            expected_revision=revision,
            target_revision=next_revision,
            command_id=command_id,
            document_sha256=document_sha256,
            new_reference=reference,
            release_reference=release_reference,
            prepared_at_ns=_now_after(reference.created_at_ns),
        )
        try:
            self.recovery_journal.prepare(intent)
        except ComfyWorkflowRecoveryConflict as exc:
            raise ComfyWorkflowCatalogConflict(str(exc)) from exc

        with self.recovery_journal.exclusive() as recovery:
            recovery.require(intent)
            locked_current = self._optional_current(catalog_id)
            if locked_current is not None:
                locked_document = self._validated_document(locked_current)
                if locked_document["last_idempotency_key"] == key:
                    if locked_document["last_request_sha256"] != request_sha256:
                        recovery.resolve(intent)
                        recovery.commit()
                        raise ComfyWorkflowCatalogConflict(
                            "idempotency_key was reused with different workflow input"
                        )
                    recovery.resolve(intent)
                    return self._project(locked_current, include_workflow=False)
                if locked_current.revision != revision:
                    recovery.resolve(intent)
                    recovery.commit()
                    raise ComfyWorkflowCatalogConflict(
                        "workflow revision mismatch; current revision is "
                        f"{locked_current.revision}"
                    )
            elif revision != 0:
                recovery.resolve(intent)
                recovery.commit()
                raise ComfyWorkflowCatalogConflict(
                    "new workflow creation requires expected_revision zero"
                )

            self.artifact_store.ensure_reference(reference)
            try:
                if locked_current is None:
                    saved = self.store.create(
                        catalog_id,
                        document,
                        document_schema=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
                        document_schema_version=(
                            COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION
                        ),
                        command_id=command_id,
                        created_at_ns=observed_at,
                    )
                else:
                    saved = self.store.save(
                        catalog_id,
                        document,
                        expected_revision=locked_current.revision,
                        command_id=command_id,
                        changed_at_ns=observed_at,
                    )
            except JobDocumentConflict as exc:
                accepted = self._optional_current(catalog_id)
                if accepted is not None:
                    accepted_document = self._validated_document(accepted)
                    if (
                        accepted_document["last_idempotency_key"] == key
                        and accepted_document["last_request_sha256"] == request_sha256
                        and accepted_document["artifact_reference_id"]
                        == reference.reference_id
                    ):
                        recovery.resolve(intent)
                        return self._project(accepted, include_workflow=False)
                try:
                    self._release_uncommitted_reference(
                        reference,
                        accepted=accepted,
                    )
                    recovery.resolve(intent)
                    recovery.commit()
                except Exception as cleanup_error:
                    exc.add_note(
                        "workflow catalog conflict cleanup also failed: "
                        + type(cleanup_error).__name__
                    )
                raise ComfyWorkflowCatalogConflict(str(exc)) from exc
            except BaseException as exc:
                accepted = None
                try:
                    accepted = self._optional_current(catalog_id)
                except Exception as inspection_error:
                    exc.add_note(
                        "workflow catalog cleanup inspection also failed: "
                        + type(inspection_error).__name__
                    )
                try:
                    self._release_uncommitted_reference(
                        reference,
                        accepted=accepted,
                    )
                    recovery.resolve(intent)
                    recovery.commit()
                except Exception as cleanup_error:
                    exc.add_note(
                        "workflow catalog reference cleanup also failed: "
                        + type(cleanup_error).__name__
                    )
                raise

            if saved.change_token != document_sha256:
                raise ComfyWorkflowRecoveryError(
                    "catalog commit disagrees with its durable recovery intent"
                )
            cleanup_complete = True
            if intent.release_reference is not None:
                try:
                    self._remove_exact_reference_if_inactive(
                        intent.release_reference,
                        active_reference=reference,
                    )
                except Exception as exc:
                    cleanup_complete = False
                    self._log(
                        "comfy.workflow_catalog.reference_cleanup_failed",
                        catalog_id,
                        "failed",
                        {"error_type": type(exc).__name__},
                    )
            if cleanup_complete:
                recovery.resolve(intent)
        self._log(
            "comfy.workflow_catalog.saved",
            catalog_id,
            "completed",
            {
                "revision": saved.revision,
                "workflow_sha256": analysis.workflow_sha256,
                "node_count": analysis.node_count,
                "model_reference_count": len(analysis.model_references),
            },
        )
        return self._project(saved, include_workflow=False)

    def get(
        self, workflow_id: str, *, include_workflow: bool = True
    ) -> Mapping[str, Any]:
        return self._project(
            self.store.load(_workflow_id(workflow_id)),
            include_workflow=include_workflow,
        )

    def list(
        self,
        *,
        after_workflow_id: str | None = None,
        limit: int = MAX_COMFY_WORKFLOW_CATALOG_PAGE,
    ) -> Mapping[str, Any]:
        if after_workflow_id is not None:
            after_workflow_id = _workflow_id(after_workflow_id)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_COMFY_WORKFLOW_CATALOG_PAGE
        ):
            raise ValueError("catalog limit is invalid")
        rows = self.store.enumerate_current_checked(
            after_document_id=after_workflow_id,
            document_schema=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
            limit=limit,
        )
        next_cursor = None if not rows else rows[-1].document_id
        has_more = bool(
            next_cursor is not None
            and len(rows) == limit
            and self.store.enumerate_current_checked(
                after_document_id=next_cursor,
                document_schema=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
                limit=1,
            )
        )
        workflows = []
        for row in rows:
            if row.snapshot is None:
                note_failure(
                    "job_document.saved_record_damaged",
                    "A saved record failed its integrity check in the workflow catalog; it was left as saved and not used.",
                    component="comfy_workflow_catalog",
                    error=row.error,
                    code="job_document.saved_record_damaged",
                    correlation={"document_id": row.document_id},
                    log=self.operation_log,
                    collection=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
                )
                continue
            try:
                workflows.append(
                    self._project(
                        row.snapshot,
                        include_workflow=False,
                        include_requirement_details=False,
                    )
                )
            except (
                ComfyWorkflowCatalogError,
                JobDocumentError,
                KeyError,
                TypeError,
                ValueError,
            ) as exc:
                note_failure(
                    "comfy.workflow_catalog_record_skipped",
                    "A saved workflow catalog record is malformed; it was left as saved and skipped.",
                    component="comfy_workflow_catalog",
                    error=exc,
                    code="comfy.workflow_catalog_record_malformed",
                    correlation={"document_id": row.document_id},
                    log=self.operation_log,
                    collection=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
                )
        return {
            "workflows": workflows,
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    def search(
        self,
        *,
        query: str = "",
        tags: Sequence[str] = (),
        after_workflow_id: str | None = None,
        limit: int = MAX_COMFY_WORKFLOW_CATALOG_PAGE,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]:
        """Search one bounded keyset page of saved, verified API workflows."""

        normalized_query = _search_query(query)
        wanted_tags = _tags(tags)
        if not normalized_query and not wanted_tags:
            raise ValueError("query or tags is required")
        if after_workflow_id is not None:
            after_workflow_id = _workflow_id(after_workflow_id)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_COMFY_WORKFLOW_CATALOG_PAGE
        ):
            raise ValueError("catalog search limit is invalid")
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        _check_search_cancel(cancel_check)

        rows = self.store.enumerate_current_checked(
            after_document_id=after_workflow_id,
            document_schema=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
            limit=MAX_COMFY_WORKFLOW_CATALOG_PAGE,
        )
        results: list[Mapping[str, Any]] = []
        scanned = 0
        graph_bytes = 0
        search_text_bytes = 0
        content_truncated = False
        budget_exhausted = False
        next_cursor = after_workflow_id

        for row in rows:
            _check_search_cancel(cancel_check)
            if row.snapshot is None:
                scanned += 1
                next_cursor = row.document_id
                note_failure(
                    "job_document.saved_record_damaged",
                    "A saved record failed its integrity check in the workflow catalog; it was left as saved and not used.",
                    component="comfy_workflow_catalog",
                    error=row.error,
                    code="job_document.saved_record_damaged",
                    correlation={"document_id": row.document_id},
                    log=self.operation_log,
                    collection=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
                )
                continue
            try:
                document = self._validated_document(row.snapshot)
                item_tags = set(document["tags"])
                if wanted_tags and not set(wanted_tags).issubset(item_tags):
                    scanned += 1
                    next_cursor = row.document_id
                    continue

                size_bytes = int(document["size_bytes"])
                if (
                    graph_bytes + size_bytes
                    > MAX_COMFY_WORKFLOW_CATALOG_SEARCH_GRAPH_BYTES
                    or (
                        normalized_query
                        and MAX_COMFY_WORKFLOW_CATALOG_SEARCH_TEXT_BYTES
                        - search_text_bytes
                        < MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ENTRY_TEXT_BYTES
                    )
                ):
                    budget_exhausted = True
                    break

                workflow = self._load_workflow(document, cancel_check=cancel_check)
                graph_bytes += size_bytes
                matched_fields: tuple[str, ...]
                if normalized_query:
                    fields, used_text, truncated = _workflow_search_fields(
                        document,
                        workflow,
                        cancel_check=cancel_check,
                    )
                    search_text_bytes += used_text
                    content_truncated = content_truncated or truncated
                    matched_fields = _workflow_search_matches(normalized_query, fields)
                else:
                    matched_fields = ("tags",)

                result = None
                if matched_fields:
                    result = dict(
                        self._project(
                            row.snapshot,
                            include_workflow=False,
                            include_requirement_details=False,
                        )
                    )
                    result["matched_fields"] = list(matched_fields)
                    result["node_classes"] = list(document["class_types"][:30])
                scanned += 1
                next_cursor = row.document_id
                if result is not None:
                    results.append(result)
                    if len(results) >= limit:
                        break
            except (
                ComfyWorkflowCatalogError,
                JobDocumentError,
                KeyError,
                TypeError,
                ValueError,
            ) as exc:
                scanned += 1
                next_cursor = row.document_id
                note_failure(
                    "comfy.workflow_catalog_record_skipped",
                    "A saved workflow catalog record is malformed; it was left as saved and skipped.",
                    component="comfy_workflow_catalog",
                    error=exc,
                    code="comfy.workflow_catalog_record_malformed",
                    correlation={"document_id": row.document_id},
                    log=self.operation_log,
                    collection=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
                )
                continue

        unprocessed_rows = scanned < len(rows)
        has_more = unprocessed_rows
        if not has_more and next_cursor is not None:
            has_more = bool(
                self.store.enumerate_current_checked(
                    after_document_id=next_cursor,
                    document_schema=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
                    limit=1,
                )
            )
        return {
            "query": normalized_query,
            "tags": list(wanted_tags),
            "workflows": results,
            "returned_count": len(results),
            "scanned_count": scanned,
            "scan_limit": MAX_COMFY_WORKFLOW_CATALOG_PAGE,
            "graph_bytes_scanned": graph_bytes,
            "search_text_bytes": search_text_bytes,
            "content_truncated": content_truncated,
            "budget_exhausted": budget_exhausted,
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    def delete(
        self,
        *,
        workflow_id: str,
        expected_revision: int,
        idempotency_key: str,
        confirmation: str,
    ) -> Mapping[str, Any]:
        with self._mutation_lock:
            return self._delete_locked(
                workflow_id=workflow_id,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
                confirmation=confirmation,
            )

    def _delete_locked(
        self,
        *,
        workflow_id: str,
        expected_revision: int,
        idempotency_key: str,
        confirmation: str,
    ) -> Mapping[str, Any]:
        catalog_id = _workflow_id(workflow_id)
        revision = _positive(expected_revision, "expected_revision")
        key = normalize_product_idempotency_key(idempotency_key)
        if confirmation != f"delete:{catalog_id}:{revision}":
            raise ValueError("workflow deletion requires exact revision confirmation")
        self._recover_pending(skip_damaged=False)
        command_id = _delete_command_id(catalog_id, key, revision, confirmation)
        try:
            current = self.store.load(catalog_id)
        except KeyError:
            deleted = self.store.load(catalog_id, include_deleted=True)
            history = self.store.history(
                catalog_id, after_revision=deleted.revision - 1, limit=1
            )
            if deleted.deleted and history and history[0].command_id == command_id:
                return self._deleted_projection(deleted)
            raise
        self._validated_document(current)
        if current.revision != revision:
            raise ComfyWorkflowCatalogConflict(
                f"workflow revision mismatch; current revision is {current.revision}"
            )
        current_document = self._validated_document(current)
        release_reference = self._reference_from_document(current_document)
        intent = ComfyWorkflowReferenceIntent.create(
            operation="delete",
            workflow_id=catalog_id,
            expected_revision=revision,
            target_revision=revision + 1,
            command_id=command_id,
            document_sha256=current.change_token,
            new_reference=None,
            release_reference=release_reference,
            prepared_at_ns=_now_after(current.updated_at_ns),
        )
        try:
            self.recovery_journal.prepare(intent)
        except ComfyWorkflowRecoveryConflict as exc:
            raise ComfyWorkflowCatalogConflict(str(exc)) from exc

        with self.recovery_journal.exclusive() as recovery:
            recovery.require(intent)
            try:
                locked_current = self.store.load(catalog_id)
            except KeyError:
                committed = self._intent_was_committed(intent)[0]
                if committed:
                    self._reconcile_intent_locked(recovery, intent)
                    deleted = self.store.load(catalog_id, include_deleted=True)
                    return self._deleted_projection(deleted)
                recovery.resolve(intent)
                recovery.commit()
                raise
            self._validated_document(locked_current)
            if locked_current.revision != revision:
                recovery.resolve(intent)
                recovery.commit()
                raise ComfyWorkflowCatalogConflict(
                    "workflow revision mismatch; current revision is "
                    f"{locked_current.revision}"
                )
            if (
                self._reference_from_document(locked_current.document)
                != release_reference
            ):
                raise ComfyWorkflowRecoveryError(
                    "catalog reference changed without a document revision"
                )
            try:
                deleted = self.store.delete(
                    catalog_id,
                    expected_revision=revision,
                    command_id=command_id,
                    confirmation=confirmation,
                    changed_at_ns=_now_after(current.updated_at_ns),
                )
            except JobDocumentConflict as exc:
                raise ComfyWorkflowCatalogConflict(str(exc)) from exc
            cleanup_complete = True
            try:
                self._remove_exact_reference_if_inactive(
                    release_reference,
                    active_reference=None,
                )
            except Exception as exc:
                cleanup_complete = False
                self._log(
                    "comfy.workflow_catalog.reference_cleanup_failed",
                    catalog_id,
                    "failed",
                    {"error_type": type(exc).__name__},
                )
            if cleanup_complete:
                recovery.resolve(intent)
            self._log(
                "comfy.workflow_catalog.deleted",
                catalog_id,
                "completed",
                {"revision": deleted.revision},
            )
            return self._deleted_projection(deleted)

    def events(
        self,
        workflow_id: str,
        *,
        after_revision: int = 0,
        limit: int = 100,
    ) -> Mapping[str, Any]:
        catalog_id = _workflow_id(workflow_id)
        after = _positive(after_revision, "after_revision", allow_zero=True)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_COMFY_WORKFLOW_CATALOG_EVENTS
        ):
            raise ValueError("event limit is invalid")
        current = self.store.load(catalog_id, include_deleted=True)
        self._validated_document(current)
        changes = self.store.history(
            catalog_id,
            after_revision=after,
            limit=limit,
        )
        next_revision = after if not changes else changes[-1].revision
        return {
            "workflow_id": catalog_id,
            "generation": current.generation,
            "next_revision": next_revision,
            "has_more": next_revision < current.revision,
            "events": [
                {
                    "workflow_id": catalog_id,
                    "revision": change.revision,
                    "event_type": {
                        "create": "comfy.workflow_catalog.created",
                        "save": "comfy.workflow_catalog.updated",
                        "delete": "comfy.workflow_catalog.deleted",
                    }.get(change.action, "comfy.workflow_catalog.changed"),
                    "command_id": change.command_id,
                    "change_token": change.change_token,
                    "changed_at_ns": change.changed_at_ns,
                }
                for change in changes
            ],
        }

    def _optional_current(self, workflow_id: str) -> JobDocumentSnapshot | None:
        try:
            snapshot = self.store.load(workflow_id)
        except KeyError:
            return None
        self._validated_document(snapshot)
        return snapshot

    def _validated_document(self, snapshot: JobDocumentSnapshot) -> Mapping[str, Any]:
        if (
            snapshot.document_schema != COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA
            or snapshot.document_schema_version
            != COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION
            or set(snapshot.document) - {"placement_policy"} != _DOCUMENT_FIELDS
        ):
            raise ComfyWorkflowCatalogError(
                "stored workflow catalog document is malformed"
            )
        value = snapshot.document
        try:
            if "placement_policy" in value and (value["placement_policy"] is None or normalize_policy(value["placement_policy"]) != value["placement_policy"]):
                raise ValueError("Stored placement policy is not canonical")
            if (
                isinstance(value["schema_version"], bool)
                or not isinstance(value["schema_version"], int)
                or value["schema_version"] != COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION
            ):
                raise ValueError("schema version is unsupported")
            if _workflow_id(value["workflow_id"]) != snapshot.document_id:
                raise ValueError("workflow identity does not match document identity")
            _owner_id(value["owner_id"])
            if value["name"] != _text(value["name"], "name", maximum=256):
                raise ValueError("stored name is not canonical")
            if value["description"] != _text(
                value["description"],
                "description",
                maximum=4096,
                allow_empty=True,
            ):
                raise ValueError("stored description is not canonical")
            if tuple(value["tags"]) != _tags(value["tags"]):
                raise ValueError("stored tags are not canonical")
            if (
                not isinstance(value["workflow_artifact_id"], str)
                or _ARTIFACT_ID.fullmatch(value["workflow_artifact_id"]) is None
            ):
                raise ValueError("workflow artifact identity is invalid")
            reference_match = (
                _REFERENCE_ID.fullmatch(value["artifact_reference_id"])
                if isinstance(value["artifact_reference_id"], str)
                else None
            )
            if reference_match is None:
                raise ValueError("artifact reference identity is invalid")
            if (
                not isinstance(value["workflow_sha256"], str)
                or _SHA256.fullmatch(value["workflow_sha256"]) is None
            ):
                raise ValueError("workflow SHA-256 is invalid")
            if value["workflow_artifact_id"] != "sha256:" + value["workflow_sha256"]:
                raise ValueError("workflow artifact identity disagrees with SHA-256")
            reference_revision = int(reference_match.group("revision"))
            expected_reference_revision = snapshot.revision - int(snapshot.deleted)
            if (
                reference_match.group("workflow_id") != value["workflow_id"]
                or reference_match.group("digest") != value["workflow_sha256"][:16]
                or reference_revision != expected_reference_revision
            ):
                raise ValueError("artifact reference identity disagrees with document")
            size_bytes = _positive(value["size_bytes"], "size_bytes")
            if size_bytes > MAX_COMFY_WORKFLOW_BYTES:
                raise ValueError("workflow size exceeds its supported bound")
            _positive(value["node_count"], "node_count")
            for field in ("class_types", "model_references"):
                items = value[field]
                if (
                    not isinstance(items, list)
                    or any(not isinstance(item, str) or not item for item in items)
                    or items != sorted(set(items))
                ):
                    raise ValueError(f"{field} is not a canonical text array")
            _positive(value["created_at_ns"], "created_at_ns")
            _positive(value["updated_at_ns"], "updated_at_ns")
            if value["updated_at_ns"] < value["created_at_ns"]:
                raise ValueError("updated_at_ns precedes created_at_ns")
            normalize_product_idempotency_key(value["last_idempotency_key"])
            if (
                not isinstance(value["last_request_sha256"], str)
                or _SHA256.fullmatch(value["last_request_sha256"]) is None
            ):
                raise ValueError("request SHA-256 is invalid")
        except (KeyError, TypeError, ValueError) as exc:
            raise ComfyWorkflowCatalogError(
                "stored workflow catalog document is malformed"
            ) from exc
        return value

    def _project(
        self,
        snapshot: JobDocumentSnapshot,
        *,
        include_workflow: bool,
        include_requirement_details: bool = True,
    ) -> Mapping[str, Any]:
        value = self._validated_document(snapshot)
        projection: dict[str, Any] = {
            "schema_version": COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION,
            "workflow_id": value["workflow_id"],
            "owner_id": value["owner_id"],
            "name": value["name"],
            "description": value["description"],
            "tags": list(value["tags"]),
            "revision": snapshot.revision,
            "generation": snapshot.generation,
            "change_token": snapshot.change_token,
            "workflow_artifact_id": value["workflow_artifact_id"],
            "analysis": {
                "workflow_sha256": value["workflow_sha256"],
                "size_bytes": value["size_bytes"],
                "node_count": value["node_count"],
                "class_type_count": len(value["class_types"]),
                "model_reference_count": len(value["model_references"]),
                "live_catalog_used": False,
                "loads_weights": False,
            },
            "created_at_ns": value["created_at_ns"],
            "updated_at_ns": value["updated_at_ns"],
            "durable": snapshot.durable,
            "deleted": snapshot.deleted,
            **({"placement_policy": value["placement_policy"]} if "placement_policy" in value else {}),
        }
        if include_requirement_details:
            projection["analysis"].update(
                {
                    "class_types": list(value["class_types"]),
                    "model_references": list(value["model_references"]),
                }
            )
        if include_workflow:
            projection["workflow"] = self._load_workflow(value)
        return projection

    def _load_workflow(
        self,
        document: Mapping[str, Any],
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]:
        _check_search_cancel(cancel_check)
        manifest = self.artifact_store.verify(
            document["workflow_artifact_id"], cancel_check=cancel_check
        )
        if (
            manifest.sha256 != document["workflow_sha256"]
            or manifest.size_bytes != document["size_bytes"]
            or manifest.size_bytes > MAX_COMFY_WORKFLOW_BYTES
        ):
            raise ComfyWorkflowCatalogError(
                "workflow artifact metadata is inconsistent"
            )
        content = b"".join(
            self.artifact_store.iter_verified_range(
                manifest,
                cancel_check=cancel_check,
            )
        )
        _check_search_cancel(cancel_check)
        value = loads_bounded_json(content, max_bytes=MAX_COMFY_WORKFLOW_BYTES)
        if not isinstance(value, Mapping):
            raise ComfyWorkflowCatalogError("workflow artifact is not a JSON object")
        analysis = validate_comfy_api_workflow(value)
        _check_search_cancel(cancel_check)
        expected = self._analysis_from_document(document)
        if analysis != expected:
            raise ComfyWorkflowCatalogError(
                "workflow artifact analysis is inconsistent"
            )
        return dict(value)

    @staticmethod
    def _analysis_from_document(document: Mapping[str, Any]) -> ComfyWorkflowAnalysis:
        return ComfyWorkflowAnalysis(
            schema_version=1,
            workflow_sha256=document["workflow_sha256"],
            size_bytes=document["size_bytes"],
            node_count=document["node_count"],
            class_types=tuple(document["class_types"]),
            model_references=tuple(document["model_references"]),
            missing_node_types=(),
            blockers=(),
            warnings=(),
            live_catalog_used=False,
        )

    def _ensure_workflow_artifact(
        self,
        content: bytes,
        analysis: ComfyWorkflowAnalysis,
    ) -> Any:
        artifact_id = "sha256:" + analysis.workflow_sha256
        existing = self.artifact_store.get(artifact_id)
        if existing is not None:
            return self.artifact_store.verify(artifact_id)
        try:
            return self.artifact_store.put_bytes(
                content,
                media_type=COMFY_WORKFLOW_CATALOG_MEDIA_TYPE,
                producer="comfy.workflow-catalog",
                provenance={"authority": "agent-rocko", "source": "inline-api-graph"},
                metadata={"format": "comfy-api", "schema_version": 1},
            )
        except ProductArtifactConflict:
            # A concurrent or cross-domain CAS writer may already own immutable
            # metadata for these exact bytes.  Content identity remains enough
            # for catalog reuse; verify the singular blob before accepting it.
            return self.artifact_store.verify(artifact_id)

    def _release_uncommitted_reference(
        self,
        reference: ProductArtifactReference,
        *,
        accepted: JobDocumentSnapshot | None,
    ) -> None:
        active_reference = (
            None
            if accepted is None or accepted.deleted
            else self._reference_from_document(self._validated_document(accepted))
        )
        self._remove_exact_reference_if_inactive(
            reference,
            active_reference=active_reference,
        )

    def _reference_from_document(
        self,
        document: Mapping[str, Any],
    ) -> ProductArtifactReference:
        reference_id = document["artifact_reference_id"]
        artifact_id = document["workflow_artifact_id"]
        existing = self.artifact_store.get_reference(reference_id)
        if existing is not None:
            expected_owner = f"comfy-workflow:{document['workflow_id']}"
            if (
                existing.artifact_id != artifact_id
                or existing.owner_kind != "system"
                or existing.owner_id != expected_owner
                or existing.purpose != "catalog-revision"
                or existing.retain_until_ns is not None
            ):
                raise ProductArtifactConflict(
                    "catalog reference identity belongs to another owner"
                )
            return existing
        manifest = self.artifact_store.get(artifact_id)
        if manifest is None:
            raise ComfyWorkflowCatalogError(
                "catalog document references a missing artifact"
            )
        return ProductArtifactReference(
            reference_id=reference_id,
            artifact_id=artifact_id,
            owner_kind="system",
            owner_id=f"comfy-workflow:{document['workflow_id']}",
            purpose="catalog-revision",
            created_at_ns=manifest.created_at_ns,
            retain_until_ns=None,
        )

    def _remove_exact_reference_if_inactive(
        self,
        reference: ProductArtifactReference,
        *,
        active_reference: ProductArtifactReference | None,
    ) -> bool:
        if active_reference is not None:
            if active_reference.reference_id == reference.reference_id:
                if active_reference != reference:
                    raise ProductArtifactConflict(
                        "active catalog reference identity is inconsistent"
                    )
                return False
        existing = self.artifact_store.get_reference(reference.reference_id)
        if existing is None:
            return False
        if existing != reference:
            raise ProductArtifactConflict(
                "journaled reference identity belongs to another owner"
            )
        return self.artifact_store.remove_reference(
            reference.reference_id,
            expected_artifact_id=reference.artifact_id,
            now_ns=_now_after(reference.created_at_ns),
        )

    def recover_pending_references(self) -> Mapping[str, int]:
        """Reconcile only exact durable journal intents before catalog use.

        One damaged journal row, or one intent whose catalog document cannot be
        read, is noted, left exactly as saved and skipped; the healthy intents
        still reconcile and only they are counted.  save() and delete() keep
        the fail-closed read so they never mutate past an unreadable intent.
        """

        return self._recover_pending(skip_damaged=True)

    def _recover_pending(self, *, skip_damaged: bool) -> Mapping[str, int]:
        with self._mutation_lock:
            with self.recovery_journal.exclusive() as recovery:
                committed, uncommitted = self._recover_pending_locked(
                    recovery,
                    skip_damaged=skip_damaged,
                )
        if committed or uncommitted:
            self._log(
                "comfy.workflow_catalog.recovered",
                "catalog",
                "completed",
                {
                    "committed_intents_reconciled": committed,
                    "uncommitted_intents_rolled_back": uncommitted,
                },
            )
        return {
            "recovered_intents": committed + uncommitted,
            "committed_intents_reconciled": committed,
            "uncommitted_intents_rolled_back": uncommitted,
        }

    def _recover_pending_locked(
        self,
        recovery: ComfyWorkflowRecoveryTransaction,
        *,
        skip_damaged: bool = False,
    ) -> tuple[int, int]:
        committed = 0
        uncommitted = 0
        if not skip_damaged:
            for intent in recovery.pending():
                if self._reconcile_intent_locked(recovery, intent):
                    committed += 1
                else:
                    uncommitted += 1
            return committed, uncommitted
        for checked in recovery.pending_checked():
            intent = checked.intent
            if intent is None:
                note_failure(
                    "comfy.workflow_catalog.recovery_intent_unreadable",
                    "A saved workflow catalog recovery intent failed its integrity check; it was left as saved and skipped.",
                    component="comfy_workflow_catalog",
                    error=checked.error,
                    code="comfy.workflow_catalog.recovery_intent_unreadable",
                    correlation={"intent_id": checked.intent_id},
                    log=self.operation_log,
                    collection=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
                )
                continue
            try:
                reconciled = self._reconcile_intent_locked(recovery, intent)
            except ComfyWorkflowCatalogConflict:
                raise
            except (JobDocumentIntegrityError, ComfyWorkflowCatalogError) as exc:
                # Only the read of the intent's catalog document raises these,
                # before any reference effect; the intent and both references
                # stay exactly as saved for a later repair.
                note_failure(
                    "comfy.workflow_catalog.recovery_target_unreadable",
                    "A workflow catalog record named by a saved recovery intent could not be read; the intent was left as saved and skipped.",
                    component="comfy_workflow_catalog",
                    error=exc,
                    code="comfy.workflow_catalog.recovery_target_unreadable",
                    correlation={
                        "intent_id": intent.intent_id,
                        "workflow_id": intent.workflow_id,
                    },
                    log=self.operation_log,
                    collection=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
                )
                continue
            if reconciled:
                committed += 1
            else:
                uncommitted += 1
        return committed, uncommitted

    def _reconcile_intent_locked(
        self,
        recovery: ComfyWorkflowRecoveryTransaction,
        intent: ComfyWorkflowReferenceIntent,
    ) -> bool:
        committed, active_reference = self._intent_was_committed(intent)
        if intent.new_reference is not None:
            if committed and active_reference == intent.new_reference:
                self.artifact_store.ensure_reference(intent.new_reference)
            else:
                self._remove_exact_reference_if_inactive(
                    intent.new_reference,
                    active_reference=active_reference,
                )
        if committed and intent.release_reference is not None:
            self._remove_exact_reference_if_inactive(
                intent.release_reference,
                active_reference=active_reference,
            )
        recovery.resolve(intent)
        return committed

    def _intent_was_committed(
        self,
        intent: ComfyWorkflowReferenceIntent,
    ) -> tuple[bool, ProductArtifactReference | None]:
        try:
            current = self.store.load(intent.workflow_id, include_deleted=True)
        except KeyError:
            current = None
        active_reference = None
        if current is not None:
            document = self._validated_document(current)
            if not current.deleted:
                active_reference = self._reference_from_document(document)
            if intent.operation == "save" and (
                current.revision == intent.target_revision
                and active_reference == intent.new_reference
            ):
                return True, active_reference
            if intent.operation == "delete" and (
                current.deleted
                and current.revision == intent.target_revision
                and current.change_token == intent.document_sha256
            ):
                return True, active_reference
        changes = self.store.history(
            intent.workflow_id,
            after_revision=intent.target_revision - 1,
            limit=1,
        )
        if not changes or changes[0].revision != intent.target_revision:
            return False, active_reference
        change = changes[0]
        expected_actions = (
            {"create", "save"} if intent.operation == "save" else {"delete"}
        )
        if change.action not in expected_actions:
            return False, active_reference
        if change.command_id == intent.command_id:
            if change.change_token != intent.document_sha256:
                raise ComfyWorkflowRecoveryError(
                    "committed catalog command disagrees with recovery intent"
                )
            return True, active_reference
        return change.change_token == intent.document_sha256, active_reference

    @staticmethod
    def _deleted_projection(snapshot: JobDocumentSnapshot) -> Mapping[str, Any]:
        return {
            "workflow_id": snapshot.document_id,
            "revision": snapshot.revision,
            "generation": snapshot.generation,
            "change_token": snapshot.change_token,
            "deleted": True,
            "durable": snapshot.durable,
            "updated_at_ns": snapshot.updated_at_ns,
        }

    def _log(
        self,
        event_type: str,
        workflow_id: str,
        outcome: str,
        details: Mapping[str, Any],
    ) -> None:
        if self.operation_log is None:
            return
        try:
            self.operation_log.emit(
                level="WARNING" if outcome == "failed" else "INFO",
                event_type=event_type,
                component="creator.comfy",
                message="Advanced one durable reusable Comfy workflow boundary.",
                correlation={"workflow_id": workflow_id},
                details=details,
                outcome=outcome,
                durable=True,
            )
        except Exception:
            # A durable catalog commit cannot be rolled back after a log sink
            # failure.  The caller can still read the authoritative revision
            # and its job-document history.
            return


__all__ = [
    "COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA",
    "COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION",
    "COMFY_WORKFLOW_CATALOG_MEDIA_TYPE",
    "ComfyWorkflowCatalog",
    "ComfyWorkflowCatalogConflict",
    "ComfyWorkflowCatalogError",
]
