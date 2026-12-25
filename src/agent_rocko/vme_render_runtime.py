"""Durable AR-owned execution of compiled VME projects.

Remote callers select a persisted project and immutable operation identity.
They never supply paths, FFmpeg arguments, filter expressions, or executables.
Every probe and render is an H2-governed, contained native process; completed
outputs and processing receipts cross back into the product through CAS.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from typing import Any

from .bounded_json import read_bounded_json
from .model_provider import CancellationSignal
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from .job_document_operation_projection import (
    JobDocumentOperationProfile,
    JobDocumentOperationSource,
    restore_job_document_operation_sources,
)
from .job_document_store import (
    MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
    DurableJobDocumentStore,
    JobDocumentConflict,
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
from .product_operation_contracts import (
    ProductEventPage,
    ProductOperationProjectionDirectory,
    normalize_product_idempotency_key,
)
from .product_operation_identity import ProductOperationIdentityConflict
from .resource_contracts import AdmissionClass, ResourceVector
from .resource_governed_native_process import (
    MAX_VME_NATIVE_PROCESS_ARGUMENTS,
    NativeProcessAdmissionRejected,
    ResourceGovernedNativeProcessResult,
    ResourceGovernedNativeProcessRunner,
)
from .vme_beat_artifacts import load_vme_beat_attachments
from .vme_tts_sidecars import collect_vme_tts_sidecars, validate_vme_tts_sidecar_manifest
from .vme_video_encoders import VideoEncoding, ENCODER_FAMILIES, encoding_controls, select_encoding
from .gpu_inventory import observe_nvidia_devices
from .vme_ffmpeg_compiler import (
    VmeMediaProbe,
    VmeSourceDurationError,
    compile_vme_ffmpeg_plan,
    referenced_vme_media_ids,
    vme_ffmpeg_compiler_capabilities,
)


VME_RENDER_OPERATION_SCHEMA = "creator.vme-render.operation"
VME_RENDER_OPERATION_SCHEMA_VERSION = 1
VME_RENDER_OPERATION_PROFILE = JobDocumentOperationProfile(
    document_schema=VME_RENDER_OPERATION_SCHEMA,
    document_schema_version=VME_RENDER_OPERATION_SCHEMA_VERSION,
    document_id_prefix="vme-render:",
    source_authority="vme.render",
    mode="job",
)
VME_RENDER_TEMPORARY_HEADROOM_BYTES = 256 * 1024 * 1024
MAX_VME_RENDER_PROBE_BYTES = 4 * 1024 * 1024
MAX_VME_RENDER_TIMEOUT_SECONDS = 86_400
VME_RENDER_WORKER_COUNT = 1
VME_RENDER_QUEUE_CAPACITY = 3
VME_RENDER_ADMITTED_CAPACITY = VME_RENDER_WORKER_COUNT + VME_RENDER_QUEUE_CAPACITY
VME_RENDER_SHUTDOWN_TIMEOUT_SECONDS = 15.0
_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")
_TERMINAL_STATES = frozenset({"completed", "failed", "cancelled"})


def _input_reference_id(operation_id: str, artifact_id: str, *, legacy: bool = False) -> str:
    """Separate component holds from earlier operation holds and from render outputs."""
    prefix = "vme-render-input:" if legacy else "vme-render-input:component:"
    return prefix + hashlib.sha256(
        f"{operation_id}\0{artifact_id}".encode("utf-8")
    ).hexdigest()[:32]


class VmeRenderRuntimeError(RuntimeError):
    """Base failure for the VME project render authority."""


class VmeRenderInputMissing(VmeRenderRuntimeError):
    """An input disappeared before the render could hold it."""


class VmeRenderConflict(VmeRenderRuntimeError):
    """An immutable input, operation, or recovery fence conflicted."""


class VmeRenderCapacity(VmeRenderRuntimeError):
    """The fixed in-process VME render admission bound is full."""


class _UnsupportedRenderPhase(VmeRenderRuntimeError):
    """A saved render is in an execution phase this code does not know (restart only)."""


def _identifier(value: Any, field: str, *, maximum: int = 256) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-"
            for character in value
        )
    ):
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _canonical_bytes(value: Any) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("VME render input must contain finite JSON") from exc
    if not encoded or len(encoded) > 8 * 1024 * 1024:
        raise ValueError("VME render input exceeds its byte limit")
    return encoded


def _canonical_hash(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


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


def _hash_file(path: Path, *, cancel_check: Callable[[], bool] | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            if cancel_check is not None and cancel_check():
                raise ProductArtifactCancellationError("render output hashing was cancelled")
            digest.update(chunk)
    return digest.hexdigest()


def _float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not 0 <= result <= 10 * 365 * 24 * 60 * 60:
        return None
    return result


def _frame_rate(value: Any) -> float | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        result = float(Fraction(value))
    except (ValueError, ZeroDivisionError):
        return None
    return result if 0 < result <= 1_000 else None


from .media_probe_facts import media_probe_facts  # noqa: E402  (Source238)


def _normalize_probe(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise VmeRenderRuntimeError("ffprobe returned a non-object")
    raw_streams = value.get("streams")
    if not isinstance(raw_streams, list) or len(raw_streams) > 256:
        raise VmeRenderRuntimeError("ffprobe stream inventory is invalid")
    streams: list[dict[str, Any]] = []
    for raw in raw_streams:
        if not isinstance(raw, Mapping):
            raise VmeRenderRuntimeError("ffprobe stream record is invalid")
        codec_type = raw.get("codec_type")
        if codec_type not in {"audio", "video", "subtitle", "data", "attachment"}:
            continue
        row: dict[str, Any] = {
            "codec_type": codec_type,
            "codec_name": str(raw.get("codec_name") or "unknown")[:64],
            "duration_seconds": _float(raw.get("duration")),
        }
        if codec_type == "video":
            row.update(
                width=raw.get("width") if isinstance(raw.get("width"), int) else None,
                height=raw.get("height")
                if isinstance(raw.get("height"), int)
                else None,
                fps=_frame_rate(raw.get("avg_frame_rate")),
            )
        if codec_type == "audio":
            row.update(
                channels=raw.get("channels")
                if isinstance(raw.get("channels"), int)
                else None,
                sample_rate_hz=(
                    int(raw["sample_rate"])
                    if str(raw.get("sample_rate") or "").isdigit()
                    else None
                ),
            )
        streams.append(row)
    raw_format = value.get("format")
    if not isinstance(raw_format, Mapping):
        raw_format = {}
    size = (
        int(raw_format["size"]) if str(raw_format.get("size") or "").isdigit() else None
    )
    return {
        "duration_seconds": _float(raw_format.get("duration")),
        "size_bytes": size,
        "streams": streams,
        "audio_stream_count": sum(item["codec_type"] == "audio" for item in streams),
        "video_stream_count": sum(item["codec_type"] == "video" for item in streams),
    }


# Recover imports a kept output only with the evidence the normal path had when it accepted the
# encode. That path saves the encoder's result in the plan (encoding_attempts) after the encoder
# returned and before it probes the output; an encode cut short never has a "completed" last
# attempt. The normal path does not compare the output length, so the length check only refuses a
# file clearly shorter than the plan: a refusal strands the render, and encoder padding is unmeasured.
_RECOVERY_SHORTFALL_TOLERANCE_SECONDS = 0.5


def _recorded_encode_completed(descriptor: Any) -> bool:
    if not isinstance(descriptor, Mapping):
        return False
    attempts = descriptor.get("encoding_attempts")
    if not isinstance(attempts, list) or not attempts or not isinstance(attempts[-1], Mapping):
        return False
    process = attempts[-1].get("process")
    return isinstance(process, Mapping) and process.get("status") == "completed"


def _recovery_duration_refusal(
    descriptor: Mapping[str, Any], probe: Mapping[str, Any]
) -> dict[str, Any] | None:
    """The diagnostic facts when the probed output is shorter than the plan by more than
    max(0.5 s, one frame); None otherwise (also for a longer file or an unknown length)."""
    planned = descriptor.get("duration_seconds")
    measured = probe.get("duration_seconds")
    durations = [
        item["duration_seconds"] for item in probe.get("streams", ())
        if item.get("duration_seconds") is not None
    ]
    if measured is None and durations:
        measured = max(durations)
    fps = next((item["fps"] for item in probe.get("streams", ())
                if item.get("codec_type") == "video" and item.get("fps")), None)
    tolerance = max(_RECOVERY_SHORTFALL_TOLERANCE_SECONDS, 1.0 / fps if fps else 0.0)
    if (
        not isinstance(planned, (int, float)) or isinstance(planned, bool)
        or not isinstance(measured, (int, float)) or planned - measured <= tolerance
    ):
        return None
    return {
        "reason_code": "output_shorter_than_plan",
        "planned_duration_seconds": planned,
        "measured_duration_seconds": measured,
        "tolerance_seconds": tolerance,
    }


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
        return bool(
            self.local.is_set()
            or (self.request is not None and self.request.is_set())
            or (
                self.deadline_monotonic_ns is not None
                and time.monotonic_ns() >= self.deadline_monotonic_ns
            )
        )


class _PersistenceFence:
    """Per-attempt marker for the output-CAS point of no return."""

    def __init__(self) -> None:
        self.output_cas_committed = False


@dataclass(frozen=True)
class _VmeRenderWorkItem:
    """One bounded, already-reserved unit owned by the VME render worker."""

    operation_id: str
    snapshot_revision: int
    kind: str
    project: Mapping[str, Any] | None
    encoding: VideoEncoding | None = None


class VmeRenderOperationAuthority:
    """Durable one-attempt identity and result owner for VME renders."""

    def __init__(
        self,
        store: DurableJobDocumentStore,
        *,
        operation_directory: ProductOperationProjectionDirectory | None = None,
        operation_log: OperationDebugLog | None = None,
        on_terminal: Callable[[JobDocumentSnapshot], None] | None = None,
    ) -> None:
        if not isinstance(store, DurableJobDocumentStore):
            raise TypeError("store must be DurableJobDocumentStore")
        if operation_directory is not None and not isinstance(
            operation_directory, ProductOperationProjectionDirectory
        ):
            raise TypeError("operation_directory has the wrong type")
        if on_terminal is not None and not callable(on_terminal):
            raise TypeError("on_terminal must be callable")
        self.store = store
        self.operation_directory = operation_directory
        self.operation_log = operation_log
        # Called after a committed completed/failed/cancelled transition (never indeterminate).
        self._on_terminal = on_terminal
        self._lock = threading.RLock()
        self._source_lock = threading.Lock()
        self._registered: set[str] = set()
        if operation_directory is not None:
            restored = restore_job_document_operation_sources(
                operation_directory,
                store,
                VME_RENDER_OPERATION_PROFILE,
                component="vme_render_runtime",
                operation_log=operation_log,
            )
            self._registered.update(restored)

    @staticmethod
    def _document_id(operation_id: str) -> str:
        return "vme-render:" + operation_id

    def _register(self, snapshot: JobDocumentSnapshot) -> JobDocumentOperationSource:
        source = JobDocumentOperationSource.from_snapshot(
            self.store, VME_RENDER_OPERATION_PROFILE, snapshot
        )
        if self.operation_directory is not None:
            with self._source_lock:
                if source.operation_id not in self._registered:
                    self.operation_directory.register(source)
                    self._registered.add(source.operation_id)
        return source

    def _log(self, operation_id: str, state: str, details: Mapping[str, Any]) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="ERROR" if state in {"failed", "indeterminate"} else "INFO",
            event_type="vme.render.operation",
            component="vme.render",
            message="VME render operation state changed.",
            correlation={"operation_id": operation_id, "capability_id": "vme.render"},
            details=dict(details),
            outcome=state,
            durable=True,
        )

    def reserve(
        self,
        *,
        operation_id: str,
        owner_id: str,
        idempotency_key: str,
        request_sha256: str,
        selector: Mapping[str, str],
        project_sha256: str,
        project_revision: int,
        project_change_token: str,
        input_artifact_ids: tuple[str, ...],
        dependency_artifact_ids: tuple[str, ...] | None = None,
        estimated_working_bytes: int,
        chat_delivery_origin: Mapping[str, str] | None = None,
    ) -> tuple[JobDocumentSnapshot, bool]:
        operation_id = _identifier(operation_id, "operation_id", maximum=160)
        owner_id = _identifier(owner_id, "owner_id")
        idempotency_key = normalize_product_idempotency_key(idempotency_key)
        dependency_ids = (
            tuple(input_artifact_ids)
            if dependency_artifact_ids is None
            else tuple(dependency_artifact_ids)
        )
        if len(dependency_ids) > 256 or len(set(dependency_ids)) != len(
            dependency_ids
        ):
            raise ValueError(
                "dependency_artifact_ids must contain at most 256 unique identities"
            )
        if chat_delivery_origin is not None:
            from .render_completion_delivery import validate_render_origin
            chat_delivery_origin = validate_render_origin(chat_delivery_origin, owner_id)
        document_id = self._document_id(operation_id)
        with self._lock:
            try:
                current = self.store.load(document_id)
            except KeyError:
                current = None
            if current is not None:
                document = current.document
                expected = (
                    owner_id,
                    idempotency_key,
                    request_sha256,
                    project_sha256,
                    project_revision,
                    project_change_token,
                    tuple(input_artifact_ids),
                    dependency_ids,
                )
                observed_prefix = tuple(
                    document.get(field)
                    for field in (
                        "owner_id",
                        "idempotency_key",
                        "request_sha256",
                        "project_sha256",
                        "project_revision",
                        "project_change_token",
                    )
                )
                observed = (
                    *observed_prefix,
                    tuple(document.get("input_artifact_ids") or ()),
                    tuple(
                        document.get(
                            "dependency_artifact_ids",
                            document.get("input_artifact_ids") or (),
                        )
                    ),
                )
                if observed != expected:
                    raise VmeRenderConflict(
                        "operation_id was reused with different immutable render input"
                    )
                self._register(current)
                return current, False
            created = self.store.create(
                document_id,
                {
                    "schema_version": VME_RENDER_OPERATION_SCHEMA_VERSION,
                    "operation_id": operation_id,
                    "owner_id": owner_id,
                    "idempotency_key": idempotency_key,
                    "capability_id": "vme.render",
                    "action": "render",
                    "request_sha256": request_sha256,
                    "selector": dict(selector),
                    "project_sha256": project_sha256,
                    "project_revision": project_revision,
                    "project_change_token": project_change_token,
                    "input_artifact_ids": list(input_artifact_ids),
                    "dependency_artifact_ids": list(dependency_ids),
                    "plan": {"estimated_working_bytes": estimated_working_bytes},
                    "plan_descriptor": None,
                    "state": "reserved",
                    "execution_phase": "admitting",
                    "attempt": 1,
                    "artifact_ids": [],
                    "result": None,
                    "failure_code": None,
                    **({"chat_delivery_origin": chat_delivery_origin} if chat_delivery_origin is not None else {}),
                },
                document_schema=VME_RENDER_OPERATION_SCHEMA,
                document_schema_version=VME_RENDER_OPERATION_SCHEMA_VERSION,
                command_id=f"{operation_id}:reserve",
            )
            try:
                self._register(created)
            except ProductOperationIdentityConflict as exc:
                self.store.delete(
                    created.document_id,
                    expected_revision=created.revision,
                    command_id=f"{operation_id}:identity-conflict",
                    confirmation=f"delete:{created.document_id}:{created.revision}",
                )
                raise VmeRenderConflict(
                    "operation_id is already owned by another product authority"
                ) from exc
            self._log(
                operation_id,
                "reserved",
                {
                    "project_sha256": project_sha256,
                    "input_artifact_count": len(input_artifact_ids),
                    "dependency_artifact_count": len(dependency_ids),
                    "estimated_working_bytes": estimated_working_bytes,
                },
            )
            return created, True

    def owner_id(self, operation_id: str) -> str:
        """Host access checks resolve the saved owner, never a caller-supplied one."""
        operation_id = _identifier(operation_id, "operation_id", maximum=160)
        snapshot = self.store.load(self._document_id(operation_id))
        if (snapshot.document_schema != VME_RENDER_OPERATION_SCHEMA
                or snapshot.document.get("operation_id") != operation_id):
            raise KeyError("VME render operation was not found")
        return _identifier(snapshot.document.get("owner_id"), "owner_id")

    def require_owned(self, operation_id: str, owner_id: str) -> JobDocumentSnapshot:
        operation_id = _identifier(operation_id, "operation_id", maximum=160)
        try:
            snapshot = self.store.load(self._document_id(operation_id))
        except KeyError:
            raise KeyError("VME render operation was not found") from None
        if snapshot.document.get("owner_id") != owner_id:
            raise KeyError("VME render operation was not found")
        self._register(snapshot)
        return snapshot

    def record_plan(
        self, snapshot: JobDocumentSnapshot, descriptor: Mapping[str, Any]
    ) -> JobDocumentSnapshot:
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision:
                raise JobDocumentConflict(
                    "VME render operation changed before plan commit"
                )
            document = dict(current.document)
            document["plan_descriptor"] = dict(descriptor)
            saved = self.store.save(
                current.document_id,
                document,
                expected_revision=current.revision,
                command_id=f"{document['operation_id']}:plan:{current.revision + 1}",
            )
            self._log(
                str(document["operation_id"]),
                "planned",
                {"plan_sha256": descriptor.get("plan_sha256")},
            )
            return saved

    def mark_execution_phase(
        self,
        snapshot: JobDocumentSnapshot,
        phase: str,
    ) -> JobDocumentSnapshot:
        """Advance one explicit nonterminal VME-owned execution phase."""

        allowed = {
            ("admitting", "queued"),
            ("queued", "running"),
            ("recovery_required", "recovery_queued"),
            ("recovery_queued", "recovering"),
        }
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision:
                raise JobDocumentConflict(
                    "VME render operation changed before execution-phase transition"
                )
            if current.document.get("state") in _TERMINAL_STATES:
                return current
            current_phase = current.document.get("execution_phase")
            if (current_phase, phase) not in allowed:
                raise VmeRenderConflict(
                    f"VME render execution phase cannot advance from {current_phase!r} "
                    f"to {phase!r}"
                )
            document = dict(current.document)
            document["execution_phase"] = phase
            saved = self.store.save(
                current.document_id,
                document,
                expected_revision=current.revision,
                command_id=(
                    f"{document['operation_id']}:execution-phase:{phase}:"
                    f"{current.revision + 1}"
                ),
            )
            self._log(
                str(document["operation_id"]),
                phase,
                {"execution_phase": phase, "revision": saved.revision},
            )
            return saved

    def begin_recovery(self, snapshot: JobDocumentSnapshot) -> JobDocumentSnapshot:
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision:
                raise JobDocumentConflict(
                    "VME render operation changed before recovery fencing"
                )
            if current.document.get("state") in _TERMINAL_STATES:
                return current
            document = dict(current.document)
            prior = document.get("recovery_attempt", 0)
            if (
                isinstance(prior, bool)
                or not isinstance(prior, int)
                or not 0 <= prior < 1_000_000
            ):
                raise VmeRenderConflict(
                    "VME render recovery attempt is invalid or exhausted"
                )
            document["recovery_attempt"] = prior + 1
            saved = self.store.save(
                current.document_id,
                document,
                expected_revision=current.revision,
                command_id=(
                    f"{document['operation_id']}:recovery:{prior + 1}:"
                    f"{current.revision + 1}"
                ),
            )
            self._log(
                str(document["operation_id"]),
                "reserved",
                {"recovery_attempt": prior + 1, "revision": saved.revision},
            )
            return saved

    def transition(
        self,
        snapshot: JobDocumentSnapshot,
        state: str,
        *,
        result: Mapping[str, Any] | None = None,
        failure_code: str | None = None,
        artifact_ids: tuple[str, ...] = (),
    ) -> JobDocumentSnapshot:
        if state not in {"completed", "failed", "cancelled", "indeterminate"}:
            raise ValueError("VME render transition state is unsupported")
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision:
                raise JobDocumentConflict(
                    "VME render operation changed before transition"
                )
            if current.document.get("state") in _TERMINAL_STATES:
                return current
            document = dict(current.document)
            merged = list(document.get("artifact_ids") or [])
            for artifact_id in artifact_ids:
                if artifact_id not in merged:
                    merged.append(artifact_id)
            document.update(
                state=state,
                execution_phase=(
                    "recovery_required" if state == "indeterminate" else state
                ),
                result=None if result is None else dict(result),
                failure_code=failure_code,
                artifact_ids=merged,
            )
            saved = self.store.save(
                current.document_id,
                document,
                expected_revision=current.revision,
                command_id=f"{document['operation_id']}:{state}:{current.revision + 1}",
            )
        try:
            self._log(
                str(document["operation_id"]),
                state,
                {
                    "revision": saved.revision,
                    "failure_code": failure_code,
                    "artifact_ids": list(artifact_ids),
                },
            )
        finally:
            if state in _TERMINAL_STATES and self._on_terminal is not None:
                self._on_terminal(saved)
        return saved

    @staticmethod
    def project(snapshot: JobDocumentSnapshot) -> dict[str, Any]:
        document = snapshot.document
        return {
            "schema_version": VME_RENDER_OPERATION_SCHEMA_VERSION,
            "operation_id": document["operation_id"],
            "capability_id": "vme.render",
            "action": "render",
            "selector": dict(document["selector"]),
            "project_sha256": document["project_sha256"],
            "project_revision": document["project_revision"],
            "project_change_token": document["project_change_token"],
            "input_artifact_ids": list(document.get("input_artifact_ids") or []),
            "dependency_artifact_ids": list(
                document.get(
                    "dependency_artifact_ids",
                    document.get("input_artifact_ids") or [],
                )
            ),
            "plan_descriptor": document.get("plan_descriptor"),
            "state": document["state"],
            "execution_phase": document.get(
                "execution_phase",
                (
                    document["state"]
                    if document["state"] in _TERMINAL_STATES
                    else "recovery_required"
                ),
            ),
            "attempt": document["attempt"],
            "recovery_attempt": document.get("recovery_attempt", 0),
            "artifact_ids": list(document.get("artifact_ids") or []),
            "result": document.get("result"),
            "failure_code": document.get("failure_code"),
            "revision": snapshot.revision,
            "created_at_ns": snapshot.created_at_ns,
            "updated_at_ns": snapshot.updated_at_ns,
        }

    def events(
        self,
        operation_id: str,
        owner_id: str,
        *,
        after_cursor: int,
        limit: int,
        generation: str | None,
    ) -> ProductEventPage:
        snapshot = self.require_owned(operation_id, owner_id)
        source = self._register(snapshot)
        return source.events(
            after_cursor=after_cursor, limit=limit, generation=generation
        )


class VmeProjectRenderRuntime:
    """Compile and execute persisted VME projects under H2 and CAS authority."""

    def __init__(
        self,
        project_loader: Callable[[Mapping[str, str]], Mapping[str, Any]],
        artifact_store: ProductArtifactStore,
        operation_store: DurableJobDocumentStore,
        *,
        process_runner: ResourceGovernedNativeProcessRunner | None,
        owner_instance_id: str,
        operation_directory: ProductOperationProjectionDirectory | None = None,
        operation_log: OperationDebugLog | None = None,
        ffmpeg_executable: str = "ffmpeg",
        ffprobe_executable: str = "ffprobe",
    ) -> None:
        if not callable(project_loader):
            raise TypeError("project_loader must be callable")
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
        if process_runner is not None and not isinstance(
            process_runner, ResourceGovernedNativeProcessRunner
        ):
            raise TypeError("process_runner has the wrong type")
        self.project_loader = project_loader
        self.artifacts = artifact_store
        self.operations = VmeRenderOperationAuthority(
            operation_store,
            operation_directory=operation_directory,
            operation_log=operation_log,
            on_terminal=self._release_input_references,
        )
        self.process_runner = process_runner
        self.owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
        self.operation_log = operation_log
        self.ffmpeg_executable = ffmpeg_executable
        self.ffprobe_executable = ffprobe_executable
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._queue: deque[_VmeRenderWorkItem] = deque()
        self._queued: dict[str, _VmeRenderWorkItem] = {}
        self._active: dict[str, threading.Event] = {}
        self._accepting = False
        self._worker: threading.Thread | None = None
        self._worker_failure_type: str | None = None
        self._encoder_probe_lock = threading.Lock()
        self._encoder_cache: dict[str, Any] | None = None
        self._binary_evidence_cache: dict[
            str, tuple[tuple[str, int, int, int], dict[str, str]]
        ] = {}
        # Set when saved renders could not be read at start: new renders are refused, the rest of AR runs.
        self._saved_operations_blocker: str | None = None
        self._reconcile_abandoned_operations()
        self._accepting = True

    @staticmethod
    def _render_input_ids(snapshot: JobDocumentSnapshot) -> tuple[str, ...]:
        document = snapshot.document
        return tuple(
            dict.fromkeys(
                (
                    *(document.get("dependency_artifact_ids") or ()),
                    *(document.get("input_artifact_ids") or ()),
                )
            )
        )

    def _ensure_input_reference(
        self, snapshot: JobDocumentSnapshot, artifact_id: str
    ) -> tuple[ProductArtifactReference, bool]:
        operation_id = str(snapshot.document["operation_id"])
        reference = ProductArtifactReference(
            reference_id=_input_reference_id(operation_id, artifact_id),
            artifact_id=artifact_id,
            owner_kind="component",
            owner_id=f"vme-render:{operation_id}",
            purpose="vme.render.input",
            created_at_ns=snapshot.created_at_ns,
            retain_until_ns=None,
        )
        try:
            return self.artifacts.ensure_reference(reference)
        except KeyError as exc:
            raise VmeRenderInputMissing(f"VME render input artifact is missing: {artifact_id}") from exc

    def _acquire_input_references(self, snapshot: JobDocumentSnapshot) -> None:
        """Hold every input of an admitted render so storage cleanup keeps it until the render ends.

        The hold stays while the render is indeterminate (waiting for Recover); a terminal
        transition releases it. A failure part way removes the holds taken here, then raises.
        """
        operation_id = str(snapshot.document["operation_id"])
        acquired: list[tuple[str, str]] = []
        try:
            for artifact_id in self._render_input_ids(snapshot):
                reference, created = self._ensure_input_reference(snapshot, artifact_id)
                if created:
                    acquired.append((reference.reference_id, artifact_id))
        except BaseException:
            for reference_id, artifact_id in reversed(acquired):
                try:
                    self.artifacts.remove_reference(
                        reference_id, expected_artifact_id=artifact_id
                    )
                except Exception as exc:
                    note_failure(
                        "vme.render_input_reference_rollback_failed",
                        "A render input hold could not be removed after admission failed; the "
                        "next start removes it once the render has ended.",
                        component="vme_render_runtime",
                        error=exc,
                        code="vme.render.input_reference_rollback_failed",
                        correlation={"operation_id": operation_id},
                        log=self.operation_log,
                    )
            raise

    def _backfill_input_references(self, snapshot: JobDocumentSnapshot) -> None:
        operation_id = str(snapshot.document["operation_id"])
        for artifact_id in self._render_input_ids(snapshot):
            try:
                self._ensure_input_reference(snapshot, artifact_id)
                # Keep the input protected while replacing the earlier immutable operation hold.
                legacy_id = _input_reference_id(operation_id, artifact_id, legacy=True)
                if self.artifacts.get_reference(legacy_id) is not None:
                    self.artifacts.remove_reference(legacy_id, expected_artifact_id=artifact_id)
            except VmeRenderInputMissing as exc:
                note_failure(
                    "vme.render_input_missing",
                    "An input artifact was missing at startup for a render awaiting recovery.",
                    component="vme_render_runtime",
                    error=exc,
                    code="vme.render.input_missing",
                    correlation={"operation_id": operation_id, "artifact_id": artifact_id},
                    log=self.operation_log,
                )
            except Exception as exc:
                note_failure(
                    "vme.render_input_reference_backfill_failed",
                    "A render awaiting recovery could not update its hold on an input at startup.",
                    component="vme_render_runtime",
                    error=exc,
                    code="vme.render.input_reference_backfill_failed",
                    correlation={"operation_id": operation_id, "artifact_id": artifact_id},
                    log=self.operation_log,
                )

    def _release_input_references(self, snapshot: JobDocumentSnapshot) -> None:
        """Drop the input holds of an ended render. Never raises: the terminal state is already committed."""
        operation_id = str(snapshot.document.get("operation_id") or "")
        try:
            input_ids = self._render_input_ids(snapshot)
        except Exception as exc:
            input_ids = ()
            note_failure(
                "vme.render_input_reference_release_failed",
                "The inputs of an ended render could not be read; their holds were left in place.",
                component="vme_render_runtime",
                error=exc,
                code="vme.render.input_reference_release_failed",
                correlation={"operation_id": operation_id},
                log=self.operation_log,
            )
        for artifact_id in input_ids:
            # If an old hold cannot be released, leave any component hold protecting the input.
            for legacy in (True, False):
                try:
                    reference_id = _input_reference_id(operation_id, artifact_id, legacy=legacy)
                    if self.artifacts.get_reference(reference_id) is None:
                        continue
                    self.artifacts.remove_reference(
                        reference_id, expected_artifact_id=artifact_id
                    )
                except Exception as exc:
                    note_failure(
                        "vme.render_input_reference_release_failed",
                        "An ended render's hold on one input could not be removed; the next start tries again.",
                        component="vme_render_runtime",
                        error=exc,
                        code="vme.render.input_reference_release_failed",
                        correlation={"operation_id": operation_id},
                        log=self.operation_log,
                    )
                    break

    def _reconcile_abandoned_operations(self) -> None:
        """Close or expose every nonterminal operation from an older process.

        One saved render that cannot be reconciled never stops AR: it is noted and the
        rest carry on. A page that cannot be read at all disables new renders instead.
        """

        cursor: str | None = None
        while True:
            try:
                page = self.operations.store.enumerate_current_checked(
                    after_document_id=cursor,
                    document_schema=VME_RENDER_OPERATION_SCHEMA,
                    limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
                )
            except Exception as exc:
                self._saved_operations_blocker = "vme.render.saved_operations_unreadable"
                note_failure(
                    "vme.render_restart_reconciliation_incomplete",
                    "Saved renders could not be read at start; new renders are refused until the render "
                    "store is repaired or removed.",
                    component="vme_render_runtime",
                    error=exc,
                    code="vme.render.saved_operations_unreadable",
                    log=self.operation_log,
                )
                return
            for row in page:
                snapshot = row.snapshot
                if snapshot is None:
                    # Its record fails the store's integrity check: left exactly as saved; the others carry on.
                    note_failure(
                        "job_document.saved_record_damaged",
                        "A saved record failed its integrity check at start; it was left as saved and not used.",
                        component="vme_render_runtime",
                        error=row.error,
                        code="job_document.saved_record_damaged",
                        correlation={"document_id": row.document_id},
                        log=self.operation_log,
                        collection=VME_RENDER_OPERATION_SCHEMA,
                    )
                    continue
                try:
                    self._reconcile_abandoned_operation(snapshot)
                except _UnsupportedRenderPhase as exc:
                    # Written by other code (an older or newer AR). It ends as the known interrupted
                    # steps do: indeterminate, recovery required. Recovery does not depend on the
                    # phase: it probes a finished temporary output and imports it, or reports none.
                    # The temporary files stay for that recovery.
                    try:
                        self._backfill_input_references(snapshot)
                        self.operations.transition(
                            snapshot,
                            "indeterminate",
                            failure_code="vme.render.restart_phase_unsupported",
                        )
                    except Exception as write_error:
                        note_failure(
                            "vme.render_restart_record_skipped",
                            "A saved render could not be reconciled at start; it was left as saved and the "
                            "other renders carried on.",
                            component="vme_render_runtime",
                            error=write_error,
                            code="vme.render.restart_reconciliation_failed",
                            correlation={"document_id": snapshot.document_id},
                            log=self.operation_log,
                        )
                    else:
                        note_failure(
                            "vme.render_restart_phase_unsupported",
                            "A saved render was in a step this AR does not know; it was marked as needing recovery at start.",
                            component="vme_render_runtime",
                            error=exc,
                            code="vme.render.restart_phase_unsupported",
                            correlation={"document_id": snapshot.document_id},
                            log=self.operation_log,
                        )
                except Exception as exc:
                    note_failure(
                        "vme.render_restart_record_skipped",
                        "A saved render could not be reconciled at start; it was left as saved and the "
                        "other renders carried on.",
                        component="vme_render_runtime",
                        error=exc,
                        code="vme.render.restart_reconciliation_failed",
                        correlation={"document_id": snapshot.document_id},
                        log=self.operation_log,
                    )
            if len(page) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE or page[-1].cursor == cursor:
                return
            cursor = page[-1].cursor

    def _reconcile_abandoned_operation(self, snapshot: JobDocumentSnapshot) -> None:
        operation_id = snapshot.document.get("operation_id")
        if self.operations.operation_directory is not None and (
                operation_id not in self.operations._registered
                or snapshot.document_id != self.operations._document_id(operation_id)):
            # The restore refused this record (noted there), or it claims an operation id whose
            # registered document is another one: it is left exactly as saved.
            return
        state = snapshot.document.get("state")
        if state in _TERMINAL_STATES:
            # A prior process may have stopped after committing the terminal state.
            self._release_input_references(snapshot)
            if (
                isinstance(operation_id, str)
                and operation_id
                and snapshot.document_id == self.operations._document_id(operation_id)
            ):
                self._discard_terminal_temporaries(operation_id, trigger="restart")
            return
        phase = snapshot.document.get("execution_phase")
        if phase == "recovery_required":
            self._backfill_input_references(snapshot)
            return
        operation_id = str(snapshot.document.get("operation_id") or "")
        output, work = self._temporary_paths(operation_id)
        temporary_state_exists = (
            output.exists()
            or output.is_symlink()
            or work.exists()
            or work.is_symlink()
        )
        if phase in {"admitting", "queued"} and not temporary_state_exists:
            self.operations.transition(
                snapshot,
                "cancelled",
                failure_code="vme.render.restart_before_execution",
            )
            return
        if phase == "recovery_queued":
            failure_code = "vme.render.recovery_interrupted_by_restart"
        elif phase in {None, "admitting", "queued", "running", "recovering"}:
            failure_code = "vme.render.restart_recovery_required"
        else:
            raise _UnsupportedRenderPhase("stored VME render execution phase is unsupported")
        self._backfill_input_references(snapshot)
        self.operations.transition(snapshot, "indeterminate", failure_code=failure_code)

    def _require_accepting(self) -> None:
        with self._condition:
            if not self._accepting:
                raise VmeRenderRuntimeError("VME render runtime is shutting down")
            if self._worker_failure_type is not None:
                raise VmeRenderRuntimeError("VME render worker is unavailable")
            if self._saved_operations_blocker is not None:
                raise VmeRenderRuntimeError(
                    "VME saved renders could not be read at start; rendering is unavailable"
                )

    def _admitted_count_locked(self) -> int:
        return len(self._queued) + len(self._active)

    def _ensure_worker_locked(self) -> None:
        if self._worker_failure_type is not None:
            raise VmeRenderRuntimeError("VME render worker is unavailable")
        if self._worker is not None:
            if self._worker.is_alive():
                return
            raise VmeRenderRuntimeError("VME render worker exited unexpectedly")
        worker = threading.Thread(
            target=self._worker_main,
            name="agent-rocko-vme-render",
            daemon=True,
        )
        try:
            worker.start()
        except Exception as exc:
            self._worker_failure_type = type(exc).__name__
            self._accepting = False
            raise VmeRenderRuntimeError("VME render worker could not start") from exc
        self._worker = worker

    def _record_worker_failure(self, error: BaseException) -> None:
        with self._condition:
            self._worker_failure_type = type(error).__name__
            self._accepting = False
            for cancellation in self._active.values():
                cancellation.set()
            self._condition.notify_all()

    def _worker_main(self) -> None:
        while True:
            item: _VmeRenderWorkItem | None = None
            claimed: JobDocumentSnapshot | None = None
            local: threading.Event | None = None
            try:
                with self._condition:
                    while (
                        not self._queue
                        and self._accepting
                        and self._worker_failure_type is None
                    ):
                        self._condition.wait()
                    if self._worker_failure_type is not None:
                        return
                    if not self._queue:
                        if not self._accepting:
                            return
                        continue
                    candidate = self._queue.popleft()
                    registered = self._queued.get(candidate.operation_id)
                    if registered is not candidate:
                        continue
                    self._queued.pop(candidate.operation_id, None)
                    latest = self.operations.store.load(
                        self.operations._document_id(candidate.operation_id)
                    )
                    if latest.document.get("state") in _TERMINAL_STATES:
                        self._condition.notify_all()
                        continue
                    expected_phase = (
                        "queued" if candidate.kind == "render" else "recovery_queued"
                    )
                    target_phase = (
                        "running" if candidate.kind == "render" else "recovering"
                    )
                    if (
                        latest.revision != candidate.snapshot_revision
                        or latest.document.get("execution_phase") != expected_phase
                    ):
                        raise VmeRenderConflict(
                            "VME render queued ownership changed before worker claim"
                        )
                    claimed = self.operations.mark_execution_phase(
                        latest,
                        target_phase,
                    )
                    local = threading.Event()
                    self._active[candidate.operation_id] = local
                    item = candidate
                    self._condition.notify_all()
                if item.kind == "render":
                    if item.project is None:
                        raise VmeRenderRuntimeError(
                            "VME render queue item omitted its analyzed project"
                        )
                    self._execute(
                        claimed,
                        item.project,
                        request_cancellation=None,
                        deadline_monotonic_ns=None,
                        _claimed_event=local,
                        encoding=item.encoding,
                    )
                else:
                    self._recover_execute(
                        claimed,
                        request_cancellation=None,
                        deadline_monotonic_ns=None,
                        _claimed_event=local,
                    )
            except BaseException as exc:
                safe_to_continue = False
                if item is not None:
                    try:
                        latest = self.operations.store.load(
                            self.operations._document_id(item.operation_id)
                        )
                        safe_to_continue = latest.document.get("state") in (
                            _TERMINAL_STATES | {"indeterminate"}
                        )
                    except Exception:
                        safe_to_continue = False
                if not safe_to_continue or not isinstance(exc, Exception):
                    note_failure(
                        "vme.render_worker_stopped",
                        "The render worker stopped on an error it could not tie to a finished render; "
                        "new renders are refused until AR restarts.",
                        component="vme_render_runtime",
                        error=exc,
                        code="vme.render.worker_unavailable",
                        correlation={"operation_id": None if item is None else item.operation_id},
                        log=self.operation_log,
                        had_operation=item is not None,
                    )
                    self._record_worker_failure(exc)
                    return

    def _binary_evidence(
        self, configured: str
    ) -> tuple[Path | None, dict[str, str] | None]:
        binary = _binary(configured)
        if binary is None:
            return None, None
        metadata = binary.stat()
        fingerprint = (
            str(binary),
            metadata.st_size,
            metadata.st_mtime_ns,
            metadata.st_ctime_ns,
        )
        with self._lock:
            cached = self._binary_evidence_cache.get(configured)
            if cached is not None and cached[0] == fingerprint:
                return binary, dict(cached[1])
        evidence = {"name": binary.name, "sha256": _hash_file(binary)}
        with self._lock:
            self._binary_evidence_cache[configured] = (fingerprint, evidence)
        return binary, dict(evidence)

    def availability(self) -> dict[str, Any]:
        ffmpeg, ffmpeg_evidence = self._binary_evidence(self.ffmpeg_executable)
        ffprobe, ffprobe_evidence = self._binary_evidence(self.ffprobe_executable)
        blockers = []
        with self._condition:
            accepting = self._accepting
            queued_count = len(self._queued)
            running_count = len(self._active)
            worker_failure_type = self._worker_failure_type
        if not accepting:
            blockers.append("vme.render.shutdown_in_progress")
        if worker_failure_type is not None:
            blockers.append("vme.render.worker_unavailable")
        if self._saved_operations_blocker is not None:
            blockers.append(self._saved_operations_blocker)
        if self.process_runner is None:
            blockers.append("vme.render.global_resource_broker_unavailable")
        if ffmpeg is None:
            blockers.append("vme.render.ffmpeg_unavailable")
        if ffprobe is None:
            blockers.append("vme.render.ffprobe_unavailable")
        return {
            "available": not blockers,
            "blockers": blockers,
            "resource_governed": self.process_runner is not None,
            "contained": bool(
                self.process_runner is not None
                and self.process_runner.containment is not None
            ),
            "ffmpeg": ffmpeg_evidence,
            "ffprobe": ffprobe_evidence,
            "compiler": vme_ffmpeg_compiler_capabilities(),
            "encoding_capabilities": self._encoding_capabilities(ffmpeg_evidence),
            "asynchronous_jobs": True,
            "accepting": accepting,
            "worker_count": VME_RENDER_WORKER_COUNT,
            "queue_capacity": VME_RENDER_QUEUE_CAPACITY,
            "admitted_capacity": VME_RENDER_ADMITTED_CAPACITY,
            "queued_count": queued_count,
            "running_count": running_count,
        }

    def _encoding_capabilities(self, evidence):
        with self._lock:
            cached = self._encoder_cache
            if cached and evidence and cached["ffmpeg_sha256"] == evidence["sha256"] and time.monotonic_ns() < cached["expires_monotonic_ns"]:
                return copy.deepcopy({k: v for k, v in cached.items() if k != "expires_monotonic_ns"})
        return None

    def probe_encoders(self, cancellation=None):
        """Explicit, cached one-frame probes; ordinary status never starts a process."""
        self._require_accepting()
        ffmpeg, evidence = self._binary_evidence(self.ffmpeg_executable)
        if ffmpeg is None or self.process_runner is None:
            raise VmeRenderRuntimeError("FFmpeg and resource governance are required")
        if not self._encoder_probe_lock.acquire(blocking=False):
            raise VmeRenderConflict("An encoder check is already running")
        operation_id = "vme-encoder-check-" + uuid.uuid4().hex
        local = threading.Event()
        stop = _CombinedCancellation(local, cancellation, time.monotonic_ns() + 120 * 10**9)
        try:
            with self._condition:
                if not self._accepting:
                    raise VmeRenderRuntimeError("VME is shutting down")
                self._active[operation_id] = local
                self._encoder_cache = None
            try:
                devices = observe_nvidia_devices()[:8]
                inventory_error = None
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                devices = []
                inventory_error = type(exc).__name__
            def _run_case(index, encoding, device):
                if stop.is_set():
                    raise VmeRenderRuntimeError("Encoder check cancelled or timed out")
                try:
                    result = self.process_runner.run(
                        self._resource_request(operation_id=operation_id, stage="encoder-"+str(index), attempt=1,
                            threads=1, timeout_seconds=20, probe=True, encoding=encoding, width=640, height=480),
                        (str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                         "color=c=black:s=640x480:d=0.1:r=30", "-frames:v", "1", *encoding.arguments(), "-threads", "1", "-f", "null", "-"),
                        cwd=self.artifacts.temporary_root, timeout_seconds=20, cancellation=stop,
                        environment_overrides=encoding.environment())
                except NativeProcessAdmissionRejected as exc:
                    return {"encoder": encoding.encoder, "device_uuid": encoding.device_uuid,
                        "physical_index": None if device is None else int(device["id"].split(":")[1]),
                        "name": "CPU" if device is None else device["name"], "available": False,
                        "reason": f"Resource admission rejected ({exc.reason_code})",
                        "process": None}
                if stop.is_set():
                    raise VmeRenderRuntimeError("Encoder check cancelled or timed out")
                return {"encoder": encoding.encoder, "device_uuid": encoding.device_uuid,
                    "physical_index": None if device is None else int(device["id"].split(":")[1]),
                    "name": "CPU" if device is None else device["name"], "available": result.status == "completed",
                    "reason": None if result.status == "completed" else "One-frame encode " + result.status,
                    "process": self._public_process(result)}

            # A diskless one-frame lavfi -> null encode: the probe vector carries
            # minimal IO plus the device's VRAM, not a render's 128 MiB/s. GPUs
            # run one at a time; parallel probes contended for the shared host
            # sampling lock and IO headroom and ran into the request timeout.
            cpu = _run_case(0, VideoEncoding(), None)
            gpu_cases = [(index, VideoEncoding("h264_nvenc", row["uuid"]), row) for index, row in enumerate(devices, 1)]
            rows = [_run_case(index, encoding, device) for index, encoding, device in gpu_cases]
            snapshot = {"schema_version": 1, "ffmpeg_sha256": evidence["sha256"], "checked_at_ns": time.time_ns(),
                "valid_for_seconds": 300, "devices": rows, "cpu": cpu, "inventory_error": inventory_error,
                "unavailable_families": [{"encoder": name, "name": title, "reason": "No qualified non-CUDA device/resource binding on this runtime"}
                    for name, title in ENCODER_FAMILIES.items() if name != "h264_nvenc"]}
            with self._lock:
                self._encoder_cache = {**snapshot, "expires_monotonic_ns": time.monotonic_ns() + 300 * 10**9}
            return snapshot
        finally:
            with self._condition:
                self._active.pop(operation_id, None)
                self._condition.notify_all()
            self._encoder_probe_lock.release()

    @staticmethod
    def _selector(selector: Mapping[str, str]) -> dict[str, str]:
        if not isinstance(selector, Mapping) or selector.get("kind") not in {
            "current",
            "named",
        }:
            raise ValueError("project selector is invalid")
        if selector["kind"] == "current":
            if set(selector) != {"kind"}:
                raise ValueError("current project selector has unsupported fields")
            return {"kind": "current"}
        name = selector.get("name")
        if not isinstance(name, str) or not name or len(name) > 96:
            raise ValueError("named project selector requires a bounded name")
        if set(selector) != {"kind", "name"}:
            raise ValueError("named project selector has unsupported fields")
        return {"kind": "named", "name": name}

    def _load_project(
        self,
        selector: Mapping[str, str],
        *,
        expected_revision: int | None,
        expected_change_token: str | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        selected = self._selector(selector)
        result = self.project_loader(selected)
        if not isinstance(result, Mapping) or not isinstance(
            result.get("project"), Mapping
        ):
            raise VmeRenderRuntimeError("project loader returned an invalid snapshot")
        change_token = result.get("change_token")
        revision = result.get("revision")
        if not isinstance(change_token, str) or not change_token:
            raise VmeRenderRuntimeError("project change token is invalid")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise VmeRenderRuntimeError("project revision is invalid")
        if selected["kind"] == "named":
            if expected_revision is None or expected_revision != revision:
                raise VmeRenderConflict("named project revision changed before render")
            if expected_change_token is not None:
                raise ValueError(
                    "named render uses expected_revision, not expected_change_token"
                )
        else:
            if expected_change_token is None or expected_change_token != change_token:
                raise VmeRenderConflict("current project changed before render")
            if expected_revision is not None:
                raise ValueError(
                    "current render uses expected_change_token, not expected_revision"
                )
        project = json.loads(_canonical_bytes(result["project"]).decode("utf-8"))
        filename = project.get("output", {}).get("filename")
        if not isinstance(filename, str) or Path(filename).suffix.lower() != ".mp4":
            raise VmeRenderConflict(
                "qualified VME project rendering currently requires MP4 output"
            )
        return project, {
            "selector": selected,
            "revision": revision,
            "change_token": change_token,
            "project_sha256": _canonical_hash(project),
        }

    def _artifact_path(
        self,
        artifact_id: str,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[Any, Path]:
        manifest = self.artifacts.verify(artifact_id, cancel_check=cancel_check)
        root = self.artifacts.root.resolve(strict=True)
        path = (root / manifest.relative_path).resolve(strict=True)
        if not path.is_relative_to(root):
            raise VmeRenderRuntimeError("artifact path escaped the managed store")
        return manifest, path

    def analyze(
        self,
        selector: Mapping[str, str],
        *,
        expected_revision: int | None,
        expected_change_token: str | None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        if cancel_check is not None and cancel_check():
            raise VmeRenderRuntimeError("VME render analysis was cancelled")
        project, identity = self._load_project(
            selector,
            expected_revision=expected_revision,
            expected_change_token=expected_change_token,
        )
        inputs = []
        artifact_ids: list[str] = []
        manifests_by_artifact_id: dict[str, Any] = {}
        media_by_id: dict[str, Mapping[str, Any]] = {}
        for media in project.get("media_bin", []):
            if (
                not isinstance(media, Mapping)
                or not isinstance(media.get("media_id"), str)
                or not isinstance(media.get("artifact_id"), str)
                or media["media_id"] in media_by_id
            ):
                raise VmeRenderRuntimeError("VME media inventory is invalid")
            media_by_id[media["media_id"]] = media
        try:
            referenced_media_ids = referenced_vme_media_ids(project)
        except (TypeError, ValueError) as exc:
            raise VmeRenderRuntimeError(
                f"VME timeline media selection is invalid: {exc}"
            ) from exc
        for media_id in referenced_media_ids:
            media = media_by_id.get(media_id)
            if media is None:
                raise VmeRenderRuntimeError(
                    f"VME timeline references unregistered media {media_id}"
                )
            artifact_id = str(media["artifact_id"])
            manifest = manifests_by_artifact_id.get(artifact_id)
            if manifest is None:
                manifest = self.artifacts.verify(artifact_id, cancel_check=cancel_check)
                manifests_by_artifact_id[artifact_id] = manifest
            artifact_ids.append(manifest.artifact_id)
            inputs.append(
                {
                    "media_id": media_id,
                    "artifact_id": manifest.artifact_id,
                    "media_type": manifest.media_type,
                    "size_bytes": manifest.size_bytes,
                }
            )
        unique_artifact_ids = tuple(dict.fromkeys(artifact_ids))
        try:
            beat_attachments = load_vme_beat_attachments(
                project,
                self.artifacts,
                cancel_check=cancel_check,
                verified_source_manifests=manifests_by_artifact_id,
            )
        except ProductArtifactCancellationError:
            raise
        except ValueError as exc:
            raise VmeRenderRuntimeError(
                f"VME analyzed beat attachments are invalid: {exc}"
            ) from exc
        try:
            tts_sidecars = collect_vme_tts_sidecars(project)
            for sidecar in tts_sidecars:
                manifest = manifests_by_artifact_id.get(sidecar.artifact_id)
                if manifest is None:
                    manifest = self.artifacts.verify(sidecar.artifact_id, cancel_check=cancel_check)
                    manifests_by_artifact_id[sidecar.artifact_id] = manifest
                validate_vme_tts_sidecar_manifest(sidecar, manifest)
        except ProductArtifactCancellationError:
            raise
        except ValueError as exc:
            raise VmeRenderRuntimeError(f"VME Speech sidecars are invalid: {exc}") from exc
        dependency_artifact_ids = tuple(
            dict.fromkeys(
                (*unique_artifact_ids, *beat_attachments.dependency_artifact_ids,
                 *(sidecar.artifact_id for sidecar in tts_sidecars))
            )
        )
        runtime_availability = self.availability()
        blockers = list(runtime_availability["blockers"])
        try:
            encoding = select_encoding(project["output"], runtime_availability["encoding_capabilities"])
            encoding_error = None
        except ValueError as exc:
            encoding, encoding_error = None, str(exc)
            blockers.append("vme.render.encoder_selection_unavailable")
        if not project.get("timeline", {}).get("clips"):
            blockers.append("vme.render.timeline_empty")
        if len(dependency_artifact_ids) > 256:
            blockers.append("vme.render.cas_parent_limit_exceeded")
        if len(inputs) * 2 + 48 > MAX_VME_NATIVE_PROCESS_ARGUMENTS:
            blockers.append("vme.render.argument_limit_exceeded")
        estimated = max(
            VME_RENDER_TEMPORARY_HEADROOM_BYTES,
            sum(
                (
                    manifests_by_artifact_id[artifact_id].size_bytes
                    if artifact_id in manifests_by_artifact_id
                    else self.artifacts.require(artifact_id).size_bytes
                )
                for artifact_id in dependency_artifact_ids
            )
            * 8,
        )
        free = shutil.disk_usage(self.artifacts.temporary_root).free
        if free < estimated + VME_RENDER_TEMPORARY_HEADROOM_BYTES:
            blockers.append("vme.render.temporary_space_insufficient")
        return {
            "schema_version": 1,
            "project": identity,
            "project_document": project,
            "inputs": inputs,
            "input_artifact_ids": unique_artifact_ids,
            # Positional media inputs and immutable CAS dependencies are kept
            # separate. Beat-map/receipt dependencies join the latter without
            # ever becoming synthetic FFmpeg ``-i`` entries.
            "dependency_artifact_ids": dependency_artifact_ids,
            "analyzed_beat_attachments": beat_attachments.public_summary(),
            "estimated_working_bytes": estimated,
            "temporary_space": {
                "estimated_bytes": estimated,
                "available_bytes": free,
                "reserved_headroom_bytes": VME_RENDER_TEMPORARY_HEADROOM_BYTES,
            },
            "availability": {
                **runtime_availability,
                "encoding": None if encoding is None else encoding.as_dict(),
                "encoding_error": encoding_error,
                "blockers": blockers,
                "available": not blockers,
            },
            "execution_ready": not blockers,
            "starts_process": False,
            "loads_weights": False,
            "accepts_paths": False,
            "accepts_ffmpeg_arguments": False,
        }

    @staticmethod
    def _threads(project: Mapping[str, Any]) -> int:
        raw = project.get("output", {}).get("threads", 0)
        return 1 if raw == 0 else int(raw)

    @staticmethod
    def _timeout(duration_seconds: float) -> int:
        return min(
            MAX_VME_RENDER_TIMEOUT_SECONDS,
            max(60, int(duration_seconds * 20) + 60),
        )

    def _resource_request(
        self,
        *,
        operation_id: str,
        stage: str,
        attempt: int,
        threads: int,
        timeout_seconds: int,
        probe: bool,
        temporal_buffer_bytes: int = 0,
        working_memory_bytes: int | None = None,
        encoding: VideoEncoding | None = None,
        width: int = 640,
        height: int = 480,
    ) -> GlobalResourceRequest:
        digest = hashlib.sha256(
            f"{operation_id}\0{stage}\0{attempt}".encode("utf-8")
        ).hexdigest()[:32]
        vector = (
            ResourceVector(250, 64 * 1024**2, 1, 8 * 1024**2, 1, {})
            if probe
            else ResourceVector(
                threads * 1_000,
                (working_memory_bytes if working_memory_bytes is not None else
                 (512 + max(0, threads - 1) * 64) * 1024**2 + temporal_buffer_bytes),
                1,
                128 * 1024**2,
                128 * 1024**2,
                {},
            )
        )
        if encoding is not None:
            vector = replace(vector, vram_bytes_by_device=encoding.reserved_vram(width, height))
        now = max(time.time_ns(), 1)
        return GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            f"vme-render-resource-{digest}",
            operation_id,
            f"vme-render-{digest}",
            "vme",
            self.owner_instance_id,
            AdmissionClass("batch"),
            vector,
            now,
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
            raise VmeRenderRuntimeError("VME native process runner is unavailable")
        result = self.process_runner.run(
            self._resource_request(
                operation_id=operation_id,
                stage="probe-" + stage,
                attempt=attempt,
                threads=1,
                timeout_seconds=60,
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
            cwd=self.artifacts.temporary_root,
            timeout_seconds=60,
            cancellation=cancellation,
        )
        if result.status != "completed":
            raise VmeRenderRuntimeError(f"ffprobe {stage} inspection {result.status}")
        return (
            _normalize_probe(
                read_bounded_json(result.log_path, max_bytes=MAX_VME_RENDER_PROBE_BYTES)
            ),
            result,
        )

    @staticmethod
    def _vme_probe(artifact_id: str, probe: Mapping[str, Any]) -> VmeMediaProbe:
        videos = [item for item in probe["streams"] if item["codec_type"] == "video"]
        width = max((int(item.get("width") or 0) for item in videos), default=0)
        height = max((int(item.get("height") or 0) for item in videos), default=0)
        if videos and (width < 1 or height < 1):
            raise VmeRenderRuntimeError("ffprobe omitted required video dimensions")
        stream_durations = [
            float(item["duration_seconds"])
            for item in probe["streams"]
            if item.get("duration_seconds") is not None
        ]
        duration = probe.get("duration_seconds")
        if duration is None and stream_durations:
            duration = max(stream_durations)
        fps = next(
            (float(item["fps"]) for item in videos if item.get("fps") is not None),
            None,
        )
        return VmeMediaProbe(
            artifact_id,
            bool(videos),
            probe["audio_stream_count"] > 0,
            width,
            height,
            duration,
            fps,
        )

    def _temporary_paths(self, operation_id: str) -> tuple[Path, Path]:
        digest = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
        return (
            self.artifacts.temporary_root / f"vme-render-{digest}.mp4",
            self.artifacts.temporary_root / f"vme-render-{digest}.work",
        )

    def _discard_terminal_temporaries(
        self, operation_id: str, *, trigger: str
    ) -> tuple[str, ...]:
        """Remove a committed terminal operation's temporaries and log failures."""
        output, work = self._temporary_paths(operation_id)
        cleanup_failures: list[tuple[str, BaseException, str]] = []
        try:
            output.unlink(missing_ok=True)
        except Exception as cleanup_error:
            cleanup_failures.append(
                (
                    "temporary_output",
                    cleanup_error,
                    hashlib.sha256(str(output).encode("utf-8")).hexdigest(),
                )
            )
        try:
            work_metadata = work.lstat()
        except FileNotFoundError:
            work_metadata = None
        except Exception as cleanup_error:
            cleanup_failures.append(
                (
                    "work_directory",
                    cleanup_error,
                    hashlib.sha256(str(work).encode("utf-8")).hexdigest(),
                )
            )
            work_metadata = None
        if work_metadata is not None:
            try:
                if stat.S_ISDIR(work_metadata.st_mode) and not (
                    hasattr(work, "is_junction") and work.is_junction()
                ):
                    shutil.rmtree(work)
                elif stat.S_ISDIR(work_metadata.st_mode):
                    work.rmdir()
                else:
                    work.unlink()
            except Exception as cleanup_error:
                cleanup_failures.append(
                    (
                        "work_directory",
                        cleanup_error,
                        hashlib.sha256(str(work).encode("utf-8")).hexdigest(),
                    )
                )
        for cleanup_target, cleanup_error, target_sha256 in cleanup_failures:
            if self.operation_log is None:
                continue
            try:
                self.operation_log.emit(
                    level="WARNING",
                    event_type="vme.render.cleanup_failed",
                    component="vme.render",
                    message="VME render terminal temporary-state cleanup failed.",
                    correlation={
                        "operation_id": operation_id,
                        "capability_id": "vme.render",
                    },
                    details={
                        "cleanup_target": cleanup_target,
                        "target_sha256": target_sha256,
                        "error_type": type(cleanup_error).__name__,
                        "trigger": trigger,
                    },
                    outcome="cleanup_failed",
                    durable=True,
                )
            except Exception:
                continue
        return tuple(target for target, _error, _sha in cleanup_failures)

    @staticmethod
    def _read_log_tail(log_path: str | Path | None, *, max_chars: int = 1500) -> str | None:
        if not log_path:
            return None
        try:
            path = Path(log_path)
            if not path.is_file():
                return None
            size = path.stat().st_size
            if size <= 0:
                return None
            read_window = min(size, 8192)
            with path.open("rb") as stream:
                if size > read_window:
                    stream.seek(size - read_window)
                raw_bytes = stream.read(read_window)
            tail = raw_bytes.decode("utf-8", errors="replace").strip()
            if not tail:
                return None
            if len(tail) > max_chars:
                tail = tail[-max_chars:]
            return tail
        except OSError:
            return None

    @staticmethod
    def _public_process(result: ResourceGovernedNativeProcessResult) -> dict[str, Any]:
        return {
            "status": result.status,
            "command_sha256": result.command_sha256,
            "returncode": result.returncode,
            "started_at_ns": result.started_at_ns,
            "completed_at_ns": result.completed_at_ns,
            "log_sha256": result.log_sha256,
            "log_bytes": result.log_bytes,
            "log_truncated": result.log_truncated,
            "lease_id": result.receipt.lease_id,
        }

    def _persist(
        self,
        snapshot: JobDocumentSnapshot,
        output: Path,
        *,
        output_probe: Mapping[str, Any],
        process_result: ResourceGovernedNativeProcessResult | None,
        probe_results: tuple[ResourceGovernedNativeProcessResult, ...],
        cancellation: _CombinedCancellation,
        persistence_fence: _PersistenceFence,
    ) -> JobDocumentSnapshot:
        document = snapshot.document
        if (
            output_probe["video_stream_count"] < 1
            or output_probe["audio_stream_count"] < 1
        ):
            raise VmeRenderRuntimeError("rendered output is missing video or audio")
        if not output.is_file() or output.stat().st_size < 1:
            raise VmeRenderRuntimeError("rendered output is missing or empty")
        input_ids = tuple(dict.fromkeys(document["input_artifact_ids"]))
        parent_ids = tuple(
            dict.fromkeys(document.get("dependency_artifact_ids", input_ids))
        )
        descriptor = document.get("plan_descriptor")
        if not isinstance(descriptor, Mapping):
            raise VmeRenderRuntimeError("stored VME render plan is missing")
        try:
            output_manifest = self.artifacts.put_file(
                output,
                media_type="video/mp4",
                producer="agent-rocko.vme.render",
                operation_id=str(document["operation_id"]),
                job_id="vme-render:" + str(document["operation_id"]),
                parent_artifact_ids=parent_ids,
                provenance={
                    "service": "vme.render",
                    "project_sha256": document["project_sha256"],
                    "plan_sha256": descriptor["plan_sha256"],
                    "native_process_command_sha256": (
                        None if process_result is None else process_result.command_sha256
                    ),
                },
                metadata={
                    **({"display_name": document["selector"]["name"]}
                       if document["selector"]["kind"] == "named" else {}),
                    "artifact_kind": "vme_project_render",
                    "technical_validation": "ffprobe_video_audio_passed",
                    "perceptual_review": "not_run",
                },
                cancel_check=cancellation.is_set,
            )
        except ProductArtifactConflict:
            # Equal bytes retain their original immutable creation metadata.
            # Bind this execution through its own receipt and references below.
            # Only duplicates pay for a second streaming hash.
            artifact_id = "sha256:" + _hash_file(output, cancel_check=cancellation.is_set)
            if self.artifacts.get(artifact_id) is None:
                raise
            output_manifest = self.artifacts.verify(artifact_id, cancel_check=cancellation.is_set)
            if output_manifest.media_type != "video/mp4" or output_manifest.size_bytes != output.stat().st_size:
                raise ProductArtifactConflict("existing render content has incompatible artifact metadata")
        persistence_fence.output_cas_committed = True
        # The output CAS commit is the persistence point of no return. From
        # here, finish the small receipt/reference/terminal transaction even
        # if cancellation arrives, so no committed output is hidden behind a
        # cancelled operation. Failures remain recoverable/indeterminate.
        receipt = {
            "schema_version": 1,
            "service": "vme.render",
            "operation_id": document["operation_id"],
            "project_sha256": document["project_sha256"],
            "plan": dict(descriptor),
            "input_artifact_ids": list(input_ids),
            "dependency_artifact_ids": list(parent_ids),
            "output": {
                key: value
                for key, value in output_manifest.as_dict().items()
                if key != "relative_path"
            },
            "output_probe": dict(output_probe),
            "render_process": (
                None if process_result is None else self._public_process(process_result)
            ),
            "probe_processes": [self._public_process(item) for item in probe_results],
            "h2_governed": True,
            "contained": bool(
                self.process_runner is not None
                and self.process_runner.containment is not None
            ),
            "cas_persisted": True,
            "gpu_used": bool(descriptor.get("gpu_required", False)),
            "perceptual_review": "not_run",
        }
        receipt_manifest = self.artifacts.put_bytes(
            _canonical_bytes(receipt),
            media_type="application/vnd.agent-rocko.vme-render-receipt+json",
            producer="agent-rocko.vme.render",
            operation_id=str(document["operation_id"]),
            job_id="vme-render:" + str(document["operation_id"]),
            parent_artifact_ids=(output_manifest.artifact_id,),
            provenance={
                "service": "vme.render",
                "project_sha256": document["project_sha256"],
                "plan_sha256": descriptor["plan_sha256"],
            },
            metadata={"document_kind": "processing_receipt"},
        )
        for artifact, purpose in (
            (output_manifest, "vme.render.output"),
            (receipt_manifest, "vme.render.receipt"),
        ):
            self.artifacts.add_reference(
                ProductArtifactReference(
                    reference_id=(
                        "vme-render:"
                        + hashlib.sha256(
                            f"{document['operation_id']}\0{artifact.artifact_id}".encode(
                                "utf-8"
                            )
                        ).hexdigest()[:32]
                    ),
                    artifact_id=artifact.artifact_id,
                    owner_kind="operation",
                    owner_id=str(document["operation_id"]),
                    purpose=purpose,
                    created_at_ns=snapshot.created_at_ns,
                    retain_until_ns=None,
                )
            )
        result = {
            "operation_id": document["operation_id"],
            "project": {
                "selector": dict(document["selector"]),
                "revision": document["project_revision"],
                "change_token": document["project_change_token"],
                "sha256": document["project_sha256"],
            },
            "plan": dict(descriptor),
            "output_artifact": {
                key: value
                for key, value in output_manifest.as_dict().items()
                if key != "relative_path"
            },
            "processing_receipt_artifact_id": receipt_manifest.artifact_id,
            "input_artifact_ids": list(input_ids),
            "dependency_artifact_ids": list(parent_ids),
            "technical_validation": {
                "valid": True,
                "video_stream_count": output_probe["video_stream_count"],
                "audio_stream_count": output_probe["audio_stream_count"],
                "size_bytes": output_probe["size_bytes"],
            },
            "output_facts": media_probe_facts(output_probe),  # Source238: what the host measured
            "perceptual_review": {"status": "not_run"},
        }
        return self.operations.transition(
            snapshot,
            "completed",
            result=result,
            artifact_ids=(output_manifest.artifact_id, receipt_manifest.artifact_id),
        )

    def render(
        self,
        selector: Mapping[str, str],
        *,
        expected_revision: int | None,
        expected_change_token: str | None,
        operation_id: str,
        owner_id: str,
        idempotency_key: str,
        request_cancellation: CancellationSignal | None = None,
        deadline_monotonic_ns: int | None = None,
        chat_delivery_origin: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        if _OPERATION_ID.fullmatch(operation_id) is None:
            raise ValueError("operation_id must be a bounded opaque identifier")
        self._require_accepting()
        preflight_cancellation = _CombinedCancellation(
            threading.Event(), request_cancellation, deadline_monotonic_ns
        )
        analysis = self.analyze(
            selector,
            expected_revision=expected_revision,
            expected_change_token=expected_change_token,
            cancel_check=preflight_cancellation.is_set,
        )
        if not analysis["execution_ready"]:
            raise VmeRenderConflict(
                "VME project render is blocked: "
                + ", ".join(analysis["availability"]["blockers"])
            )
        identity = analysis["project"]
        request_sha256 = _canonical_hash(
            {
                "selector": identity["selector"],
                "revision": identity["revision"],
                "change_token": identity["change_token"],
                "project_sha256": identity["project_sha256"],
                "dependency_artifact_ids": list(
                    analysis["dependency_artifact_ids"]
                ),
            }
        )
        if preflight_cancellation.is_set():
            raise VmeRenderRuntimeError("VME render admission was cancelled")
        project = copy.deepcopy(analysis["project_document"])
        with self._condition:
            if not self._accepting:
                raise VmeRenderRuntimeError("VME render runtime is shutting down")
            if self._worker_failure_type is not None:
                raise VmeRenderRuntimeError("VME render worker is unavailable")
            reserved, fresh = self.operations.reserve(
                operation_id=operation_id,
                owner_id=owner_id,
                idempotency_key=idempotency_key,
                request_sha256=request_sha256,
                selector=identity["selector"],
                project_sha256=identity["project_sha256"],
                project_revision=identity["revision"],
                project_change_token=identity["change_token"],
                input_artifact_ids=analysis["input_artifact_ids"],
                dependency_artifact_ids=analysis["dependency_artifact_ids"],
                estimated_working_bytes=analysis["estimated_working_bytes"],
                chat_delivery_origin=chat_delivery_origin,
            )
            if not fresh:
                return self.operations.project(reserved)
            try:
                self._acquire_input_references(reserved)
            except Exception:
                self.operations.transition(
                    reserved,
                    "failed",
                    failure_code="vme.render.input_reference_failed",
                )
                raise
            if self._admitted_count_locked() >= VME_RENDER_ADMITTED_CAPACITY:
                self.operations.transition(
                    reserved,
                    "failed",
                    failure_code="vme.render.queue_capacity_exceeded",
                )
                raise VmeRenderCapacity(
                    "VME render queue is full; cancel or wait for an admitted job"
                )
            try:
                self._ensure_worker_locked()
                queued = self.operations.mark_execution_phase(
                    reserved,
                    "queued",
                )
            except Exception:
                latest = self.operations.store.load(reserved.document_id)
                if latest.document.get("state") not in _TERMINAL_STATES:
                    self.operations.transition(
                        latest,
                        "failed",
                        failure_code="vme.render.queue_admission_failed",
                    )
                raise
            item = _VmeRenderWorkItem(
                operation_id,
                queued.revision,
                "render",
                project,
                VideoEncoding(analysis["availability"]["encoding"]["encoder"], analysis["availability"]["encoding"]["device_uuid"], analysis["availability"]["encoding"]["fallback_reason"]),
            )
            self._queued[operation_id] = item
            self._queue.append(item)
            self._condition.notify_all()
            return self.operations.project(queued)

    def _execute(
        self,
        reserved: JobDocumentSnapshot,
        project: Mapping[str, Any],
        *,
        request_cancellation: CancellationSignal | None,
        deadline_monotonic_ns: int | None,
        _claimed_event: threading.Event | None = None,
        encoding: VideoEncoding | None = None,
    ) -> dict[str, Any]:
        operation_id = str(reserved.document["operation_id"])
        local = threading.Event() if _claimed_event is None else _claimed_event
        cancellation = _CombinedCancellation(
            local, request_cancellation, deadline_monotonic_ns
        )
        with self._condition:
            if _claimed_event is None:
                if operation_id in self._active:
                    raise VmeRenderConflict("VME render operation is already active")
                latest = self.operations.store.load(reserved.document_id)
                if latest.revision != reserved.revision:
                    if latest.document.get("state") in _TERMINAL_STATES:
                        return self.operations.project(latest)
                    raise VmeRenderConflict(
                        "VME render operation changed before active ownership"
                    )
                self._active[operation_id] = local
            elif self._active.get(operation_id) is not local:
                raise VmeRenderConflict("VME render worker lost active ownership")
        output, work = self._temporary_paths(operation_id)
        current = reserved
        process_result: ResourceGovernedNativeProcessResult | None = None
        probe_results: list[ResourceGovernedNativeProcessResult] = []
        preserve_output = False
        stage = "preflight"
        execution_error: BaseException | None = None
        persistence_fence = _PersistenceFence()
        try:
            availability = self.availability()
            if not availability["available"]:
                raise VmeRenderRuntimeError(
                    "VME render runtime is unavailable: "
                    + ", ".join(availability["blockers"])
                )
            ffmpeg = _binary(self.ffmpeg_executable)
            ffprobe = _binary(self.ffprobe_executable)
            if ffmpeg is None or ffprobe is None or self.process_runner is None:
                raise VmeRenderRuntimeError("VME native media tools are unavailable")
            if cancellation.is_set():
                current = self.operations.transition(
                    current,
                    "cancelled",
                    failure_code="vme.render.cancelled_before_probe",
                )
                return self.operations.project(current)
            if (
                output.exists()
                or output.is_symlink()
                or work.exists()
                or work.is_symlink()
            ):
                current = self.operations.transition(
                    current,
                    "indeterminate",
                    failure_code="vme.render.preexisting_temporary_state",
                )
                return self.operations.project(current)
            sources: dict[str, Path] = {}
            probes: dict[str, VmeMediaProbe] = {}
            artifact_paths: dict[str, Path] = {}
            probe_cache: dict[
                str, tuple[dict[str, Any], ResourceGovernedNativeProcessResult]
            ] = {}
            media_by_id = {
                str(media["media_id"]): media for media in project["media_bin"]
            }
            referenced_media_ids = referenced_vme_media_ids(project)
            verified_source_manifests: dict[str, Any] = {}
            for media_id in referenced_media_ids:
                media = media_by_id.get(media_id)
                if media is None:
                    raise VmeRenderRuntimeError(
                        f"VME timeline references unregistered media {media_id}"
                    )
                artifact_id = str(media["artifact_id"])
                source = artifact_paths.get(artifact_id)
                if source is None:
                    manifest, source = self._artifact_path(
                        artifact_id, cancel_check=cancellation.is_set
                    )
                    artifact_paths[artifact_id] = source
                    verified_source_manifests[artifact_id] = manifest
                sources[media_id] = source
            beat_attachments = load_vme_beat_attachments(
                project,
                self.artifacts,
                cancel_check=cancellation.is_set,
                verified_source_manifests=verified_source_manifests,
            )
            tts_sidecars = collect_vme_tts_sidecars(project)
            for sidecar in tts_sidecars:
                manifest = verified_source_manifests.get(sidecar.artifact_id)
                if manifest is None:
                    manifest = self.artifacts.verify(
                        sidecar.artifact_id, cancel_check=cancellation.is_set
                    )
                    verified_source_manifests[sidecar.artifact_id] = manifest
                validate_vme_tts_sidecar_manifest(sidecar, manifest)
            execution_dependencies = tuple(
                dict.fromkeys(
                    (
                        *tuple(current.document.get("input_artifact_ids") or ()),
                        *beat_attachments.dependency_artifact_ids,
                        *(sidecar.artifact_id for sidecar in tts_sidecars),
                    )
                )
            )
            expected_execution_dependencies = tuple(
                current.document.get(
                    "dependency_artifact_ids",
                    current.document.get("input_artifact_ids") or (),
                )
            )
            if execution_dependencies != expected_execution_dependencies:
                raise VmeRenderConflict(
                    "verified VME dependencies changed after reservation"
                )
            for index, media_id in enumerate(referenced_media_ids):
                media = media_by_id.get(media_id)
                if media is None:
                    raise VmeRenderRuntimeError(
                        f"VME timeline references unregistered media {media_id}"
                    )
                artifact_id = str(media["artifact_id"])
                source = sources[media_id]
                cached = probe_cache.get(artifact_id)
                if cached is None:
                    cached = self._probe(
                        ffprobe,
                        source,
                        operation_id=operation_id,
                        stage=f"input-{index}",
                        attempt=int(current.document["attempt"]),
                        cancellation=cancellation,
                    )
                    probe_cache[artifact_id] = cached
                    probe_results.append(cached[1])
                probes[media_id] = self._vme_probe(artifact_id, cached[0])
            output.parent.mkdir(parents=True, exist_ok=True)
            work.mkdir(mode=0o700)
            plan = compile_vme_ffmpeg_plan(
                project,
                source_paths=sources,
                probes=probes,
                output_path=output,
                ffmpeg_executable=str(ffmpeg),
                audio_beat_attachments=beat_attachments.attachments,
                encoding=encoding,
            )
            expected_dependencies = tuple(
                current.document.get(
                    "dependency_artifact_ids",
                    current.document.get("input_artifact_ids") or (),
                )
            )
            if plan.dependency_artifact_ids != expected_dependencies:
                raise VmeRenderConflict(
                    "compiled VME dependencies differ from verified preflight inputs"
                )
            descriptor = plan.public_descriptor()
            descriptor.update(
                executes_ffmpeg=True,
                h2_governed=True,
                contained=self.process_runner.containment is not None,
            )
            timeout_seconds = self._timeout(plan.duration_seconds)
            descriptor["timeout_seconds"] = timeout_seconds
            current = self.operations.record_plan(current, descriptor)
            auxiliary_paths: dict[str, Path] = {}
            for item in plan.auxiliary_files:
                if Path(item.filename).name != item.filename:
                    raise VmeRenderRuntimeError(
                        "compiler emitted an unsafe auxiliary filename"
                    )
                target = work / item.filename
                with target.open("xb") as stream:
                    stream.write(item.content)
                    stream.flush()
                    os.fsync(stream.fileno())
                auxiliary_paths[item.token] = target
            arguments = list(plan.materialize_arguments(auxiliary_paths))
            try:
                graph_index = arguments.index("-filter_complex")
            except ValueError as exc:
                raise VmeRenderRuntimeError(
                    "compiler omitted the filter graph"
                ) from exc
            if graph_index + 1 >= len(arguments):
                raise VmeRenderRuntimeError(
                    "compiler emitted an incomplete filter graph"
                )
            graph = arguments[graph_index + 1]
            graph_path = work / "filter-complex.txt"
            with graph_path.open("xb") as stream:
                stream.write(graph.encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
            arguments[graph_index : graph_index + 2] = [
                "-filter_complex_script",
                str(graph_path),
            ]
            if len(arguments) > MAX_VME_NATIVE_PROCESS_ARGUMENTS:
                raise VmeRenderConflict(
                    "compiled VME render exceeds the bounded native argument inventory"
                )
            if cancellation.is_set():
                current = self.operations.transition(
                    current,
                    "cancelled",
                    failure_code="vme.render.cancelled_before_ffmpeg",
                )
                return self.operations.project(current)
            stage = "ffmpeg"
            threads = self._threads(project)
            encoding_attempts = []
            encode_deadline = time.monotonic() + timeout_seconds
            while True:
                remaining = max(1, int(encode_deadline - time.monotonic()))
                try:
                    process_result = self.process_runner.run(
                        self._resource_request(
                            operation_id=operation_id, stage="ffmpeg" if not encoding_attempts and not descriptor.get("admission_rejections") else "ffmpeg-cpu-fallback",
                            attempt=int(current.document["attempt"]), threads=threads,
                            timeout_seconds=remaining, probe=False,
                            working_memory_bytes=plan.estimated_ram_bytes,
                            encoding=plan.encoding, width=project["output"]["width"], height=project["output"]["height"],
                        ),
                        tuple(arguments), cwd=self.artifacts.temporary_root, timeout_seconds=remaining,
                        cancellation=cancellation, environment_overrides={
                            "OMP_NUM_THREADS": str(threads), "OPENBLAS_NUM_THREADS": str(threads), "MKL_NUM_THREADS": str(threads),
                            **plan.encoding.environment(),
                        },
                    )
                except NativeProcessAdmissionRejected as error:
                    descriptor.setdefault("admission_rejections", []).append({
                        "encoder": plan.encoding.encoder, "reason_code": error.reason_code,
                    })
                    current = self.operations.record_plan(current, descriptor)
                    # No native effect occurred. A separate CPU admission is safe
                    # only when the saved project explicitly permits fallback.
                    if (plan.encoding.device_uuid is None
                            or not encoding_controls(project["output"])[4]
                            or error.reason_code not in {"host_pressure_vram", "insufficient_resources", "unknown_vram_device"}
                            or cancellation.is_set() or time.monotonic() >= encode_deadline):
                        raise
                    plan = plan.with_encoding(VideoEncoding(
                        fallback_reason="GPU resource admission rejected; explicit CPU fallback"))
                    arguments = list(plan.materialize_arguments(auxiliary_paths))
                    graph_index = arguments.index("-filter_complex")
                    arguments[graph_index:graph_index+2] = ["-filter_complex_script", str(graph_path)]
                    descriptor.update(plan.public_descriptor(), executes_ffmpeg=True)
                    current = self.operations.record_plan(current, descriptor)
                    continue
                encoding_attempts.append({**plan.encoding.as_dict(), "process": self._public_process(process_result)})
                # A returned result has completed containment and H2 cleanup.
                # Never retry cancellation, timeout, log-limit or uncertain cleanup.
                if (process_result.status != "failed" or plan.encoding.device_uuid is None
                        or not encoding_controls(project["output"])[4] or cancellation.is_set()
                        or time.monotonic() >= encode_deadline):
                    break
                output.unlink(missing_ok=True)
                plan = plan.with_encoding(VideoEncoding(fallback_reason="GPU render failed; explicit CPU fallback"))
                arguments = list(plan.materialize_arguments(auxiliary_paths))
                graph_index = arguments.index("-filter_complex")
                arguments[graph_index:graph_index+2] = ["-filter_complex_script", str(graph_path)]
                descriptor.update(plan.public_descriptor(), executes_ffmpeg=True, encoding_attempts=list(encoding_attempts))
                current = self.operations.record_plan(current, descriptor)
            descriptor["encoding_attempts"] = encoding_attempts
            current = self.operations.record_plan(current, descriptor)
            if process_result.status == "cancelled":
                output.unlink(missing_ok=True)
                current = self.operations.transition(
                    current, "cancelled", failure_code="vme.render.ffmpeg_cancelled"
                )
                return self.operations.project(current)
            if process_result.status != "completed":
                output.unlink(missing_ok=True)
                ffmpeg_tail = self._read_log_tail(process_result.log_path)
                failure_result = (
                    {
                        "diagnostic": {
                            "code": "vme.render.ffmpeg_" + process_result.status,
                            "returncode": process_result.returncode,
                            "ffmpeg_error_tail": ffmpeg_tail,
                        }
                    }
                    if ffmpeg_tail
                    else None
                )
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.render.ffmpeg_" + process_result.status,
                    result=failure_result,
                )
                return self.operations.project(current)
            if not output.is_file() or output.stat().st_size < 1:
                current = self.operations.transition(
                    current, "failed", failure_code="vme.render.output_missing"
                )
                return self.operations.project(current)
            preserve_output = True
            stage = "persist"
            if cancellation.is_set():
                preserve_output = False
                output.unlink(missing_ok=True)
                current = self.operations.transition(
                    current,
                    "cancelled",
                    failure_code="vme.render.cancelled_before_output_probe",
                )
                return self.operations.project(current)
            output_probe, output_probe_result = self._probe(
                ffprobe,
                output,
                operation_id=operation_id,
                stage="output",
                attempt=int(current.document["attempt"]),
                cancellation=cancellation,
            )
            probe_results.append(output_probe_result)
            current = self._persist(
                current,
                output,
                output_probe=output_probe,
                process_result=process_result,
                probe_results=tuple(probe_results),
                cancellation=cancellation,
                persistence_fence=persistence_fence,
            )
            preserve_output = False
            return self.operations.project(current)
        except BaseException as primary_error:
            execution_error = primary_error
            if (
                isinstance(
                    primary_error,
                    (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError),
                )
                and not persistence_fence.output_cas_committed
            ):
                raise
            requested_terminal_state = (
                "indeterminate"
                if persistence_fence.output_cas_committed
                else (
                    "cancelled"
                    if cancellation.is_set()
                    else ("indeterminate" if stage == "persist" else "failed")
                )
            )
            requested_failure_code = (
                "vme.render.request_cancelled"
                if requested_terminal_state == "cancelled"
                else (
                    "vme.render.persistence_indeterminate"
                    if requested_terminal_state == "indeterminate"
                    else (
                        "vme.render.preparation_failed"
                        if stage == "preflight"
                        else (
                            "vme.render.encoding_failed"
                            if stage == "ffmpeg"
                            else "vme.render.execution_failed"
                        )
                    )
                )
            )
            failure_result = None
            if requested_terminal_state in {"failed", "indeterminate"} and isinstance(primary_error, NativeProcessAdmissionRejected):
                if requested_terminal_state == "failed":
                    requested_failure_code = "vme.render.resource_admission_rejected"
                failure_result = {"diagnostic": {
                    "code": "vme.render.resource_admission_rejected",
                    "reason_code": primary_error.reason_code,
                    "guidance": (
                        "Wait for active model/Comfy work and owned cleanup to finish, then check live capacity. "
                        + ("Recover this retained output; do not submit a duplicate render."
                           if requested_terminal_state == "indeterminate"
                           else "Submit a new render only after capacity is available.")
                    ),
                }}
            if (
                requested_terminal_state == "failed"
                and stage == "preflight"
                and isinstance(primary_error, VmeSourceDurationError)
            ):
                failure_result = {"diagnostic": {
                    "code": "vme.render.source_duration_exceeded",
                    "clip_id": primary_error.clip_id,
                    "required_source_seconds": primary_error.required_source_seconds,
                    "available_source_seconds": primary_error.available_source_seconds,
                    "guidance": (
                        "Shorten this clip's source range to the available duration. "
                        "Use separate valid copies if the timeline needs repetition, "
                        "then review the changed project before retrying."
                    ),
                }}
            terminal_record_phase = "load"
            try:
                latest = self.operations.store.load(current.document_id)
                if latest.document.get("state") not in _TERMINAL_STATES:
                    terminal_record_phase = "transition"
                    if requested_terminal_state == "cancelled":
                        preserve_output = False
                        latest = self.operations.transition(
                            latest,
                            "cancelled",
                            failure_code=requested_failure_code,
                        )
                    else:
                        latest = self.operations.transition(
                            latest,
                            requested_terminal_state,
                            failure_code=requested_failure_code,
                            result=failure_result,
                        )
                current = latest
            except Exception as terminal_record_error:
                primary_error.add_note(
                    "VME terminal-state recording failed during "
                    f"{terminal_record_phase} ({type(terminal_record_error).__name__}); "
                    "the durable operation state is uncertain."
                )
                if self.operation_log is not None:
                    try:
                        self.operation_log.emit(
                            level="CRITICAL",
                            event_type="vme.render.terminal_state_record_failed",
                            component="vme.render",
                            message=(
                                "VME render terminal state could not be recorded; "
                                "the original render failure remains authoritative."
                            ),
                            correlation={
                                "operation_id": operation_id,
                                "capability_id": "vme.render",
                            },
                            details={
                                "execution_stage": stage,
                                "recording_phase": terminal_record_phase,
                                "requested_terminal_state": requested_terminal_state,
                                "requested_failure_code": requested_failure_code,
                                "primary_error_type": type(primary_error).__name__,
                                "recording_error_type": type(
                                    terminal_record_error
                                ).__name__,
                                "operation_state_uncertain": True,
                                "original_failure_preserved": True,
                            },
                            outcome="indeterminate",
                            durable=True,
                        )
                    except Exception as observability_error:
                        primary_error.add_note(
                            "VME durable terminal-state failure logging also failed "
                            f"({type(observability_error).__name__})."
                        )
            raise
        finally:
            cleanup_failures: list[tuple[str, BaseException, str]] = []
            try:
                if not preserve_output:
                    try:
                        output.unlink(missing_ok=True)
                    except OSError as cleanup_error:
                        cleanup_failures.append(
                            (
                                "temporary_output",
                                cleanup_error,
                                hashlib.sha256(str(output).encode("utf-8")).hexdigest(),
                            )
                        )
                if work.exists() and work.is_dir() and not work.is_symlink():
                    try:
                        shutil.rmtree(work)
                    except OSError as cleanup_error:
                        cleanup_failures.append(
                            (
                                "work_directory",
                                cleanup_error,
                                hashlib.sha256(str(work).encode("utf-8")).hexdigest(),
                            )
                        )
            finally:
                with self._condition:
                    if self._active.get(operation_id) is local:
                        self._active.pop(operation_id, None)
                    self._condition.notify_all()

            for cleanup_target, cleanup_error, target_sha256 in cleanup_failures:
                if execution_error is not None and hasattr(execution_error, "add_note"):
                    execution_error.add_note(
                        "VME cleanup also failed for "
                        f"{cleanup_target} ({type(cleanup_error).__name__})."
                    )
                if self.operation_log is None:
                    continue
                try:
                    self.operation_log.emit(
                        level="WARNING",
                        event_type="vme.render.cleanup_failed",
                        component="vme.render",
                        message="VME render temporary-state cleanup failed.",
                        correlation={
                            "operation_id": operation_id,
                            "capability_id": "vme.render",
                        },
                        details={
                            "cleanup_target": cleanup_target,
                            "target_sha256": target_sha256,
                            "error_type": type(cleanup_error).__name__,
                        },
                        outcome="cleanup_failed",
                        durable=True,
                    )
                except Exception as observability_error:
                    if execution_error is not None and hasattr(
                        execution_error, "add_note"
                    ):
                        execution_error.add_note(
                            "VME cleanup failure logging also failed "
                            f"({type(observability_error).__name__})."
                        )

    def operation(self, operation_id: str, owner_id: str) -> dict[str, Any]:
        return self.operations.project(
            self.operations.require_owned(operation_id, owner_id)
        )

    def cancel(self, operation_id: str, owner_id: str) -> dict[str, Any]:
        committed: list[str] = []
        try:
            return self._cancel_locked(operation_id, owner_id, committed)
        finally:
            if committed:
                # Outside the condition: the committed cancelled revision fences out
                # every later claim, so nothing can recreate these temporaries.
                self._discard_terminal_temporaries(operation_id, trigger="cancel")

    def _cancel_locked(
        self, operation_id: str, owner_id: str, committed: list[str]
    ) -> dict[str, Any]:
        with self._condition:
            snapshot = self.operations.require_owned(operation_id, owner_id)
            if snapshot.document.get("state") in _TERMINAL_STATES:
                return self.operations.project(snapshot)
            queued_item = self._queued.get(operation_id)
            if queued_item is not None:
                latest = self.operations.require_owned(operation_id, owner_id)
                if latest.document.get("state") in _TERMINAL_STATES:
                    return self.operations.project(latest)
                cancelled = self.operations.transition(
                    latest,
                    "cancelled",
                    failure_code=(
                        "vme.render.recovery_cancelled_before_start"
                        if queued_item.kind == "recover"
                        else "vme.render.cancelled_before_start"
                    ),
                )
                committed.append(operation_id)
                self._queued.pop(operation_id, None)
                try:
                    self._queue.remove(queued_item)
                except ValueError as exc:
                    self._worker_failure_type = type(exc).__name__
                    self._accepting = False
                    raise VmeRenderRuntimeError(
                        "VME render queue ownership became inconsistent"
                    ) from exc
                self._condition.notify_all()
                return self.operations.project(cancelled)
            event = self._active.get(operation_id)
            if event is not None:
                event.set()
                latest = self.operations.require_owned(operation_id, owner_id)
                if latest.document.get("state") in _TERMINAL_STATES:
                    return self.operations.project(latest)
                result = self.operations.project(latest)
                result["cancellation_requested"] = True
                return result
            latest = self.operations.require_owned(operation_id, owner_id)
            if latest.document.get("state") in _TERMINAL_STATES:
                return self.operations.project(latest)
            cancelled = self.operations.transition(
                latest,
                "cancelled",
                failure_code="vme.render.cancelled_while_inactive",
            )
            committed.append(operation_id)
            self._condition.notify_all()
            return self.operations.project(cancelled)

    def recover(
        self,
        operation_id: str,
        owner_id: str,
        *,
        request_cancellation: CancellationSignal | None = None,
        deadline_monotonic_ns: int | None = None,
    ) -> dict[str, Any]:
        request_state = _CombinedCancellation(
            threading.Event(), request_cancellation, deadline_monotonic_ns
        )
        if request_state.is_set():
            raise VmeRenderRuntimeError("VME render recovery admission was cancelled")
        with self._condition:
            if not self._accepting:
                raise VmeRenderRuntimeError("VME render runtime is shutting down")
            if self._worker_failure_type is not None:
                raise VmeRenderRuntimeError("VME render worker is unavailable")
            snapshot = self.operations.require_owned(operation_id, owner_id)
            latest = self.operations.store.load(snapshot.document_id)
            if latest.revision != snapshot.revision:
                if latest.document.get("state") in _TERMINAL_STATES:
                    return self.operations.project(latest)
                raise VmeRenderConflict(
                    "VME render operation changed before recovery admission"
                )
            snapshot = latest
            if snapshot.document.get("state") in _TERMINAL_STATES:
                return self.operations.project(snapshot)
            phase = snapshot.document.get("execution_phase")
            if phase in {"recovery_queued", "recovering"}:
                return self.operations.project(snapshot)
            if phase in {"queued", "running"} or operation_id in self._active:
                raise VmeRenderConflict("VME render operation is already active")
            if phase != "recovery_required":
                snapshot = self.operations.transition(
                    snapshot,
                    "indeterminate",
                    failure_code="vme.render.explicit_recovery_required",
                )
            if self._admitted_count_locked() >= VME_RENDER_ADMITTED_CAPACITY:
                raise VmeRenderCapacity(
                    "VME render queue is full; cancel or wait before recovery"
                )
            self._ensure_worker_locked()
            queued = self.operations.mark_execution_phase(
                snapshot,
                "recovery_queued",
            )
            item = _VmeRenderWorkItem(
                operation_id,
                queued.revision,
                "recover",
                None,
            )
            self._queued[operation_id] = item
            self._queue.append(item)
            self._condition.notify_all()
            return self.operations.project(queued)

    def _recover_execute(
        self,
        snapshot: JobDocumentSnapshot,
        *,
        request_cancellation: CancellationSignal | None,
        deadline_monotonic_ns: int | None,
        _claimed_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        operation_id = str(snapshot.document["operation_id"])
        local = threading.Event() if _claimed_event is None else _claimed_event
        with self._condition:
            if _claimed_event is None:
                if operation_id in self._active:
                    raise VmeRenderConflict("VME render operation is already active")
                latest = self.operations.store.load(snapshot.document_id)
                if latest.revision != snapshot.revision:
                    if latest.document.get("state") in _TERMINAL_STATES:
                        return self.operations.project(latest)
                    raise VmeRenderConflict(
                        "VME render operation changed before recovery ownership"
                    )
                snapshot = latest
                self._active[operation_id] = local
            elif self._active.get(operation_id) is not local:
                raise VmeRenderConflict("VME recovery worker lost active ownership")
        output, work = self._temporary_paths(operation_id)
        discard_output = False
        recovery_error: BaseException | None = None
        cancellation = _CombinedCancellation(
            local, request_cancellation, deadline_monotonic_ns
        )
        persistence_fence = _PersistenceFence()
        stage = "preflight"
        try:
            if not output.is_file():
                current = self.operations.transition(
                    snapshot,
                    "indeterminate",
                    failure_code="vme.render.output_not_recoverable",
                )
                return self.operations.project(current)
            descriptor = snapshot.document.get("plan_descriptor")
            if not _recorded_encode_completed(descriptor):
                # The file is kept; without a recorded finished encode it may be cut short.
                current = self.operations.transition(
                    snapshot,
                    "indeterminate",
                    failure_code="vme.render.output_not_recoverable",
                    result={"diagnostic": {
                        "code": "vme.render.output_not_recoverable",
                        "reason_code": "encode_completion_not_recorded",
                        "guidance": (
                            "The kept video was not imported: there is no record that its encode "
                            "finished, so it may be cut short. The file is kept. Render the "
                            "project again for a complete video."
                        ),
                    }},
                )
                return self.operations.project(current)
            ffprobe = _binary(self.ffprobe_executable)
            if ffprobe is None or self.process_runner is None:
                raise VmeRenderRuntimeError("VME recovery probe is unavailable")
            if cancellation.is_set():
                cancelled = self.operations.transition(
                    snapshot,
                    "cancelled",
                    failure_code="vme.render.recovery_cancelled",
                )
                discard_output = True
                return self.operations.project(cancelled)
            snapshot = self.operations.begin_recovery(snapshot)
            stage = "probe"
            probe, probe_result = self._probe(
                ffprobe,
                output,
                operation_id=operation_id,
                stage="recovery-output",
                attempt=int(snapshot.document.get("recovery_attempt", 1)),
                cancellation=cancellation,
            )
            if cancellation.is_set():
                cancelled = self.operations.transition(
                    snapshot,
                    "cancelled",
                    failure_code="vme.render.recovery_cancelled",
                )
                discard_output = True
                return self.operations.project(cancelled)
            refusal = _recovery_duration_refusal(descriptor, probe)
            if refusal is not None:
                current = self.operations.transition(
                    snapshot,
                    "indeterminate",
                    failure_code="vme.render.output_not_recoverable",
                    result={"diagnostic": {
                        "code": "vme.render.output_not_recoverable",
                        **refusal,
                        "guidance": (
                            "The kept video was not imported: it is shorter than the planned "
                            "length, so it may be cut short. The file is kept. Render the project "
                            "again for a complete video."
                        ),
                    }},
                )
                return self.operations.project(current)
            stage = "persist"
            completed = self._persist(
                snapshot,
                output,
                output_probe=probe,
                process_result=None,
                probe_results=(probe_result,),
                cancellation=cancellation,
                persistence_fence=persistence_fence,
            )
            discard_output = True
            return self.operations.project(completed)
        except BaseException as error:
            recovery_error = error
            if (
                isinstance(
                    error,
                    (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError),
                )
                and not persistence_fence.output_cas_committed
            ):
                raise
            requested_state = (
                "indeterminate"
                if persistence_fence.output_cas_committed
                else "cancelled"
                if cancellation.is_set()
                else "indeterminate"
            )
            failure_code = (
                "vme.render.recovery_cancelled"
                if requested_state == "cancelled"
                else (
                    "vme.render.recovery_persistence_indeterminate"
                    if stage == "persist"
                    else "vme.render.recovery_indeterminate"
                )
            )
            failure_result = None
            if requested_state == "indeterminate" and isinstance(error, NativeProcessAdmissionRejected):
                failure_result = {"diagnostic": {
                    "code": "vme.render.resource_admission_rejected",
                    "reason_code": error.reason_code,
                    "guidance": (
                        "Wait for active model/Comfy work and owned cleanup to finish, then check live capacity. "
                        "Recover this retained output; do not submit a duplicate render."
                    ),
                }}
            recording_phase = "load"
            try:
                latest = self.operations.store.load(snapshot.document_id)
                if latest.document.get("state") not in _TERMINAL_STATES:
                    recording_phase = "transition"
                    latest = self.operations.transition(
                        latest,
                        requested_state,
                        failure_code=failure_code,
                        result=failure_result,
                    )
                if latest.document.get("state") in {"completed", "cancelled"}:
                    discard_output = True
            except Exception as recording_error:
                if hasattr(error, "add_note"):
                    error.add_note(
                        "VME recovery terminal-state recording failed during "
                        f"{recording_phase} ({type(recording_error).__name__}); "
                        "the durable operation state is uncertain."
                    )
                if self.operation_log is not None:
                    try:
                        self.operation_log.emit(
                            level="CRITICAL",
                            event_type="vme.render.terminal_state_record_failed",
                            component="vme.render",
                            message=(
                                "VME render recovery state could not be recorded; "
                                "the original recovery failure remains authoritative."
                            ),
                            correlation={
                                "operation_id": operation_id,
                                "capability_id": "vme.render",
                            },
                            details={
                                "execution_stage": "recovery-" + stage,
                                "recording_phase": recording_phase,
                                "requested_terminal_state": requested_state,
                                "requested_failure_code": failure_code,
                                "primary_error_type": type(error).__name__,
                                "recording_error_type": type(recording_error).__name__,
                                "operation_state_uncertain": True,
                                "original_failure_preserved": True,
                            },
                            outcome="indeterminate",
                            durable=True,
                        )
                    except Exception as observability_error:
                        if hasattr(error, "add_note"):
                            error.add_note(
                                "VME recovery terminal-state failure logging also "
                                f"failed ({type(observability_error).__name__})."
                            )
            raise
        finally:
            cleanup_failures: list[tuple[str, BaseException, str]] = []
            try:
                if discard_output:
                    try:
                        output.unlink(missing_ok=True)
                    except Exception as cleanup_error:
                        cleanup_failures.append(
                            (
                                "recovery_output",
                                cleanup_error,
                                hashlib.sha256(str(output).encode("utf-8")).hexdigest(),
                            )
                        )
                try:
                    work_metadata = work.lstat()
                except FileNotFoundError:
                    work_metadata = None
                except Exception as cleanup_error:
                    cleanup_failures.append(
                        (
                            "recovery_work_directory",
                            cleanup_error,
                            hashlib.sha256(str(work).encode("utf-8")).hexdigest(),
                        )
                    )
                    work_metadata = None
                if work_metadata is not None:
                    try:
                        if stat.S_ISDIR(work_metadata.st_mode) and not (
                            hasattr(work, "is_junction") and work.is_junction()
                        ):
                            shutil.rmtree(work)
                        elif stat.S_ISDIR(work_metadata.st_mode):
                            work.rmdir()
                        else:
                            work.unlink()
                    except Exception as cleanup_error:
                        cleanup_failures.append(
                            (
                                "recovery_work_directory",
                                cleanup_error,
                                hashlib.sha256(str(work).encode("utf-8")).hexdigest(),
                            )
                        )
            finally:
                with self._condition:
                    if self._active.get(operation_id) is local:
                        self._active.pop(operation_id, None)
                    self._condition.notify_all()

            for cleanup_target, cleanup_error, target_sha256 in cleanup_failures:
                if recovery_error is not None and hasattr(recovery_error, "add_note"):
                    recovery_error.add_note(
                        "VME recovery cleanup also failed for "
                        f"{cleanup_target} ({type(cleanup_error).__name__})."
                    )
                if self.operation_log is None:
                    continue
                try:
                    self.operation_log.emit(
                        level="WARNING",
                        event_type="vme.render.cleanup_failed",
                        component="vme.render",
                        message="VME render recovery temporary-state cleanup failed.",
                        correlation={
                            "operation_id": operation_id,
                            "capability_id": "vme.render",
                        },
                        details={
                            "cleanup_target": cleanup_target,
                            "target_sha256": target_sha256,
                            "error_type": type(cleanup_error).__name__,
                        },
                        outcome="cleanup_failed",
                        durable=True,
                    )
                except Exception as observability_error:
                    if recovery_error is not None and hasattr(
                        recovery_error, "add_note"
                    ):
                        recovery_error.add_note(
                            "VME recovery cleanup logging also failed "
                            f"({type(observability_error).__name__})."
                        )

    def shutdown(
        self,
        *,
        timeout_seconds: float = VME_RENDER_SHUTDOWN_TIMEOUT_SECONDS,
    ) -> Mapping[str, Any]:
        """Close admission, cancel owned work, and prove the worker stopped."""

        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(float(timeout_seconds))
            or not 0.0 <= float(timeout_seconds) <= 60.0
        ):
            raise ValueError("timeout_seconds must be between 0 and 60")
        deadline = time.monotonic() + float(timeout_seconds)
        transition_failures: list[str] = []
        cancelled_queued: list[str] = []
        released_recovery: list[str] = []
        shutdown_errors: list[tuple[str, Exception]] = []  # Written after the lock is released.
        with self._condition:
            self._accepting = False
            queued_items = tuple(self._queued.values())
            for item in queued_items:
                try:
                    snapshot = self.operations.store.load(
                        self.operations._document_id(item.operation_id)
                    )
                    if snapshot.document.get("state") in _TERMINAL_STATES:
                        continue
                    if item.kind == "recover":
                        self.operations.transition(
                            snapshot,
                            "indeterminate",
                            failure_code="vme.render.shutdown_before_recovery",
                        )
                        released_recovery.append(item.operation_id)
                    else:
                        self.operations.transition(
                            snapshot,
                            "cancelled",
                            failure_code="vme.render.shutdown_before_start",
                        )
                        cancelled_queued.append(item.operation_id)
                except Exception as error:
                    shutdown_errors.append((item.operation_id, error))
                    transition_failures.append(item.operation_id)
            self._queued.clear()
            self._queue.clear()
            active_ids = tuple(sorted(self._active))
            for cancellation in self._active.values():
                cancellation.set()
            worker = self._worker
            self._condition.notify_all()
        for operation_id, error in shutdown_errors:
            note_failure(
                "vme.render_shutdown_stop_failed",
                "A queued render could not be marked stopped while AR was shutting down, "
                "so its saved state is uncertain.",
                component="vme_render_runtime",
                error=error,
                code="vme.render.shutdown_transition_failed",
                correlation={"operation_id": operation_id},
                log=self.operation_log,
            )

        if worker is not None:
            if worker is threading.current_thread():
                transition_failures.append("worker-self-join")
            else:
                worker.join(timeout=max(0.0, deadline - time.monotonic()))
        with self._condition:
            # Request-thread work (encoder probes, direct renders) leaves _active in its
            # own finally and notifies; wait for that drain on the shared deadline.
            while self._active and "worker-self-join" not in transition_failures:
                for cancellation in self._active.values():
                    cancellation.set()
                active_ids = tuple(sorted(set(active_ids) | set(self._active)))
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    break
                self._condition.wait(timeout=remaining)
            queued_survivors = tuple(sorted(self._queued))
            active_survivors = tuple(sorted(self._active))
            worker_alive = bool(worker is not None and worker.is_alive())
            worker_failure_type = self._worker_failure_type
        if (
            transition_failures
            or queued_survivors
            or active_survivors
            or worker_alive
            or worker_failure_type is not None
        ):
            raise VmeRenderRuntimeError(
                "VME render shutdown left in-process work or uncertain durable state"
            )
        return {
            "accepting": False,
            "queued_cancelled_operation_ids": sorted(cancelled_queued),
            "queued_recovery_released_operation_ids": sorted(released_recovery),
            "cancellation_requested_operation_ids": list(active_ids),
            "queued_survivors": [],
            "active_survivors": [],
            "worker_alive": False,
            "clean": True,
        }


@dataclass
class VmeRenderShutdownParticipant:
    """Stop the VME render worker before creative resources are finalized."""

    runtime: VmeProjectRenderRuntime
    timeout_seconds: float = VME_RENDER_SHUTDOWN_TIMEOUT_SECONDS
    participant_id: str = "resource-analysis-vme-render"

    def __post_init__(self) -> None:
        if not isinstance(self.runtime, VmeProjectRenderRuntime):
            raise TypeError("runtime must be VmeProjectRenderRuntime")

    def stop(self) -> Mapping[str, Any]:
        return self.runtime.shutdown(timeout_seconds=self.timeout_seconds)


__all__ = [
    "MAX_VME_RENDER_PROBE_BYTES",
    "MAX_VME_RENDER_TIMEOUT_SECONDS",
    "VME_RENDER_ADMITTED_CAPACITY",
    "VME_RENDER_OPERATION_PROFILE",
    "VME_RENDER_OPERATION_SCHEMA",
    "VME_RENDER_OPERATION_SCHEMA_VERSION",
    "VME_RENDER_TEMPORARY_HEADROOM_BYTES",
    "VME_RENDER_QUEUE_CAPACITY",
    "VME_RENDER_SHUTDOWN_TIMEOUT_SECONDS",
    "VME_RENDER_WORKER_COUNT",
    "VmeProjectRenderRuntime",
    "VmeRenderCapacity",
    "VmeRenderConflict",
    "VmeRenderInputMissing",
    "VmeRenderOperationAuthority",
    "VmeRenderRuntimeError",
    "VmeRenderShutdownParticipant",
]
