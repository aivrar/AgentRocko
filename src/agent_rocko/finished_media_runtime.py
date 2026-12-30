"""Durable CPU-first finished-media execution under Agent Rocko authority."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .bounded_json import read_bounded_json
from .model_provider import CancellationSignal
from .finished_media_contracts import (
    FinishedMediaPlan,
    compile_finished_media_arguments,
    finished_media_capability_matrix,
)
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from .job_document_store import (
    MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
    MAX_JOB_DOCUMENT_HISTORY_PAGE,
    DurableJobDocumentStore,
    JobDocumentConflict,
    JobDocumentSnapshot,
)
from .log_failure_note import note_failure
from .operation_debug_log import OperationDebugLog
from .product_artifacts import (
    ProductArtifactConflict,
    ProductArtifactError,
    ProductArtifactManifest,
    ProductArtifactReference,
    ProductArtifactStore,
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
from .product_operation_identity import ProductOperationIdentityConflict
from .resource_contracts import AdmissionClass, ResourceVector
from .resource_governed_native_process import (
    ResourceGovernedNativeProcessResult,
    ResourceGovernedNativeProcessRunner,
)


FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA = "creator.finished-media.operation"
FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION = 1
FINISHED_MEDIA_SOURCE_AUTHORITY = "media.finish"
MAX_FFPROBE_JSON_BYTES = 4 * 1024 * 1024
FINISHED_MEDIA_TEMPORARY_HEADROOM_BYTES = 256 * 1024 * 1024
_TERMINAL_STATES = frozenset({"completed", "failed", "cancelled", "indeterminate"})
_IDENTIFIER_CHARACTERS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-"
)
_FINISHED_MEDIA_DOCUMENT_FIELDS = frozenset(
    {
        "schema_version",
        "operation_id",
        "job_id",
        "owner_id",
        "idempotency_key",
        "plan",
        "plan_sha256",
        "state",
        "phase",
        "attempt",
        "progress_truth",
        "progress_fraction",
        "timeout_truth",
        "cancellation_truth",
        "cleanup_truth",
        "resource_request",
        "artifact_ids",
        "donor_provenance",
        "failure",
        "final_receipt",
        "lifecycle",
    }
)
_FINISHED_MEDIA_STATES = frozenset(
    {
        "pending",
        "admitted",
        "running",
        "verifying",
        "cancel_requested",
        "completed",
        "failed",
        "cancelled",
        "indeterminate",
    }
)
_TRUTH_STATES = frozenset({"known", "unknown", "indeterminate", "not_applicable"})
_STEP_STATES = frozenset(
    {"pending", "in_progress", "completed", "failed", "not_applicable", "unknown"}
)
_HEX = frozenset("0123456789abcdef")


class FinishedMediaRuntimeError(RuntimeError):
    """Base error for the shared native media authority."""


class FinishedMediaConflict(FinishedMediaRuntimeError):
    """A command conflicts with immutable or active operation state."""


def _identifier(value: Any, field: str, *, maximum: int = 256) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
        or any(character not in _IDENTIFIER_CHARACTERS for character in value)
    ):
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _strict_positive_integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _strict_sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(
        character not in _HEX for character in value
    ):
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return value


def _validate_failure(value: Any, operation_id: str) -> ProductError | None:
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) != {
        "code",
        "message",
        "retryable",
        "truth_state",
    }:
        raise ValueError("failure must be null or the exact failure object")
    if not isinstance(value["code"], str):
        raise TypeError("failure code must be text")
    if not isinstance(value["message"], str):
        raise TypeError("failure message must be text")
    if not isinstance(value["retryable"], bool):
        raise TypeError("failure retryable must be boolean")
    if not isinstance(value["truth_state"], str):
        raise TypeError("failure truth_state must be text")
    return ProductError(
        code=value["code"],
        message=value["message"],
        retryable=value["retryable"],
        truth_state=value["truth_state"],
        context_id=operation_id,
    )


def _validate_lifecycle(value: Any) -> tuple[ProductLifecycleStep, ...]:
    if not isinstance(value, Mapping) or set(value) != set(PRODUCT_LIFECYCLE_PHASES):
        raise ValueError("lifecycle must contain exactly the canonical phases")
    steps = []
    for phase in PRODUCT_LIFECYCLE_PHASES:
        raw = value[phase]
        if not isinstance(raw, Mapping) or set(raw) != {
            "state",
            "observed_at_ns",
            "reason_code",
        }:
            raise ValueError("lifecycle step has an invalid shape")
        state = raw["state"]
        observed_at_ns = raw["observed_at_ns"]
        reason_code = raw["reason_code"]
        if not isinstance(state, str) or state not in _STEP_STATES:
            raise ValueError("lifecycle step state is invalid")
        if observed_at_ns is not None:
            _strict_positive_integer(observed_at_ns, "lifecycle observed_at_ns")
        if reason_code is not None and not isinstance(reason_code, str):
            raise TypeError("lifecycle reason_code must be text or null")
        steps.append(ProductLifecycleStep(phase, state, observed_at_ns, reason_code))
    return tuple(steps)


def _validate_finished_media_document(
    stored: JobDocumentSnapshot,
) -> tuple[
    Mapping[str, Any],
    ProductError | None,
    tuple[ProductLifecycleStep, ...],
]:
    """Validate durable media truth without permissive scalar coercion."""

    try:
        operation_id = _stored_finished_media_operation_id(stored)
        document = stored.document
        if set(document) != _FINISHED_MEDIA_DOCUMENT_FIELDS:
            raise ValueError("document fields do not match schema version one")
        schema_version = document["schema_version"]
        if (
            isinstance(schema_version, bool)
            or not isinstance(schema_version, int)
            or schema_version != FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION
        ):
            raise ValueError("schema_version is unsupported")
        _identifier(document["operation_id"], "operation_id", maximum=160)
        job_id = _identifier(document["job_id"], "job_id")
        if job_id != f"media:{operation_id}":
            raise ValueError("job_id does not match operation_id")
        _identifier(document["owner_id"], "owner_id")
        normalize_product_idempotency_key(document["idempotency_key"])
        if not isinstance(document["plan"], Mapping):
            raise TypeError("plan must be an object")
        plan = FinishedMediaPlan.from_dict(document["plan"])
        plan_sha256 = _strict_sha256(document["plan_sha256"], "plan_sha256")
        if plan.plan_sha256 != plan_sha256:
            raise ValueError("plan_sha256 does not match plan")
        state = document["state"]
        if not isinstance(state, str) or state not in _FINISHED_MEDIA_STATES:
            raise ValueError("state is unsupported")
        phase = document["phase"]
        if not isinstance(phase, str) or phase not in PRODUCT_LIFECYCLE_PHASES:
            raise ValueError("phase is unsupported")
        _strict_positive_integer(document["attempt"], "attempt")
        for field in (
            "progress_truth",
            "timeout_truth",
            "cancellation_truth",
            "cleanup_truth",
        ):
            field_value = document[field]
            if not isinstance(field_value, str) or field_value not in _TRUTH_STATES:
                raise ValueError(f"{field} is unsupported")
        progress = document["progress_fraction"]
        if progress is not None and (
            isinstance(progress, bool)
            or not isinstance(progress, (int, float))
            or not 0.0 <= progress <= 1.0
        ):
            raise ValueError("progress_fraction must be a finite unit fraction or null")
        if (progress is None) == (document["progress_truth"] == "known"):
            raise ValueError("progress value and truth state are inconsistent")
        for field in ("resource_request", "donor_provenance"):
            if not isinstance(document[field], Mapping):
                raise TypeError(f"{field} must be an object")
        artifact_ids = document["artifact_ids"]
        if (
            not isinstance(artifact_ids, list)
            or len(artifact_ids) > 16
            or len(artifact_ids) != len(set(artifact_ids))
        ):
            raise ValueError("artifact_ids must be a bounded unique array")
        for artifact_id in artifact_ids:
            if not isinstance(artifact_id, str) or not artifact_id.startswith("sha256:"):
                raise ValueError("artifact_id is invalid")
            _strict_sha256(artifact_id[7:], "artifact_id digest")
        final_receipt = document["final_receipt"]
        if final_receipt is not None and not isinstance(final_receipt, Mapping):
            raise TypeError("final_receipt must be an object or null")
        failure = _validate_failure(document["failure"], operation_id)
        lifecycle = _validate_lifecycle(document["lifecycle"])
    except (KeyError, TypeError, ValueError) as exc:
        raise FinishedMediaRuntimeError(
            "stored finished-media operation document is malformed"
        ) from exc
    return document, failure, lifecycle


def _stored_finished_media_operation_id(snapshot: JobDocumentSnapshot) -> str:
    if (
        snapshot.document_schema != FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA
        or snapshot.document_schema_version != FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION
    ):
        raise FinishedMediaRuntimeError(
            "stored finished-media operation has an unsupported document schema"
        )
    try:
        operation_id = _identifier(
            snapshot.document.get("operation_id"), "operation_id", maximum=160
        )
    except ValueError as exc:
        raise FinishedMediaRuntimeError(
            "stored finished-media operation has an invalid operation_id"
        ) from exc
    if snapshot.document_id != operation_id:
        raise FinishedMediaRuntimeError(
            "stored finished-media document_id and operation_id do not match"
        )
    return operation_id


def _now_after(prior: int = 0) -> int:
    return max(time.time_ns(), prior + 1, 1)


def _clone(value: Mapping[str, Any]) -> dict[str, Any]:
    return json.loads(
        json.dumps(
            dict(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def _phase_document() -> dict[str, dict[str, Any]]:
    return {
        phase: {"state": "pending", "observed_at_ns": None, "reason_code": None}
        for phase in PRODUCT_LIFECYCLE_PHASES
    }


def _set_phase(
    document: dict[str, Any],
    phase: str,
    state: str,
    observed_at_ns: int,
    reason_code: str | None = None,
) -> None:
    document["lifecycle"][phase] = {
        "state": state,
        "observed_at_ns": observed_at_ns,
        "reason_code": reason_code,
    }


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _binary(value: str) -> Path | None:
    resolved = shutil.which(value)
    if resolved is None:
        candidate = Path(value).resolve(strict=False)
        if not candidate.is_file():
            return None
        resolved = str(candidate)
    path = Path(resolved).resolve(strict=True)
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        return None
    return path


def _float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not 0 <= result <= 10 * 365 * 24 * 60 * 60:
        return None
    return result


def _normalize_probe(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise FinishedMediaRuntimeError("ffprobe returned a non-object")
    raw_streams = value.get("streams")
    if not isinstance(raw_streams, list) or len(raw_streams) > 256:
        raise FinishedMediaRuntimeError("ffprobe stream inventory is invalid")
    streams = []
    for raw in raw_streams:
        if not isinstance(raw, Mapping):
            raise FinishedMediaRuntimeError("ffprobe stream record is invalid")
        codec_type = raw.get("codec_type")
        if codec_type not in {"audio", "video", "subtitle", "data", "attachment"}:
            continue
        stream: dict[str, Any] = {
            "index": raw.get("index") if isinstance(raw.get("index"), int) else None,
            "codec_type": codec_type,
            "codec_name": str(raw.get("codec_name") or "unknown")[:64],
            "duration_seconds": _float(raw.get("duration")),
        }
        if codec_type == "audio":
            stream.update(
                sample_rate_hz=(
                    int(raw["sample_rate"])
                    if str(raw.get("sample_rate") or "").isdigit()
                    else None
                ),
                channels=(raw.get("channels") if isinstance(raw.get("channels"), int) else None),
                sample_format=str(raw.get("sample_fmt") or "unknown")[:32],
            )
        if codec_type == "video":
            stream.update(
                width=(raw.get("width") if isinstance(raw.get("width"), int) else None),
                height=(raw.get("height") if isinstance(raw.get("height"), int) else None),
                pixel_format=str(raw.get("pix_fmt") or "unknown")[:32],
                frame_rate=str(raw.get("avg_frame_rate") or "unknown")[:32],
            )
        streams.append(stream)
    raw_format = value.get("format")
    if not isinstance(raw_format, Mapping):
        raw_format = {}
    size_bytes = None
    if str(raw_format.get("size") or "").isdigit():
        size_bytes = int(raw_format["size"])
    return {
        "format_names": sorted(
            {
                item.strip()
                for item in str(raw_format.get("format_name") or "").split(",")
                if item.strip()
            }
        ),
        "duration_seconds": _float(raw_format.get("duration")),
        "size_bytes": size_bytes,
        "streams": streams,
        "audio_stream_count": sum(item["codec_type"] == "audio" for item in streams),
        "video_stream_count": sum(item["codec_type"] == "video" for item in streams),
    }


def _output_media_type(container: str, *, has_video: bool) -> str:
    media_type = {
        "json": "application/vnd.agent-rocko.loudness+json",
        "jpg": "image/jpeg",
        "flac": "audio/flac",
        "m4a": "audio/mp4",
        "mkv": "video/x-matroska" if has_video else "audio/x-matroska",
        "mov": "video/quicktime",
        "mp3": "audio/mpeg",
        "mp4": "video/mp4" if has_video else "audio/mp4",
        "ogg": "audio/ogg",
        "wav": "audio/wav",
        "webm": "video/webm" if has_video else "audio/webm",
    }[container]
    return media_type


class _CombinedCancellation:
    def __init__(
        self,
        local: threading.Event,
        request: CancellationSignal | None,
        deadline_monotonic_ns: int | None,
    ) -> None:
        self.local = local
        self.request = request
        self.deadline_monotonic_ns = deadline_monotonic_ns

    def is_set(self) -> bool:
        return (
            self.local.is_set()
            or (self.request is not None and self.request.is_set())
            or (
                self.deadline_monotonic_ns is not None
                and time.monotonic_ns() >= self.deadline_monotonic_ns
            )
        )


class FinishedMediaOperationSource:
    """Normalized operation projection over one durable media document."""

    def __init__(
        self,
        store: DurableJobDocumentStore,
        operation_id: str,
        *,
        is_live: Callable[[JobDocumentSnapshot], bool] | None = None,
    ) -> None:
        if not isinstance(store, DurableJobDocumentStore):
            raise TypeError("store must be DurableJobDocumentStore")
        if is_live is not None and not callable(is_live):
            raise TypeError("is_live must be callable or null")
        self.store = store
        self.operation_id = _identifier(operation_id, "operation_id", maximum=160)
        self._is_live = is_live
        self.source_authority = FINISHED_MEDIA_SOURCE_AUTHORITY
        self.source_locator = self.operation_id

    def snapshot(self) -> ProductOperationSnapshot | None:
        try:
            stored = self.store.load(self.operation_id)
        except KeyError:
            return None
        if _stored_finished_media_operation_id(stored) != self.operation_id:
            raise FinishedMediaRuntimeError(
                "stored finished-media operation does not match the requested source"
            )
        return self._project(
            stored,
            live=self._is_live(stored) if self._is_live is not None else False,
        )

    @staticmethod
    def _project(
        stored: JobDocumentSnapshot, *, live: bool = False
    ) -> ProductOperationSnapshot:
        document, failure, lifecycle = _validate_finished_media_document(stored)
        durable_state = document["state"]
        liveness_unconfirmed = durable_state not in _TERMINAL_STATES and not live
        if liveness_unconfirmed:
            failure = ProductError(
                code="media.process_liveness_unconfirmed",
                message=(
                    "The durable finished-media operation is not executing in this "
                    "runtime process"
                ),
                retryable=False,
                truth_state="indeterminate",
                context_id=document["operation_id"],
            )
        state = "indeterminate" if liveness_unconfirmed else durable_state
        operation_state = {
            "pending": "queued",
            "admitted": "active",
            "running": "active",
            "verifying": "active",
            "cancel_requested": "cancel_requested",
            "completed": "completed",
            "failed": "failed",
            "cancelled": "cancelled",
            "indeterminate": "indeterminate",
        }[state]
        progress = None if liveness_unconfirmed else document["progress_fraction"]
        progress_truth = (
            "indeterminate" if liveness_unconfirmed else document["progress_truth"]
        )
        job = ProductJobSnapshot(
            schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
            job_id=document["job_id"],
            operation_id=document["operation_id"],
            owner_id=document["owner_id"],
            source_authority=FINISHED_MEDIA_SOURCE_AUTHORITY,
            source_revision=stored.revision,
            state=state,
            phase=document["phase"],
            attempt=document["attempt"],
            progress_truth=progress_truth,
            progress_fraction=progress,
            timeout_truth=document["timeout_truth"],
            cancellation_truth=document["cancellation_truth"],
            cleanup_truth="indeterminate" if liveness_unconfirmed else document["cleanup_truth"],
            resource_request=document["resource_request"],
            output_artifact_ids=tuple(document["artifact_ids"]),
            donor_provenance=document["donor_provenance"],
            failure=failure,
            updated_at_ns=stored.updated_at_ns,
        )
        return ProductOperationSnapshot(
            schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
            generation=stored.generation,
            operation_id=document["operation_id"],
            owner_id=document["owner_id"],
            source_authority=FINISHED_MEDIA_SOURCE_AUTHORITY,
            source_revision=stored.revision,
            mode="job",
            state=operation_state,
            phase=document["phase"],
            lifecycle=lifecycle,
            jobs=(job,),
            idempotency_key=document["idempotency_key"],
            donor_provenance=document["donor_provenance"],
            final_receipt=document["final_receipt"],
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
            raise KeyError("finished-media operation is missing")
        if generation is not None and generation != snapshot.generation:
            return ProductEventPage(
                generation=snapshot.generation,
                operation_id=self.operation_id,
                after_cursor=after_cursor,
                next_cursor=after_cursor,
                has_more=False,
                events=(),
                replacement_snapshot=snapshot,
            )
        changes = self.store.history(
            self.operation_id,
            after_revision=after_cursor,
            limit=min(limit, MAX_JOB_DOCUMENT_HISTORY_PAGE),
        )
        events = tuple(
            ProductEvent(
                schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
                generation=snapshot.generation,
                event_id=f"media-{self.operation_id}-{change.revision}",
                operation_id=self.operation_id,
                job_id=snapshot.jobs[0].job_id,
                cursor=change.revision,
                event_type=f"media.finish.{change.action}",
                phase=snapshot.phase if change.revision == snapshot.source_revision else "progress",
                occurred_at_ns=change.changed_at_ns,
                causation_id=change.command_id,
                correlation_id=self.operation_id,
                payload={
                    "revision": change.revision,
                    "action": change.action,
                    "change_token": change.change_token,
                },
                source_authority=FINISHED_MEDIA_SOURCE_AUTHORITY,
                source_event_hash=change.change_token,
            )
            for change in changes
        )
        next_cursor = events[-1].cursor if events else after_cursor
        return ProductEventPage(
            generation=snapshot.generation,
            operation_id=self.operation_id,
            after_cursor=after_cursor,
            next_cursor=next_cursor,
            has_more=next_cursor < snapshot.event_cursor,
            events=events,
        )


class FinishedMediaRuntime:
    """Analyze and execute one shared, durable, CPU-only media pipeline."""

    def __init__(
        self,
        operation_store: DurableJobDocumentStore,
        artifact_store: ProductArtifactStore,
        *,
        process_runner: ResourceGovernedNativeProcessRunner | None,
        owner_instance_id: str,
        operation_directory: ProductOperationProjectionDirectory | None = None,
        operation_log: OperationDebugLog | None = None,
        ffmpeg_executable: str = "ffmpeg",
        ffprobe_executable: str = "ffprobe",
    ) -> None:
        if not isinstance(operation_store, DurableJobDocumentStore):
            raise TypeError("operation_store must be DurableJobDocumentStore")
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
        if process_runner is not None and not isinstance(
            process_runner, ResourceGovernedNativeProcessRunner
        ):
            raise TypeError("process_runner has the wrong type")
        if operation_directory is not None and not isinstance(
            operation_directory, ProductOperationProjectionDirectory
        ):
            raise TypeError("operation_directory has the wrong type")
        self.operation_store = operation_store
        self.artifact_store = artifact_store
        self.process_runner = process_runner
        self.owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
        self.operation_directory = operation_directory
        self.operation_log = operation_log
        self.ffmpeg_executable = ffmpeg_executable
        self.ffprobe_executable = ffprobe_executable
        self._registered_sources: set[str] = set()
        self._source_lock = threading.Lock()
        self._active: dict[str, threading.Event] = {}
        self._lock = threading.RLock()
        self._availability_cache: dict[str, Any] | None = None
        self._restore_registered_sources()

    def availability(self) -> Mapping[str, Any]:
        with self._lock:
            if self._availability_cache is None:
                ffmpeg = _binary(self.ffmpeg_executable)
                ffprobe = _binary(self.ffprobe_executable)
                blockers = []
                if self.process_runner is None:
                    blockers.append("media.global_resource_broker_unavailable")
                if ffmpeg is None:
                    blockers.append("media.ffmpeg_unavailable")
                if ffprobe is None:
                    blockers.append("media.ffprobe_unavailable")
                self._availability_cache = {
                    "available": not blockers,
                    "blockers": blockers,
                    "ffmpeg": (
                        None
                        if ffmpeg is None
                        else {"name": ffmpeg.name, "sha256": _hash_file(ffmpeg)}
                    ),
                    "ffprobe": (
                        None
                        if ffprobe is None
                        else {"name": ffprobe.name, "sha256": _hash_file(ffprobe)}
                    ),
                    "resource_governed": self.process_runner is not None,
                }
            return _clone(self._availability_cache)

    def _register_source(self, operation_id: str) -> FinishedMediaOperationSource:
        source = FinishedMediaOperationSource(
            self.operation_store,
            operation_id,
            is_live=self._is_live_snapshot,
        )
        if self.operation_directory is not None:
            with self._source_lock:
                if operation_id in self._registered_sources:
                    return source
                self.operation_directory.register(source)
                self._registered_sources.add(operation_id)
        return source

    def _require_registered(self, snapshot: JobDocumentSnapshot) -> None:
        """Acting on a saved record needs its registration; one another owner holds, or one whose
        embedded operation id names another record, is left alone."""
        operation_id = _stored_finished_media_operation_id(snapshot)  # Raises when the ids differ.
        try:
            self._register_source(operation_id)
        except (ProductOperationIdentityConflict, ValueError) as exc:
            raise FinishedMediaConflict(
                "operation_id is already owned by another product authority"
            ) from exc

    def _is_live_snapshot(self, snapshot: JobDocumentSnapshot) -> bool:
        with self._lock:
            return snapshot.document_id in self._active

    def _project_snapshot(self, snapshot: JobDocumentSnapshot) -> ProductOperationSnapshot:
        return FinishedMediaOperationSource._project(
            snapshot, live=self._is_live_snapshot(snapshot)
        )

    def _restore_registered_sources(self) -> None:
        if self.operation_directory is None:
            return
        # As restore_job_document_operation_sources: one saved record never stops the start.
        after_document_id: str | None = None
        while True:
            try:
                page = self.operation_store.enumerate_current_checked(
                    after_document_id=after_document_id,
                    document_schema=FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA,
                    include_deleted=False,
                    limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
                )
            except Exception as exc:
                note_failure(
                    "media.saved_operations_unreadable",
                    "Saved finished-media operations could not be listed at start; the ones after the unreadable page are not shown.",
                    component="finished_media_runtime",
                    error=exc,
                    code="media.saved_operations_unreadable",
                    log=self.operation_log,
                )
                return
            if not page:
                return
            for row in page:
                snapshot = row.snapshot
                if snapshot is None:
                    note_failure(
                        "job_document.saved_record_damaged",
                        "A saved record failed its integrity check at start; it was left as saved and not used.",
                        component="finished_media_runtime",
                        error=row.error,
                        code="job_document.saved_record_damaged",
                        correlation={"document_id": row.document_id},
                        log=self.operation_log,
                        collection=FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA,
                    )
                    continue
                try:
                    self._register_source(_stored_finished_media_operation_id(snapshot))
                except Exception as exc:
                    note_failure(
                        "media.saved_operation_not_listed",
                        "A saved finished-media operation could not be listed at start; it stays saved but is not shown.",
                        component="finished_media_runtime",
                        error=exc,
                        code="media.saved_operation_not_listed",
                        correlation={"document_id": snapshot.document_id},
                        log=self.operation_log,
                    )
            if len(page) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE:
                return
            after_document_id = page[-1].cursor

    def operation(self, operation_id: str) -> ProductOperationSnapshot:
        snapshot = self._register_source(operation_id).snapshot()
        if snapshot is None:
            raise KeyError("finished-media operation is missing")
        return snapshot


    def owned_completed_image(self, owner_id: str, artifact_id: str) -> bool:
        """Source215: whether artifact_id is the image output of owner_id's own completed job, such as a
        media-extract-frame frame. Any doubt is False. It only reads; it never registers or changes a job."""
        try:
            manifest = self.artifact_store.require(artifact_id)
            if (manifest.producer != "agent-rocko-media-finish" or manifest.operation_id is None
                    or manifest.media_type not in {"image/png", "image/jpeg", "image/webp"}):
                return False
            document, _failure, _lifecycle = _validate_finished_media_document(
                self.operation_store.load(manifest.operation_id))
        except (KeyError, ValueError, TypeError, OSError, ProductArtifactError, FinishedMediaRuntimeError) as error:
            note_failure("media.owned_image_check_failed",
                         "A frame image could not be checked as the caller's own finished picture, so it was refused.",
                         component="finished_media_runtime", error=error, code="media.owned_image_check_failed",
                         correlation={"artifact_id": artifact_id}, log=self.operation_log)
            return False
        receipt = document["final_receipt"]
        return (document["owner_id"] == owner_id and document["state"] == "completed"
                and document["job_id"] == manifest.job_id
                and isinstance(receipt, Mapping) and receipt.get("output_artifact_id") == artifact_id)

    def events(
        self,
        operation_id: str,
        *,
        after_cursor: int = 0,
        limit: int = 1000,
        generation: str | None = None,
    ) -> ProductEventPage:
        return self._register_source(operation_id).events(
            after_cursor=after_cursor, limit=limit, generation=generation
        )

    def analyze(self, plan: FinishedMediaPlan) -> Mapping[str, Any]:
        if not isinstance(plan, FinishedMediaPlan):
            raise TypeError("plan must be FinishedMediaPlan")
        inputs = []
        for artifact_id in plan.parent_artifact_ids:
            manifest = self.artifact_store.verify(artifact_id)
            inputs.append(
                {
                    "artifact_id": manifest.artifact_id,
                    "media_type": manifest.media_type,
                    "size_bytes": manifest.size_bytes,
                    "sha256": manifest.sha256,
                }
            )
        temporary_estimate = max(
            FINISHED_MEDIA_TEMPORARY_HEADROOM_BYTES,
            sum(item["size_bytes"] for item in inputs) * 8,
        )
        if plan.mode in {"measure_loudness", "extract_frame"}:
            temporary_estimate = FINISHED_MEDIA_TEMPORARY_HEADROOM_BYTES
        temporary_free = shutil.disk_usage(self.artifact_store.temporary_root).free
        availability = dict(self.availability())
        availability["blockers"] = list(availability["blockers"])
        if temporary_free < temporary_estimate + FINISHED_MEDIA_TEMPORARY_HEADROOM_BYTES:
            availability["blockers"].append("media.temporary_space_insufficient")
        availability["available"] = not availability["blockers"]
        return {
            "schema_version": 1,
            "plan": plan.as_dict(),
            "plan_sha256": plan.plan_sha256,
            "inputs": inputs,
            "capability_matrix": dict(finished_media_capability_matrix()),
            "estimated_resources": self._resource_vector(plan).as_dict(),
            "temporary_space": {
                "estimated_bytes": temporary_estimate,
                "available_bytes": temporary_free,
                "reserved_headroom_bytes": FINISHED_MEDIA_TEMPORARY_HEADROOM_BYTES,
            },
            "availability": availability,
            "execution_ready": bool(availability["available"]),
            "loads_weights": False,
            "starts_process": False,
        }

    def submit(
        self,
        plan: FinishedMediaPlan,
        *,
        operation_id: str,
        owner_id: str,
        idempotency_key: str,
        request_cancellation: CancellationSignal | None = None,
        deadline_monotonic_ns: int | None = None,
    ) -> ProductOperationSnapshot:
        operation_id = _identifier(operation_id, "operation_id", maximum=160)
        owner_id = _identifier(owner_id, "owner_id")
        idempotency_key = normalize_product_idempotency_key(idempotency_key)
        if not isinstance(plan, FinishedMediaPlan):
            raise TypeError("plan must be FinishedMediaPlan")
        with self._lock:
            try:
                existing = self.operation_store.load(operation_id)
            except KeyError:
                existing = None
            if existing is not None:
                document, _failure, _lifecycle = _validate_finished_media_document(
                    existing
                )
                if (
                    document["owner_id"] != owner_id
                    or document["idempotency_key"] != idempotency_key
                    or document["plan_sha256"] != plan.plan_sha256
                ):
                    raise FinishedMediaConflict(
                        "operation_id was already used with different immutable input"
                    )
                return self._project_snapshot(existing)
            analysis = self.analyze(plan)
            if not analysis["execution_ready"]:
                raise FinishedMediaConflict(
                    "finished-media execution is blocked: "
                    + ", ".join(analysis["availability"]["blockers"])
                )
            observed = _now_after()
            lifecycle = _phase_document()
            document: dict[str, Any] = {
                "schema_version": FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION,
                "operation_id": operation_id,
                "job_id": f"media:{operation_id}",
                "owner_id": owner_id,
                "idempotency_key": idempotency_key,
                "plan": plan.as_dict(),
                "plan_sha256": plan.plan_sha256,
                "state": "pending",
                "phase": "submit",
                "attempt": 1,
                "progress_truth": "known",
                "progress_fraction": 0.1,
                "timeout_truth": "known",
                "cancellation_truth": "known",
                "cleanup_truth": "known",
                "resource_request": self._resource_vector(plan).as_dict(),
                "artifact_ids": [],
                "donor_provenance": {
                    "shared_service": "agent-rocko",
                    "starting_evidence": ["omni.composer", "vme.ffmpeg"],
                    "copied_donor_runtime": False,
                },
                "failure": None,
                "final_receipt": None,
                "lifecycle": lifecycle,
            }
            _set_phase(document, "validate", "completed", observed)
            _set_phase(document, "dry_run", "completed", observed)
            _set_phase(document, "submit", "completed", observed)
            reserved = self.operation_store.create(
                operation_id,
                document,
                document_schema=FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA,
                document_schema_version=FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION,
                command_id=f"media-reserve-{operation_id}",
                created_at_ns=observed,
            )
            try:
                self._register_source(operation_id)
            except ProductOperationIdentityConflict as exc:
                self.operation_store.delete(
                    reserved.document_id,
                    expected_revision=reserved.revision,
                    command_id=f"media-identity-conflict-{operation_id}",
                    confirmation=(
                        f"delete:{reserved.document_id}:{reserved.revision}"
                    ),
                )
                raise FinishedMediaConflict(
                    "operation_id is already owned by another product authority"
                ) from exc
            self._log(
                "media.finish.reserved",
                operation_id,
                "reserved",
                {
                    "plan_sha256": plan.plan_sha256,
                    "mode": plan.mode,
                    "input_artifact_ids": list(plan.parent_artifact_ids),
                    "requested_resources": document["resource_request"],
                },
            )
        return self._execute(
            reserved,
            request_cancellation=request_cancellation,
            deadline_monotonic_ns=deadline_monotonic_ns,
        )

    def recover(
        self,
        operation_id: str,
        *,
        request_cancellation: CancellationSignal | None = None,
        deadline_monotonic_ns: int | None = None,
    ) -> ProductOperationSnapshot:
        operation_id = _identifier(operation_id, "operation_id", maximum=160)
        with self._lock:
            current = self.operation_store.load(operation_id)
            document, _failure, _lifecycle = _validate_finished_media_document(
                current
            )
            self._require_registered(current)
            if operation_id in self._active:
                raise FinishedMediaConflict("finished-media operation is already active")
            if (document["state"] == "indeterminate" and _failure is not None
                    and _failure.code == "media.temporary_cleanup_failed"):
                return self._recover_temporary_cleanup(current)
            if document["state"] in _TERMINAL_STATES:
                return self._project_snapshot(current)
            if document["state"] == "cancel_requested":
                return self._cancelled(current, "media.request_cancelled")
            updated = _clone(document)
            observed = _now_after(current.updated_at_ns)
            updated["attempt"] = updated["attempt"] + 1
            updated["state"] = "pending"
            updated["phase"] = "recover"
            updated["progress_truth"] = "known"
            updated["progress_fraction"] = 0.0
            updated["failure"] = None
            _set_phase(updated, "recover", "completed", observed)
            recovered = self.operation_store.save(
                operation_id,
                updated,
                expected_revision=current.revision,
                command_id=f"media-recover-{operation_id}-{current.revision}",
                changed_at_ns=observed,
            )
        return self._execute(
            recovered,
            request_cancellation=request_cancellation,
            deadline_monotonic_ns=deadline_monotonic_ns,
        )

    def cancel(self, operation_id: str) -> ProductOperationSnapshot:
        operation_id = _identifier(operation_id, "operation_id", maximum=160)
        with self._lock:
            for attempt in range(3):
                current = self.operation_store.load(operation_id)
                document, _failure, _lifecycle = _validate_finished_media_document(
                    current
                )
                self._require_registered(current)
                if document["state"] in _TERMINAL_STATES:
                    return self._project_snapshot(current)
                event = self._active.get(operation_id)
                if event is not None:
                    event.set()
                updated = _clone(document)
                observed = _now_after(current.updated_at_ns)
                updated["state"] = "cancel_requested" if event is not None else "cancelled"
                updated["phase"] = "cancel"
                updated["cancellation_truth"] = "known"
                updated["cleanup_truth"] = "unknown" if event is not None else "known"
                _set_phase(
                    updated,
                    "cancel",
                    "in_progress" if event is not None else "completed",
                    observed,
                )
                if event is None:
                    _set_phase(updated, "cleanup", "completed", observed)
                try:
                    saved = self.operation_store.save(
                        operation_id,
                        updated,
                        expected_revision=current.revision,
                        command_id=f"media-cancel-{operation_id}-{current.revision}",
                        changed_at_ns=observed,
                    )
                except JobDocumentConflict:
                    if attempt == 2:
                        raise
                    continue
                self._log(
                    "media.finish.cancel_requested",
                    operation_id,
                    "cancel_requested" if event is not None else "cancelled",
                    {"active_process": event is not None},
                )
                return self._project_snapshot(saved)
            raise FinishedMediaConflict("finished-media cancel raced with state updates")

    def _execute(
        self,
        reserved: JobDocumentSnapshot,
        *,
        request_cancellation: CancellationSignal | None,
        deadline_monotonic_ns: int | None,
    ) -> ProductOperationSnapshot:
        operation_id = reserved.document_id
        document, _failure, _lifecycle = _validate_finished_media_document(reserved)
        local_cancellation = threading.Event()
        with self._lock:
            if operation_id in self._active:
                raise FinishedMediaConflict("finished-media operation is already active")
            latest = self.operation_store.load(operation_id)
            latest_document, _lf, _ll = _validate_finished_media_document(latest)
            if latest_document["state"] in _TERMINAL_STATES:
                return self._project_snapshot(latest)
            if latest_document["state"] == "cancel_requested":
                local_cancellation.set()
            reserved = latest
            document = latest_document
            self._active[operation_id] = local_cancellation
        cancellation = _CombinedCancellation(
            local_cancellation, request_cancellation, deadline_monotonic_ns
        )
        output_path: Path | None = None
        process_result: ResourceGovernedNativeProcessResult | None = None
        started = time.monotonic_ns()
        try:
            plan = FinishedMediaPlan.from_dict(document["plan"])
            normalization_processes = []
            if 'target_lufs' in plan.audio:
                # All added calibration/verification passes share one execution
                # deadline and the original cancellation/parent deadline.
                end = started + int(plan.execution['timeout_seconds']) * 10**9
                cancellation.deadline_monotonic_ns = min(end, cancellation.deadline_monotonic_ns or end)
            # The durable operation may recover later. Retain inputs before any
            # reader starts, just as completed outputs are retained by the run.
            for identity in plan.parent_artifact_ids:
                self.artifact_store.add_reference(ProductArtifactReference(
                    reference_id=f"media:{operation_id}:input:{identity[7:]}",
                    artifact_id=identity, owner_kind="operation", owner_id=operation_id,
                    purpose="finished_media_input", created_at_ns=reserved.created_at_ns,
                    retain_until_ns=None,
                ))
            ffmpeg = _binary(self.ffmpeg_executable)
            ffprobe = _binary(self.ffprobe_executable)
            if self.process_runner is None or ffmpeg is None or ffprobe is None:
                raise FinishedMediaRuntimeError("finished-media runtime became unavailable")
            primary_manifest, primary_path = self._artifact_path(plan.input_artifact_id)
            secondary_manifest = None
            secondary_path = None
            if plan.secondary_audio_artifact_id is not None:
                secondary_manifest, secondary_path = self._artifact_path(
                    plan.secondary_audio_artifact_id
                )
            current = self._transition(
                reserved,
                state="admitted",
                phase="admit",
                progress=0.2,
                phase_updates=(("admit", "completed", None),),
                action="admitted",
            )
            primary_probe, primary_probe_result = self._probe(
                ffprobe,
                primary_path,
                operation_id=operation_id,
                stage="primary",
                attempt=int(current.document["attempt"]),
                cancellation=cancellation,
            )
            self._log(
                "media.finish.input_probed",
                operation_id,
                "observed",
                {
                    "stage": "primary",
                    "audio_stream_count": primary_probe["audio_stream_count"],
                    "video_stream_count": primary_probe["video_stream_count"],
                    "duration_seconds": primary_probe["duration_seconds"],
                    "native_process": self._process_evidence(primary_probe_result),
                },
            )
            if plan.mode == "extract_frame":
                stream = next((item for item in primary_probe["streams"] if item["codec_type"] == "video"), {})
                width, height = stream.get("width"), stream.get("height")
                if not width or not height or not 1 <= width <= 16384 or not 1 <= height <= 16384 or width * height > 33_177_600:
                    raise FinishedMediaRuntimeError("Frame inspection supports known source dimensions up to 8K")
            if secondary_path is not None:
                secondary_probe, secondary_probe_result = self._probe(
                    ffprobe,
                    secondary_path,
                    operation_id=operation_id,
                    stage="secondary",
                    attempt=int(current.document["attempt"]),
                    cancellation=cancellation,
                )
                if secondary_probe["audio_stream_count"] < 1:
                    raise FinishedMediaRuntimeError("secondary artifact has no audio stream")
                self._log(
                    "media.finish.input_probed",
                    operation_id,
                    "observed",
                    {
                        "stage": "secondary",
                        "audio_stream_count": secondary_probe["audio_stream_count"],
                        "video_stream_count": secondary_probe["video_stream_count"],
                        "duration_seconds": secondary_probe["duration_seconds"],
                        "native_process": self._process_evidence(secondary_probe_result),
                    },
                )
            else:
                secondary_probe = None
                secondary_probe_result = None
            composition_sources = None
            composition_manifests = []
            composition_probe_results = []
            if plan.composition is not None:
                composition_sources = {primary_manifest.artifact_id: {
                    "path": str(primary_path), "duration_seconds": primary_probe["duration_seconds"],
                    "probe": primary_probe,
                }}
                composition_manifests.append(primary_manifest)
                if primary_probe["audio_stream_count"] < 1:
                    raise FinishedMediaRuntimeError("composition input has no audio stream")
                for index, identity in enumerate(plan.parent_artifact_ids[1:], 1):
                    if cancellation.is_set():
                        return self._cancelled(current, "media.cancelled_during_composition_probe")
                    manifest, path = self._artifact_path(identity)
                    probe, probe_result = self._probe(ffprobe, path, operation_id=operation_id,
                        stage=f"segment-{index}", attempt=int(current.document["attempt"]), cancellation=cancellation)
                    if probe["audio_stream_count"] < 1:
                        raise FinishedMediaRuntimeError("composition input has no audio stream")
                    composition_manifests.append(manifest)
                    composition_sources[identity] = {"path": str(path), "duration_seconds": probe["duration_seconds"], "probe": probe}
                    composition_probe_results.append(probe_result)
            if cancellation.is_set():
                return self._cancelled(current, "media.cancelled_before_transcode")
            temporary_estimate = max(
                FINISHED_MEDIA_TEMPORARY_HEADROOM_BYTES,
                sum(
                    item.size_bytes
                    for item in (composition_manifests or (primary_manifest, secondary_manifest))
                    if item is not None
                )
                * 8,
            )
            if plan.composition is not None:
                from .audio_composition import composition_duration
                expected_duration = composition_duration(plan.composition, composition_sources)
                temporary_estimate = max(temporary_estimate, int(expected_duration *
                    (plan.output["sample_rate_hz"] or 48000) * (plan.output["channels"] or 2) * 4 * 1.1))
            if plan.mode in {"measure_loudness", "extract_frame"}:
                temporary_estimate = FINISHED_MEDIA_TEMPORARY_HEADROOM_BYTES
            if shutil.disk_usage(self.artifact_store.temporary_root).free < (
                temporary_estimate + FINISHED_MEDIA_TEMPORARY_HEADROOM_BYTES
            ):
                return self._failed(
                    current,
                    "media.temporary_space_insufficient",
                    "Managed temporary space changed after analysis and is insufficient",
                )
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".media-output-",
                suffix=f".{plan.output['container']}",
                dir=self.artifact_store.temporary_root,
            )
            os.close(descriptor)
            output_path = Path(temporary_name)
            output_path.unlink()
            arguments = compile_finished_media_arguments(
                plan,
                ffmpeg_executable=str(ffmpeg),
                input_path=str(primary_path),
                secondary_audio_path=None if secondary_path is None else str(secondary_path),
                output_path=str(output_path),
                input_duration_seconds=primary_probe["duration_seconds"],
                input_has_audio=primary_probe["audio_stream_count"] > 0,
                input_has_video=primary_probe["video_stream_count"] > 0,
                composition_sources=composition_sources,
            )
            current = self._transition(
                current,
                state="running",
                phase="progress",
                progress=0.35,
                phase_updates=(
                    ("start", "completed", None),
                    ("progress", "in_progress", None),
                ),
                action="started",
            )
            if 'target_lufs' in plan.audio:
                from .finished_media_loudness import normalization_arguments, read_normalization_statistics
                from .finished_media_loudness import multitrack_normalization_arguments
                track_count = primary_probe['audio_stream_count'] if plan.mode == 'video_finish' else 1
                if not track_count:
                    raise FinishedMediaRuntimeError('Loudness normalization requires an audio stream')
                # Probe normalization already bounds the complete input at 256
                # streams. Every track shares the original execution deadline;
                # it never receives a fresh timeout or parent permission.
                normalization_profiles = []
                encoder_headroom = 0.5 if plan.output['audio_codec'] == 'aac' else 0.0
                for audio_index in range(track_count):
                    statistics = None
                    offset = 0.0
                    passes = 0
                    for pass_index in range(2):
                        stage = f'loudness-calibration-{pass_index}'
                        if audio_index:
                            stage += f'-track-{audio_index}'
                        calibration = self.process_runner.run(
                            self._resource_request(plan, operation_id=operation_id,
                                stage=stage, attempt=int(current.document['attempt']), probe=False),
                            normalization_arguments(arguments, statistics, offset=offset, null_output=True,
                                encoder_headroom_db=encoder_headroom,
                                audio_stream_index=audio_index if track_count > 1 else None),
                            cwd=self.artifact_store.temporary_root,
                            timeout_seconds=self._normalization_remaining(plan, cancellation), cancellation=cancellation)
                        normalization_processes.append(calibration)
                        passes += 1
                        self._log('media.finish.loudness_calibrated', operation_id, calibration.status,
                            {'pass': pass_index + 1, 'audio_stream_index': audio_index,
                             'native_process': self._process_evidence(calibration)})
                        if calibration.status != 'completed':
                            raise FinishedMediaRuntimeError('Native loudness calibration ' + calibration.status)
                        observed_statistics = read_normalization_statistics(calibration.log_path)
                        if observed_statistics is None:
                            break
                        if statistics is None:
                            statistics = observed_statistics
                        offset = max(-99.0, min(99.0, offset + observed_statistics['target_offset']))
                    normalization_profiles.append(dict(statistics=statistics, offset=offset, passes=passes))
                if track_count > 1:
                    arguments = multitrack_normalization_arguments(arguments, normalization_profiles,
                        encoder_headroom_db=encoder_headroom)
                else:
                    arguments = normalization_arguments(arguments, statistics, offset=offset, encoder_headroom_db=encoder_headroom)
            process_result = self.process_runner.run(
                self._resource_request(
                    plan,
                    operation_id=operation_id,
                    stage="transcode",
                    attempt=int(current.document["attempt"]),
                    probe=False,
                ),
                arguments,
                cwd=self.artifact_store.temporary_root,
                timeout_seconds=(self._normalization_remaining(plan, cancellation)
                    if 'target_lufs' in plan.audio else float(plan.execution["timeout_seconds"])),
                cancellation=cancellation,
                environment_overrides={
                    "OMP_NUM_THREADS": str(plan.execution["threads"]),
                    "OPENBLAS_NUM_THREADS": str(plan.execution["threads"]),
                    "MKL_NUM_THREADS": str(plan.execution["threads"]),
                },
            )
            self._log(
                "media.finish.native_completed",
                operation_id,
                process_result.status,
                {"native_process": self._process_evidence(process_result)},
            )
            if process_result.status == "cancelled":
                try:
                    output_path.unlink()
                except FileNotFoundError:
                    pass
                output_path = None
                return self._cancelled(current, "media.ffmpeg_cancelled")
            if process_result.status != "completed":
                code = {
                    "timeout": "media.ffmpeg_timeout",
                    "output_limit": "media.ffmpeg_log_limit",
                    "failed": "media.ffmpeg_failed",
                }.get(process_result.status, "media.ffmpeg_failed")
                try:
                    output_path.unlink()
                except FileNotFoundError:
                    pass
                output_path = None
                return self._failed(
                    current,
                    code,
                    "The bounded FFmpeg process did not complete successfully",
                    process_result=process_result,
                )
            measurement = None
            if plan.mode == "measure_loudness":
                from .media_inspection import read_loudness_summary
                measurement = read_loudness_summary(process_result.log_path)
                source_duration = primary_probe["duration_seconds"]
                measured_duration = None if source_duration is None else max(0, source_duration - plan.trim.get("start_seconds", 0))
                if measured_duration is not None and "duration_seconds" in plan.trim:
                    measured_duration = min(measured_duration, plan.trim["duration_seconds"])
                measurement.update(input_artifact_id=primary_manifest.artifact_id, trim=dict(plan.trim),
                                   source_duration_seconds=source_duration, measured_duration_seconds=measured_duration)
                output_path.write_text(json.dumps(measurement, allow_nan=False, sort_keys=True) + "\n", encoding="utf-8")
            if output_path is None or not output_path.is_file() or output_path.stat().st_size < 1:
                if output_path is not None:
                    try:
                        output_path.unlink()
                    except FileNotFoundError:
                        pass
                    output_path = None
                return self._failed(
                    current,
                    "media.output_missing",
                    "FFmpeg completed without a nonempty managed output",
                    process_result=process_result,
                )
            current = self._transition(
                self.operation_store.load(operation_id),
                state="verifying",
                phase="verify",
                progress=0.8,
                phase_updates=(("progress", "completed", None), ("verify", "in_progress", None)),
                action="verifying",
            )
            if measurement is not None:
                output_probe = None
                output_probe_result = None
                validation = {"valid": True, "blockers": [], "warnings": [],
                              "technical_validation": "ebur128_summary_verified", "perceptual_review": "not_run",
                              "measurement": measurement}
            else:
                output_probe, output_probe_result = self._probe(
                    ffprobe,
                    output_path,
                    operation_id=operation_id,
                    stage="output",
                    attempt=int(current.document["attempt"]),
                    cancellation=cancellation,
                )
                validation = self._validate_output(plan, output_probe)
                from .media_probe_facts import media_probe_facts
                validation["output_facts"] = media_probe_facts(output_probe)  # Source238
                if 'target_lufs' in plan.audio:
                    from .finished_media_loudness import normalization_validation
                    from .media_inspection import compile_inspection, read_loudness_summary
                    inspection = FinishedMediaPlan.from_dict(dict(schema_version=1, mode='measure_loudness',
                        input_artifact_id=plan.input_artifact_id, secondary_audio_artifact_id=None,
                        trim={}, audio={}, video={}, output={'container': 'json'}, execution=dict(plan.execution)))
                    if output_probe['audio_stream_count'] != len(normalization_profiles):
                        raise FinishedMediaRuntimeError('Normalized audio stream count changed')
                    track_verdicts = []
                    for audio_index, profile in enumerate(normalization_profiles):
                        inspection_arguments = list(compile_inspection(inspection, str(ffmpeg), str(output_path), '-',
                            output_probe['duration_seconds'], True, False))
                        inspection_arguments[inspection_arguments.index('-map') + 1] = f'0:a:{audio_index}'
                        stage = 'verify-loudness' if not audio_index else f'verify-loudness-track-{audio_index}'
                        measured = self.process_runner.run(
                            self._resource_request(plan, operation_id=operation_id, stage=stage,
                                attempt=int(current.document['attempt']), probe=False),
                            tuple(inspection_arguments), cwd=self.artifact_store.temporary_root,
                            timeout_seconds=self._normalization_remaining(plan, cancellation), cancellation=cancellation)
                        normalization_processes.append(measured)
                        if measured.status != 'completed':
                            raise FinishedMediaRuntimeError('Encoded loudness verification ' + measured.status)
                        observed = read_loudness_summary(measured.log_path)
                        observed['audio_stream_index'] = audio_index
                        verdict = normalization_validation(plan.audio, observed, profile['passes'])
                        verdict['encoder_headroom_db'] = encoder_headroom
                        track_verdicts.append(verdict)
                    validation['loudness_normalization'] = dict(track_verdicts[0])
                    if len(track_verdicts) > 1:
                        combined = validation['loudness_normalization']
                        combined.pop('encoded_output_measurement')
                        combined['audio_stream_count'] = len(track_verdicts)
                        combined['tracks'] = [dict(verdict, audio_stream_index=index)
                                              for index, verdict in enumerate(track_verdicts)]
                        combined['calibration_passes'] = sum(verdict['calibration_passes'] for verdict in track_verdicts)
                        for field in ('integrated_target_met', 'true_peak_target_met', 'all_targets_met'):
                            combined[field] = all(verdict[field] for verdict in track_verdicts)
                    if not validation['loudness_normalization']['integrated_target_met']:
                        validation['warnings'].append('media.integrated_loudness_target_not_met')
                    if not validation['loudness_normalization']['true_peak_target_met']:
                        validation['warnings'].append('media.true_peak_target_not_met')
            if plan.composition is not None:
                observed_duration = output_probe["duration_seconds"]
                validation["expected_duration_seconds"] = expected_duration
                if observed_duration is None or abs(observed_duration - expected_duration) > 0.25:
                    validation["valid"] = False
                    validation["blockers"].append("media.composition_duration_mismatch")
            self._log(
                "media.finish.output_probed",
                operation_id,
                "verified" if validation["valid"] else "failed",
                {
                    "validation": validation,
                    "audio_stream_count": None if output_probe is None else output_probe["audio_stream_count"],
                    "video_stream_count": None if output_probe is None else output_probe["video_stream_count"],
                    "native_process": None if output_probe_result is None else self._process_evidence(output_probe_result),
                },
            )
            if not validation["valid"]:
                output_path.unlink()
                output_path = None
                return self._failed(
                    current,
                    "media.output_validation_failed",
                    "Finished output failed technical validation",
                    process_result=process_result,
                    details={"blockers": validation["blockers"]},
                )
            availability = self.availability()
            output_manifest, binary_reused = self._persist_output(
                output_path,
                cancellation=cancellation,
                media_type=_output_media_type(
                    plan.output["container"],
                    has_video=output_probe is not None and output_probe["video_stream_count"] > 0,
                ),
                producer="agent-rocko-media-finish",
                operation_id=operation_id,
                job_id=str(current.document["job_id"]),
                parent_artifact_ids=plan.parent_artifact_ids,
                provenance={
                    "service": FINISHED_MEDIA_SOURCE_AUTHORITY,
                    "plan_sha256": plan.plan_sha256,
                    "mode": plan.mode,
                    "ffmpeg_sha256": availability["ffmpeg"]["sha256"],
                    "ffprobe_sha256": availability["ffprobe"]["sha256"],
                    "native_process_command_sha256": process_result.command_sha256,
                },
                metadata={
                    "technical_validation": validation["technical_validation"],
                    **({"measurement": measurement} if measurement is not None else {}),
                    **({'loudness_normalization': validation['loudness_normalization']}
                       if 'loudness_normalization' in validation else {}),
                    "perceptual_review": "not_run",
                    "container": plan.output["container"],
                    **({"display_name": plan.composition["title"]} if plan.composition is not None else {}),
                },
            )
            processing_receipt = self._processing_receipt(
                plan=plan,
                primary_manifest=primary_manifest,
                secondary_manifest=secondary_manifest,
                output_manifest=output_manifest,
                primary_probe=primary_probe,
                secondary_probe=secondary_probe,
                output_probe=output_probe,
                process_result=process_result,
                probe_results=tuple(
                    item
                    for item in (
                        primary_probe_result,
                        secondary_probe_result,
                        *composition_probe_results,
                        output_probe_result,
                    )
                    if item is not None
                ),
                validation=validation,
            )
            if binary_reused:
                processing_receipt["binary_content_reused"] = True
            if normalization_processes:
                processing_receipt['normalization_processes'] = [self._process_evidence(item) for item in normalization_processes]
            if composition_sources is not None:
                processing_receipt["inputs"] = [manifest.as_dict() for manifest in composition_manifests]
                processing_receipt["composition_probes"] = {identity: source["probe"] for identity, source in composition_sources.items()}
            receipt_manifest = self.artifact_store.put_bytes(
                json.dumps(
                    processing_receipt,
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8"),
                media_type="application/vnd.agent-rocko.media-processing+json",
                producer="agent-rocko-media-finish",
                operation_id=operation_id,
                job_id=str(current.document["job_id"]),
                parent_artifact_ids=(*plan.parent_artifact_ids, output_manifest.artifact_id),
                provenance={
                    "service": FINISHED_MEDIA_SOURCE_AUTHORITY,
                    "plan_sha256": plan.plan_sha256,
                    "document_kind": "processing_manifest",
                },
                metadata={"human_readable": True, "technical_validation": "complete"},
            )
            output_path.unlink()
            output_path = None
            for index, (manifest, purpose) in enumerate(
                ((output_manifest, "media.output"), (receipt_manifest, "media.processing_manifest"))
            ):
                reference_id = "media-ref-" + hashlib.sha256(
                    f"{operation_id}\0{manifest.artifact_id}\0{index}".encode("utf-8")
                ).hexdigest()[:32]
                self.artifact_store.add_reference(
                    ProductArtifactReference(
                        reference_id=reference_id,
                        artifact_id=manifest.artifact_id,
                        owner_kind="operation",
                        owner_id=operation_id,
                        purpose=purpose,
                        created_at_ns=current.created_at_ns,
                        retain_until_ns=None,
                    )
                )
            self._log(
                "media.finish.artifacts_persisted",
                operation_id,
                "persisted",
                {
                    "output_artifact_id": output_manifest.artifact_id,
                    "output_size_bytes": output_manifest.size_bytes,
                    "processing_manifest_artifact_id": receipt_manifest.artifact_id,
                    "processing_manifest_size_bytes": receipt_manifest.size_bytes,
                },
            )
            with self._lock:
                latest = self.operation_store.load(operation_id)
                latest_document, _lf, _ll = _validate_finished_media_document(latest)
                if latest_document["state"] in _TERMINAL_STATES:
                    return self._project_snapshot(latest)
                if latest_document["state"] == "cancel_requested" or cancellation.is_set():
                    return self._cancelled(
                        latest,
                        "media.request_cancelled",
                        artifact_ids=[output_manifest.artifact_id, receipt_manifest.artifact_id],
                    )
                return self._completed(
                    latest,
                    output_manifest,
                    receipt_manifest,
                    validation,
                    process_result,
                )
        except (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError) as exc:
            try:
                self._log_exception(operation_id, exc, started)
            except Exception:
                pass
            raise
        except Exception as exc:
            try:
                current = self.operation_store.load(operation_id)
                current_document, _failure, _lifecycle = (
                    _validate_finished_media_document(current)
                )
                if current_document["state"] not in _TERMINAL_STATES:
                    if output_path is not None:
                        try:
                            output_path.unlink()
                        except FileNotFoundError:
                            pass
                        output_path = None
                    if cancellation.is_set():
                        return self._cancelled(current, "media.request_cancelled")
                    return self._failed(
                        current,
                        "media.execution_failed",
                        str(exc)[:2048] or type(exc).__name__,
                        process_result=process_result,
                    )
            finally:
                self._log_exception(operation_id, exc, started)
            raise
        finally:
            with self._lock:
                try:
                    if output_path is not None:
                        try:
                            output_path.unlink()
                        except FileNotFoundError:
                            pass
                        except OSError as exc:
                            self._record_temporary_cleanup_failure(operation_id, output_path, exc)
                            raise
                finally:
                    # The synchronous owner has exited even if cleanup or its
                    # receipt failed. No native lease is released here.
                    self._active.pop(operation_id, None)

    def _record_temporary_cleanup_failure(
        self, operation_id: str, output_path: Path, error: OSError,
    ) -> None:
        current = self.operation_store.load(operation_id)
        document, _failure, _lifecycle = _validate_finished_media_document(current)
        updated = _clone(document)
        observed = _now_after(current.updated_at_ns)
        updated["state"] = "indeterminate"
        updated["phase"] = "cleanup"
        updated["cleanup_truth"] = "unknown"
        updated["failure"] = {
            "code": "media.temporary_cleanup_failed",
            "message": "Temporary media output could not be removed: " + type(error).__name__,
            "retryable": True,
            "truth_state": "known",
        }
        receipt = dict(document["final_receipt"] or {})
        receipt.update(temporary_output_removed=False, temporary_output_name=output_path.name)
        updated["final_receipt"] = receipt
        _set_phase(updated, "cleanup", "failed", observed, "media.temporary_cleanup_failed")
        self.operation_store.save(
            operation_id, updated, expected_revision=current.revision,
            command_id=f"media-cleanup-failed-{operation_id}-{current.revision}",
            changed_at_ns=observed,
        )

    def _recover_temporary_cleanup(self, current: JobDocumentSnapshot) -> ProductOperationSnapshot:
        document, _failure, _lifecycle = _validate_finished_media_document(current)
        receipt = dict(document["final_receipt"] or {})
        name = receipt.get("temporary_output_name")
        suffix = "." + FinishedMediaPlan.from_dict(document["plan"]).output["container"]
        if (not isinstance(name, str) or not 1 <= len(name) <= 256
                or not name.startswith(".media-output-") or not name.endswith(suffix)
                or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for c in name)):
            raise FinishedMediaRuntimeError("stored temporary media output name is invalid")
        path = self.artifact_store.temporary_root / name
        try:
            attributes = path.lstat()
            if (not stat.S_ISREG(attributes.st_mode) or path.is_symlink()
                    or getattr(attributes, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
                raise FinishedMediaRuntimeError("temporary media cleanup requires a regular owned file")
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            # A repeated refusal is not progress and must not grow history.
            return self._project_snapshot(current)
        updated = _clone(document)
        observed = _now_after(current.updated_at_ns)
        updated["state"] = "failed"
        updated["cleanup_truth"] = "known"
        receipt["temporary_output_removed"] = True
        receipt.pop("temporary_output_name", None)
        updated["final_receipt"] = receipt
        updated["failure"]["retryable"] = False
        updated["failure"]["message"] = "Temporary output removed. Media completion was not confirmed; no render was rerun."
        _set_phase(updated, "cleanup", "completed", observed)
        saved = self.operation_store.save(
            current.document_id, updated, expected_revision=current.revision,
            command_id=f"media-cleanup-recovered-{current.document_id}-{current.revision}",
            changed_at_ns=observed,
        )
        return self._project_snapshot(saved)

    @staticmethod
    def _normalization_remaining(plan, cancellation):
        if cancellation.is_set():
            raise FinishedMediaRuntimeError('Native loudness execution cancelled or deadline expired')
        remaining = min(float(plan.execution['timeout_seconds']),
                        (cancellation.deadline_monotonic_ns - time.monotonic_ns()) / 10**9)
        if remaining < 0.1:  # The native process runner refuses shorter limits.
            raise FinishedMediaRuntimeError('Native loudness execution cancelled or deadline expired')
        return remaining

    def _persist_output(self, output_path, *, cancellation, **metadata):
        # Equal bytes can come from different inputs/operations. Keep the first
        # immutable manifest; the current processing receipt records this run.
        try:
            return self.artifact_store.put_file(
                output_path, cancel_check=cancellation.is_set, **metadata), False
        except ProductArtifactConflict as conflict:
            if str(conflict) != "content already exists with different immutable metadata":
                raise
            before = output_path.lstat()
            if not stat.S_ISREG(before.st_mode):
                raise FinishedMediaRuntimeError("native output is not a regular file") from conflict
            digest = hashlib.sha256()
            with output_path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    if cancellation.is_set():
                        raise FinishedMediaRuntimeError("native output reuse was cancelled") from conflict
                    digest.update(chunk)
            after = output_path.lstat()
            if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise FinishedMediaRuntimeError("native output changed during reuse") from conflict
            existing = self.artifact_store.verify(
                "sha256:" + digest.hexdigest(), cancel_check=cancellation.is_set)
            if existing.size_bytes != before.st_size or existing.media_type != metadata["media_type"]:
                raise conflict
            return existing, True

    def _artifact_path(self, artifact_id: str) -> tuple[ProductArtifactManifest, Path]:
        manifest = self.artifact_store.verify(artifact_id)
        path = (self.artifact_store.root / manifest.relative_path).resolve(strict=True)
        if not path.is_relative_to(self.artifact_store.root.resolve(strict=True)):
            raise FinishedMediaRuntimeError("artifact path escaped the managed store")
        return manifest, path

    def _resource_vector(self, plan: FinishedMediaPlan, *, probe: bool = False) -> ResourceVector:
        if probe:
            return ResourceVector(250, 64 * 1024**2, 1, 4 * 1024**2, 1, {})
        threads = int(plan.execution["threads"])
        return ResourceVector(
            threads * 1_000,
            (256 + (threads - 1) * 32 + (512 if plan.mode == "extract_frame" else 0) + (16 * len(plan.composition["segments"]) if plan.composition else 0)) * 1024**2,
            1,
            16 * 1024**2,
            16 * 1024**2,
            {},
        )

    def _resource_request(
        self,
        plan: FinishedMediaPlan,
        *,
        operation_id: str,
        stage: str,
        attempt: int,
        probe: bool,
    ) -> GlobalResourceRequest:
        timeout_seconds = 60 if probe else int(plan.execution["timeout_seconds"])
        return GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            f"resource/media/{operation_id}/{stage}/{attempt}",
            operation_id,
            f"media/{operation_id}/{stage}/{attempt}",
            "vme",
            self.owner_instance_id,
            AdmissionClass("batch"),
            self._resource_vector(plan, probe=probe),
            _now_after(),
            (timeout_seconds + 5) * 1_000_000_000,
            400,
            True,
        )

    def _probe(
        self,
        executable: Path,
        path: Path,
        *,
        operation_id: str,
        stage: str,
        attempt: int,
        cancellation: _CombinedCancellation,
    ) -> tuple[dict[str, Any], ResourceGovernedNativeProcessResult]:
        if self.process_runner is None:
            raise FinishedMediaRuntimeError("finished-media process runner is unavailable")
        plan = FinishedMediaPlan.from_dict(
            self.operation_store.load(operation_id).document["plan"]
        )
        result = self.process_runner.run(
            self._resource_request(
                plan,
                operation_id=operation_id,
                stage=f"probe-{stage}",
                attempt=attempt,
                probe=True,
            ),
            (
                str(executable),
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ),
            cwd=self.artifact_store.temporary_root,
            timeout_seconds=60,
            cancellation=cancellation,
        )
        if result.status != "completed":
            raise FinishedMediaRuntimeError(f"ffprobe {stage} inspection {result.status}")
        return _normalize_probe(
            read_bounded_json(result.log_path, max_bytes=MAX_FFPROBE_JSON_BYTES)
        ), result

    @staticmethod
    def _validate_output(plan: FinishedMediaPlan, probe: Mapping[str, Any]) -> dict[str, Any]:
        blockers = []
        if plan.mode in {"audio_finish", "extract_audio", "audio_compose"} and probe["audio_stream_count"] < 1:
            blockers.append("media.expected_audio_missing")
        if plan.mode in {"video_finish", "replace_audio", "add_audio", "extract_frame"} and probe["video_stream_count"] < 1:
            blockers.append("media.expected_video_missing")
        if plan.mode == "replace_audio" and probe["audio_stream_count"] != 1:
            blockers.append("media.replacement_audio_count_invalid")
        if plan.mode == "add_audio" and probe["audio_stream_count"] < 2:
            blockers.append("media.added_audio_track_missing")
        if plan.mode in {"extract_audio", "audio_compose"} and probe["video_stream_count"]:
            blockers.append("media.extracted_output_contains_video")
        if not probe["streams"] or not probe["size_bytes"]:
            blockers.append("media.output_not_decodable")
        durations = [
            item["duration_seconds"]
            for item in probe["streams"]
            if item["codec_type"] in {"audio", "video"} and item["duration_seconds"] is not None
        ]
        sync_delta = max(durations) - min(durations) if len(durations) > 1 else None
        warnings = []
        if sync_delta is not None and sync_delta > 0.25:
            warnings.append("media.audio_video_duration_delta_over_250ms")
        return {
            "valid": not blockers,
            "blockers": blockers,
            "warnings": warnings,
            "audio_video_duration_delta_seconds": sync_delta,
            "technical_validation": "ffprobe_verified" if not blockers else "failed",
            "perceptual_review": "not_run",
        }

    @staticmethod
    def _process_evidence(result: ResourceGovernedNativeProcessResult) -> dict[str, Any]:
        return {
            "status": result.status,
            "command_sha256": result.command_sha256,
            "returncode": result.returncode,
            "started_at_ns": result.started_at_ns,
            "completed_at_ns": result.completed_at_ns,
            "duration_ms": max(0, (result.completed_at_ns - result.started_at_ns) / 1_000_000),
            "log_bytes": result.log_bytes,
            "log_sha256": result.log_sha256,
            "log_truncated": result.log_truncated,
            "resource_lease_id": result.receipt.lease_id,
            "resource_fencing_token": result.receipt.fencing_token,
        }

    def _processing_receipt(
        self,
        *,
        plan: FinishedMediaPlan,
        primary_manifest: ProductArtifactManifest,
        secondary_manifest: ProductArtifactManifest | None,
        output_manifest: ProductArtifactManifest,
        primary_probe: Mapping[str, Any],
        secondary_probe: Mapping[str, Any] | None,
        output_probe: Mapping[str, Any] | None,
        process_result: ResourceGovernedNativeProcessResult,
        probe_results: tuple[ResourceGovernedNativeProcessResult, ...],
        validation: Mapping[str, Any],
    ) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "service": FINISHED_MEDIA_SOURCE_AUTHORITY,
            "plan": plan.as_dict(),
            "plan_sha256": plan.plan_sha256,
            "inputs": [
                item.as_dict()
                for item in (primary_manifest, secondary_manifest)
                if item is not None
            ],
            "output": output_manifest.as_dict(),
            "input_probe": primary_probe,
            "secondary_probe": secondary_probe,
            "output_probe": output_probe,
            "transcode_process": self._process_evidence(process_result),
            "probe_processes": [self._process_evidence(item) for item in probe_results],
            "validation": dict(validation),
            "native_cpu_first": True,
            "gpu_used": False,
            "generative_transformation": False,
        }

    def _transition(
        self,
        current: JobDocumentSnapshot,
        *,
        state: str,
        phase: str,
        progress: float,
        phase_updates: tuple[tuple[str, str, str | None], ...],
        action: str,
    ) -> JobDocumentSnapshot:
        document, _failure, _lifecycle = _validate_finished_media_document(current)
        updated = _clone(document)
        observed = _now_after(current.updated_at_ns)
        updated["state"] = state
        updated["phase"] = phase
        updated["progress_truth"] = "known"
        updated["progress_fraction"] = progress
        for target, target_state, reason in phase_updates:
            _set_phase(updated, target, target_state, observed, reason)
        return self.operation_store.save(
            current.document_id,
            updated,
            expected_revision=current.revision,
            command_id=f"media-{action}-{current.document_id}-{current.revision}",
            changed_at_ns=observed,
        )

    def _completed(
        self,
        current: JobDocumentSnapshot,
        output: ProductArtifactManifest,
        processing_manifest: ProductArtifactManifest,
        validation: Mapping[str, Any],
        process_result: ResourceGovernedNativeProcessResult,
    ) -> ProductOperationSnapshot:
        document, _failure, _lifecycle = _validate_finished_media_document(current)
        updated = _clone(document)
        observed = _now_after(current.updated_at_ns)
        updated["state"] = "completed"
        updated["phase"] = "complete"
        updated["progress_truth"] = "known"
        updated["progress_fraction"] = 1.0
        updated["cleanup_truth"] = "known"
        updated["artifact_ids"] = [output.artifact_id, processing_manifest.artifact_id]
        updated["final_receipt"] = {
            "output_artifact_id": output.artifact_id,
            "processing_manifest_artifact_id": processing_manifest.artifact_id,
            "technical_validation": validation["technical_validation"],
            **({'loudness_normalization': validation['loudness_normalization']}
               if 'loudness_normalization' in validation else {}),
            **({"measurement": validation["measurement"]} if "measurement" in validation else {}),
            "perceptual_review": validation["perceptual_review"],
            **({"output_facts": validation["output_facts"]} if validation.get("output_facts") else {}),
            "warnings": validation["warnings"],
            "native_process": self._process_evidence(process_result),
            "temporary_output_removed": True,
            "resource_released": True,
        }
        for phase in ("verify", "persist", "complete", "cleanup"):
            _set_phase(updated, phase, "completed", observed)
        _set_phase(updated, "review", "not_applicable", observed, "perceptual_review_not_run")
        saved = self.operation_store.save(
            current.document_id,
            updated,
            expected_revision=current.revision,
            command_id=f"media-completed-{current.document_id}-{current.revision}",
            changed_at_ns=observed,
        )
        self._log(
            "media.finish.completed",
            current.document_id,
            "completed",
            {
                "output_artifact_id": output.artifact_id,
                "processing_manifest_artifact_id": processing_manifest.artifact_id,
                "output_size_bytes": output.size_bytes,
                "duration_ms": max(0, (process_result.completed_at_ns - process_result.started_at_ns) / 1_000_000),
            },
        )
        return self._project_snapshot(saved)

    def _failed(
        self,
        current: JobDocumentSnapshot,
        code: str,
        message: str,
        *,
        process_result: ResourceGovernedNativeProcessResult | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> ProductOperationSnapshot:
        document, _failure, _lifecycle = _validate_finished_media_document(current)
        updated = _clone(document)
        observed = _now_after(current.updated_at_ns)
        updated["state"] = "failed"
        updated["phase"] = "fail"
        updated["progress_truth"] = "unknown"
        updated["progress_fraction"] = None
        updated["cleanup_truth"] = "known"
        updated["failure"] = {
            "code": code,
            "message": message[:2048],
            "retryable": code in {"media.ffmpeg_timeout", "media.execution_failed"},
            "truth_state": "known",
        }
        updated["final_receipt"] = {
            "technical_validation": "failed",
            "perceptual_review": "not_run",
            "temporary_output_removed": True,
            "resource_released": process_result is not None,
            "native_process": None if process_result is None else self._process_evidence(process_result),
            "details": dict(details or {}),
        }
        _set_phase(updated, "fail", "completed", observed, code)
        _set_phase(updated, "cleanup", "completed", observed)
        saved = self.operation_store.save(
            current.document_id,
            updated,
            expected_revision=current.revision,
            command_id=f"media-failed-{current.document_id}-{current.revision}",
            changed_at_ns=observed,
        )
        self._log("media.finish.failed", current.document_id, "failed", {"code": code})
        return self._project_snapshot(saved)

    def _cancelled(
        self,
        current: JobDocumentSnapshot,
        code: str,
        *,
        artifact_ids: list[str] | None = None,
    ) -> ProductOperationSnapshot:
        current = self.operation_store.load(current.document_id)
        document, _failure, _lifecycle = _validate_finished_media_document(current)
        updated = _clone(document)
        observed = _now_after(current.updated_at_ns)
        updated["state"] = "cancelled"
        updated["phase"] = "cancel"
        updated["progress_truth"] = "unknown"
        updated["progress_fraction"] = None
        updated["cancellation_truth"] = "known"
        updated["cleanup_truth"] = "known"
        updated["failure"] = None
        if artifact_ids is not None:
            updated["artifact_ids"] = list(artifact_ids)
        updated["final_receipt"] = {
            "technical_validation": "not_run",
            "perceptual_review": "not_run",
            "temporary_output_removed": True,
            "resource_released": True,
            "reason_code": code,
        }
        _set_phase(updated, "cancel", "completed", observed, code)
        _set_phase(updated, "cleanup", "completed", observed)
        saved = self.operation_store.save(
            current.document_id,
            updated,
            expected_revision=current.revision,
            command_id=f"media-cancelled-{current.document_id}-{current.revision}",
            changed_at_ns=observed,
        )
        self._log("media.finish.cancelled", current.document_id, "cancelled", {"code": code})
        return self._project_snapshot(saved)

    def _log(
        self,
        event_type: str,
        operation_id: str,
        outcome: str,
        details: Mapping[str, Any],
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="ERROR" if outcome == "failed" else "INFO",
            event_type=event_type,
            component="media.finish",
            message=f"Finished-media operation {outcome}.",
            correlation={"operation_id": operation_id},
            details=details,
            outcome=outcome,
            durable=outcome in _TERMINAL_STATES,
        )

    def _log_exception(self, operation_id: str, error: BaseException, started: int) -> None:
        if self.operation_log is None:
            return
        self.operation_log.exception(
            event_type="media.finish.exception",
            component="media.finish",
            message="Finished-media execution raised an exception.",
            error=error,
            correlation={"operation_id": operation_id},
            duration_ms=max(0, (time.monotonic_ns() - started) / 1_000_000),
        )


__all__ = [
    "FINISHED_MEDIA_TEMPORARY_HEADROOM_BYTES",
    "FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA",
    "FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION",
    "FINISHED_MEDIA_SOURCE_AUTHORITY",
    "FinishedMediaConflict",
    "FinishedMediaOperationSource",
    "FinishedMediaRuntime",
    "FinishedMediaRuntimeError",
]
