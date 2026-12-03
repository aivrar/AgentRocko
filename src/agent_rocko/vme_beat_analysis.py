"""Durable artifact-native VME beat analysis on the unified AR ingress.

Remote callers provide immutable artifact and operation identities, never
paths, executables, commands, or filter expressions.  AR owns one fixed
FFmpeg decode command through the existing H2-governed contained native
runner, performs the bounded deterministic onset pass in-process, and commits
the beat map and processing receipt to CAS.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from .model_provider import CancellationSignal

from vme_core.audio_beat_analysis import (
    AudioBeatAnalysisCancelled,
    AudioBeatAnalysisError,
    BEAT_ANALYSIS_BACKEND,
    BEAT_ANALYSIS_ENGINE_VERSION,
    BEAT_ANALYSIS_MAX_SECONDS,
    BEAT_ANALYSIS_SAMPLE_RATE,
    analyze_f32le_stream,
    normalize_audio_beat_settings,
)
from vme_core.manual_beat_map import (
    MAX_MANUAL_BEAT_MAP_EVENTS,
    ManualBeatMapError,
    build_manual_beat_map,
)

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceStreamEvent,
)
from .global_resource_broker import GlobalResourceBrokerConflict, GlobalResourceLeaseRejected
from .creative_resource_leases import (
    CreativeResourceAdmissionRejected,
    CreativeResourceLeaseAuthority,
    CreativeResourceLeaseError,
    CreativeResourceRecordCheck,
    creative_activity_id,
    creative_resource_request,
)
from .job_document_operation_projection import (
    JobDocumentOperationProfile,
    JobDocumentOperationSource,
    restore_job_document_operation_sources,
)
from .job_document_store import (
    DurableJobDocumentStore,
    JobDocumentConflict,
    JobDocumentSnapshot,
    MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
)
from .log_failure_note import note_failure
from .operation_debug_log import OperationDebugLog
from .product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactError,
    ProductArtifactReference,
    ProductArtifactStore,
)
from .product_operation_contracts import (
    ProductEventPage,
    ProductOperationProjectionDirectory,
    normalize_product_idempotency_key,
)
from .product_operation_identity import ProductOperationIdentityConflict
from .resource_contracts import ResourceVector
from .resource_governed_native_process import (
    ResourceGovernedNativeProcessResult,
    ResourceGovernedNativeProcessRunner,
)


VME_BEAT_OPERATION_SCHEMA = "creator.vme.beat-analysis-operation"
VME_BEAT_OPERATION_SCHEMA_VERSION = 1
VME_BEAT_OPERATION_PROFILE = JobDocumentOperationProfile(
    document_schema=VME_BEAT_OPERATION_SCHEMA,
    document_schema_version=VME_BEAT_OPERATION_SCHEMA_VERSION,
    document_id_prefix="vme-beats:",
    source_authority="vme.beats",
    mode="job",
)
VME_BEAT_MAX_SOURCE_BYTES = 8 * 1024 * 1024 * 1024
VME_BEAT_MAX_PCM_BYTES = BEAT_ANALYSIS_MAX_SECONDS * BEAT_ANALYSIS_SAMPLE_RATE * 4
VME_BEAT_TIMEOUT_SECONDS = 360
VME_BEAT_SHUTDOWN_TIMEOUT_SECONDS = 15.0
VME_BEAT_MAP_MEDIA_TYPE = "application/vnd.agent-rocko.vme-beat-map+json"
VME_BEAT_RECEIPT_MEDIA_TYPE = (
    "application/vnd.agent-rocko.vme-beat-analysis-receipt+json"
)

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")
_TERMINAL_STATES = frozenset({"completed", "failed", "cancelled"})
_FIXED_FREQUENCY_FILTER_ARGUMENTS = {
    "full": (),
    "low": ("-af", "lowpass=f=220"),
    "mid": ("-af", "highpass=f=200,lowpass=f=2500"),
    "high": ("-af", "highpass=f=2500"),
}


class VmeBeatAnalysisRuntimeError(RuntimeError):
    """The managed decoder, durable state, or artifact transaction failed."""


class VmeBeatAnalysisConflict(VmeBeatAnalysisRuntimeError):
    """An immutable operation identity or recovery fence conflicted."""


class _CombinedCancellation:
    def __init__(
        self,
        local: threading.Event,
        request: CancellationSignal | None,
        deadline_monotonic_ns: int | None,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
    ) -> None:
        self.local = local
        self.request = request
        self.deadline_monotonic_ns = deadline_monotonic_ns
        self.monotonic_ns = monotonic_ns

    def deadline_expired(self) -> bool:
        return bool(
            self.deadline_monotonic_ns is not None
            and self.monotonic_ns() >= self.deadline_monotonic_ns
        )

    def is_set(self) -> bool:
        return bool(
            self.local.is_set()
            or (self.request is not None and self.request.is_set())
            or self.deadline_expired()
        )

    def remaining_seconds(self, maximum: float) -> float:
        if self.deadline_monotonic_ns is None:
            return maximum
        remaining = (self.deadline_monotonic_ns - self.monotonic_ns()) / 1e9
        return max(0.1, min(maximum, remaining))


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _canonical_bytes(value: Any, *, maximum: int = 6 * 1024 * 1024) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("VME beat data must be finite JSON") from exc
    if not encoded or len(encoded) > maximum:
        raise ValueError("VME beat data exceeds its JSON limit")
    return encoded


def _canonical_hash(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value, maximum=1024 * 1024)).hexdigest()


def _is_junction(path: Path) -> bool:
    checker = getattr(os.path, "isjunction", None)
    return bool(checker is not None and checker(path))


def _real_parent_chain(path: Path, *, stop: Path | None = None) -> bool:
    current = path
    while True:
        try:
            mode = current.lstat().st_mode
        except OSError:
            return False
        if stat.S_ISLNK(mode) or _is_junction(current):
            return False
        if stop is not None and current == stop:
            return stat.S_ISDIR(mode)
        parent = current.parent
        if parent == current:
            return stop is None
        if not stat.S_ISDIR(mode):
            return False
        current = parent


def _binary(value: str) -> Path | None:
    resolved = shutil.which(value)
    if resolved is None:
        candidate = Path(value)
        if not candidate.is_file():
            return None
        resolved = str(candidate)
    unresolved = Path(resolved).absolute()
    try:
        mode = unresolved.lstat().st_mode
    except OSError:
        return None
    if (
        stat.S_ISLNK(mode)
        or _is_junction(unresolved)
        or not stat.S_ISREG(mode)
        or not _real_parent_chain(unresolved.parent)
    ):
        return None
    return unresolved.resolve(strict=True)


def _public_manifest(manifest: Any) -> dict[str, Any]:
    result = dict(manifest.as_dict())
    result.pop("relative_path", None)
    return result


def _internal_process_evidence(
    result: ResourceGovernedNativeProcessResult,
) -> dict[str, Any]:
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
        "fencing_token": result.receipt.fencing_token,
        "request_sha256": result.receipt.request_sha256,
    }


def _internal_resource_activity(
    resource_operation_id: str,
    receipt: Any,
) -> dict[str, Any]:
    return {
        "authority": "agent-rocko.global-resource-broker/creative-activity-v1",
        "resource_operation_id": resource_operation_id,
        "capability_id": "vme.beats",
        "activity_kind": "media_job",
        "status": "active",
        "lease_id": receipt.lease_id,
        "fencing_token": receipt.fencing_token,
        "request_sha256": receipt.request_sha256,
        "scope": "source_verify_decode_analyze_persist_cleanup",
        "external_job_attached": True,
    }


def _redact_fencing_tokens(value: Any) -> Any:
    """Copy JSON-like evidence without exposing internal mutation authority."""

    if isinstance(value, Mapping):
        return {
            key: _redact_fencing_tokens(item)
            for key, item in value.items()
            if key != "fencing_token"
        }
    if isinstance(value, list):
        return [_redact_fencing_tokens(item) for item in value]
    if isinstance(value, tuple):
        return [_redact_fencing_tokens(item) for item in value]
    return value


class VmeBeatOperationAuthority:
    """One durable exactly-once identity for one source/settings analysis."""

    def __init__(
        self,
        store: DurableJobDocumentStore,
        *,
        operation_directory: ProductOperationProjectionDirectory | None = None,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(store, DurableJobDocumentStore):
            raise TypeError("store must be DurableJobDocumentStore")
        if operation_directory is not None and not isinstance(
            operation_directory, ProductOperationProjectionDirectory
        ):
            raise TypeError("operation_directory has the wrong type")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log has the wrong type")
        self.store = store
        self.operation_directory = operation_directory
        self.operation_log = operation_log
        self._lock = threading.RLock()
        self._source_lock = threading.Lock()
        self._registered: set[str] = set()
        if operation_directory is not None:
            self._registered.update(
                restore_job_document_operation_sources(
                    operation_directory,
                    store,
                    VME_BEAT_OPERATION_PROFILE,
                    component="vme_beat_analysis",
                    operation_log=operation_log,
                )
            )

    @staticmethod
    def _document_id(operation_id: str) -> str:
        return "vme-beats:" + operation_id

    def _register(self, snapshot: JobDocumentSnapshot) -> JobDocumentOperationSource:
        source = JobDocumentOperationSource.from_snapshot(
            self.store, VME_BEAT_OPERATION_PROFILE, snapshot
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
            event_type="vme.beats.operation",
            component="vme.beats",
            message="VME beat-analysis operation state changed.",
            correlation={"operation_id": operation_id, "capability_id": "vme.beats"},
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
        plan: Mapping[str, Any],
    ) -> tuple[JobDocumentSnapshot, bool]:
        operation_id = _identifier(operation_id, "operation_id")
        owner_id = _identifier(owner_id, "owner_id")
        idempotency_key = normalize_product_idempotency_key(idempotency_key)
        document_id = self._document_id(operation_id)
        with self._lock:
            try:
                current = self.store.load(document_id)
            except KeyError:
                try:
                    tombstone = self.store.load(document_id, include_deleted=True)
                except KeyError:
                    tombstone = None
                if tombstone is not None:
                    raise VmeBeatAnalysisConflict(
                        "operation identity is permanently tombstoned"
                    )
                current = None
            if current is not None:
                document = current.document
                expected = (
                    owner_id,
                    idempotency_key,
                    request_sha256,
                    dict(plan),
                )
                observed = (
                    document.get("owner_id"),
                    document.get("idempotency_key"),
                    document.get("request_sha256"),
                    dict(document.get("plan") or {}),
                )
                if observed != expected:
                    raise VmeBeatAnalysisConflict(
                        "operation_id was reused with different immutable beat input"
                    )
                self._register(current)
                return current, False
            created = self.store.create(
                document_id,
                {
                    "schema_version": VME_BEAT_OPERATION_SCHEMA_VERSION,
                    "operation_id": operation_id,
                    "owner_id": owner_id,
                    "idempotency_key": idempotency_key,
                    "capability_id": "vme.beats",
                    "action": "analyze",
                    "request_sha256": request_sha256,
                    "plan": dict(plan),
                    "resource_evidence": None,
                    "process_evidence": None,
                    "state": "reserved",
                    "attempt": 1,
                    "recovery_attempt": 0,
                    "artifact_ids": [],
                    "result": None,
                    "failure_code": None,
                },
                document_schema=VME_BEAT_OPERATION_SCHEMA,
                document_schema_version=VME_BEAT_OPERATION_SCHEMA_VERSION,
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
                raise VmeBeatAnalysisConflict(
                    "operation identity is owned by another product authority"
                ) from exc
            self._log(
                operation_id,
                "reserved",
                {
                    "source_artifact_id": plan["source_artifact_id"],
                    "max_duration_seconds": plan["max_duration_seconds"],
                    "max_pcm_bytes": plan["max_pcm_bytes"],
                },
            )
            return created, True

    def record_resource_activity(
        self,
        snapshot: JobDocumentSnapshot,
        evidence: Mapping[str, Any],
    ) -> JobDocumentSnapshot:
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision:
                raise JobDocumentConflict(
                    "VME beat operation changed before resource evidence commit"
                )
            document = dict(current.document)
            if document.get("resource_evidence") is not None:
                raise VmeBeatAnalysisConflict(
                    "outer resource evidence is already committed"
                )
            document["resource_evidence"] = dict(evidence)
            saved = self.store.save(
                current.document_id,
                document,
                expected_revision=current.revision,
                command_id=(
                    f"{document['operation_id']}:resource:{current.revision + 1}"
                ),
            )
            self._log(
                str(document["operation_id"]),
                "running",
                {
                    "resource_status": evidence.get("status"),
                    "resource_request_sha256": evidence.get("request_sha256"),
                },
            )
            return saved

    def require_owned(self, operation_id: str, owner_id: str) -> JobDocumentSnapshot:
        operation_id = _identifier(operation_id, "operation_id")
        try:
            snapshot = self.store.load(self._document_id(operation_id))
        except KeyError:
            raise KeyError("VME beat operation was not found") from None
        if snapshot.document.get("owner_id") != owner_id:
            raise KeyError("VME beat operation was not found")
        self._register(snapshot)
        return snapshot

    def record_process(
        self,
        snapshot: JobDocumentSnapshot,
        evidence: Mapping[str, Any],
    ) -> JobDocumentSnapshot:
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision:
                raise JobDocumentConflict(
                    "VME beat operation changed before process evidence commit"
                )
            document = dict(current.document)
            if document.get("process_evidence") is not None:
                raise VmeBeatAnalysisConflict(
                    "decoder process evidence is already committed"
                )
            document["process_evidence"] = dict(evidence)
            saved = self.store.save(
                current.document_id,
                document,
                expected_revision=current.revision,
                command_id=f"{document['operation_id']}:decode:{current.revision + 1}",
            )
            self._log(
                str(document["operation_id"]),
                "running",
                {
                    "command_sha256": evidence.get("command_sha256"),
                    "process_status": evidence.get("status"),
                },
            )
            return saved

    def begin_recovery(self, snapshot: JobDocumentSnapshot) -> JobDocumentSnapshot:
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision:
                raise JobDocumentConflict(
                    "VME beat operation changed before recovery fencing"
                )
            if current.document.get("state") in _TERMINAL_STATES:
                return current
            document = dict(current.document)
            prior = document.get("recovery_attempt", 0)
            if (
                isinstance(prior, bool)
                or not isinstance(prior, int)
                or not 0 <= prior < 1_000
            ):
                raise VmeBeatAnalysisConflict(
                    "recovery attempt is invalid or exhausted"
                )
            document["recovery_attempt"] = prior + 1
            # Recovery owns a fresh fenced activity and always re-decodes; the
            # prior evidence remains available in job-document history only.
            document["resource_evidence"] = None
            document["process_evidence"] = None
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
                "recovering",
                {"recovery_attempt": prior + 1},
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
            raise ValueError("VME beat transition state is unsupported")
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision:
                raise JobDocumentConflict(
                    "VME beat operation changed before transition"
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
            self._log(
                str(document["operation_id"]),
                state,
                {
                    "revision": saved.revision,
                    "failure_code": failure_code,
                    "artifact_ids": list(artifact_ids),
                },
            )
            return saved

    @staticmethod
    def project(snapshot: JobDocumentSnapshot) -> dict[str, Any]:
        document = snapshot.document
        projection = {
            "schema_version": VME_BEAT_OPERATION_SCHEMA_VERSION,
            "operation_id": document["operation_id"],
            "capability_id": "vme.beats",
            "action": "analyze",
            "source_artifact_id": document["plan"]["source_artifact_id"],
            "plan": dict(document["plan"]),
            "resource_evidence": document.get("resource_evidence"),
            "process_evidence": document.get("process_evidence"),
            "state": document["state"],
            "attempt": document["attempt"],
            "recovery_attempt": document.get("recovery_attempt", 0),
            "artifact_ids": list(document.get("artifact_ids") or []),
            "result": document.get("result"),
            "failure_code": document.get("failure_code"),
            "revision": snapshot.revision,
            "created_at_ns": snapshot.created_at_ns,
            "updated_at_ns": snapshot.updated_at_ns,
        }
        return _redact_fencing_tokens(projection)

    def events(
        self,
        operation_id: str,
        owner_id: str,
        *,
        after_cursor: int,
        limit: int,
        generation: str | None,
    ) -> ProductEventPage:
        source = self._register(self.require_owned(operation_id, owner_id))
        return source.events(
            after_cursor=after_cursor,
            limit=limit,
            generation=generation,
        )


class VmeBeatAnalysisRuntime:
    """Decode one CAS audio artifact and persist one deterministic beat map."""

    def __init__(
        self,
        artifact_store: ProductArtifactStore,
        operation_store: DurableJobDocumentStore,
        *,
        process_runner: ResourceGovernedNativeProcessRunner | None,
        resource_authority: CreativeResourceLeaseAuthority | None,
        resource_vector: ResourceVector | None,
        owner_instance_id: str,
        operation_directory: ProductOperationProjectionDirectory | None = None,
        operation_log: OperationDebugLog | None = None,
        ffmpeg_executable: str = "ffmpeg",
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
    ) -> None:
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
        if process_runner is not None and not isinstance(
            process_runner, ResourceGovernedNativeProcessRunner
        ):
            raise TypeError("process_runner has the wrong type")
        if (resource_authority is None) != (resource_vector is None):
            raise ValueError(
                "resource_authority and resource_vector must be configured together"
            )
        if resource_authority is not None and not isinstance(
            resource_authority, CreativeResourceLeaseAuthority
        ):
            raise TypeError("resource_authority has the wrong type")
        if resource_vector is not None and not isinstance(
            resource_vector, ResourceVector
        ):
            raise TypeError("resource_vector has the wrong type")
        if (
            process_runner is not None
            and resource_authority is not None
            and process_runner.broker is not resource_authority.broker
        ):
            raise ValueError(
                "process runner and creative resource authority must share one H2 broker"
            )
        if not callable(monotonic_ns):
            raise TypeError("monotonic_ns must be callable")
        self.artifacts = artifact_store
        self.operations = VmeBeatOperationAuthority(
            operation_store,
            operation_directory=operation_directory,
            operation_log=operation_log,
        )
        self.process_runner = process_runner
        self.resource_authority = resource_authority
        self.resource_vector = resource_vector
        self.owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
        self.operation_log = operation_log
        self.ffmpeg_executable = str(ffmpeg_executable)
        self._monotonic_ns = monotonic_ns
        self._lock = threading.RLock()
        self._active_condition = threading.Condition(self._lock)
        self._active: dict[str, threading.Event] = {}
        self._accepting = True
        self.reconcile_terminal_temporary_pcm()
        self.reconcile_abandoned_resource_activities()

    def availability(self) -> dict[str, Any]:
        blockers: list[str] = []
        with self._lock:
            accepting = self._accepting
        if not accepting:
            blockers.append("shutdown_in_progress")
        if self.process_runner is None:
            blockers.append("h2_native_process_runner_unavailable")
        if self.resource_authority is None or self.resource_vector is None:
            blockers.append("h2_outer_operation_authority_unavailable")
        if _binary(self.ffmpeg_executable) is None:
            blockers.append("ffmpeg_unavailable")
        return {
            "schema_version": 1,
            "available": not blockers,
            "blockers": blockers,
            "source_modes": ["audio_clip", "manual_bpm"],
            "algorithms": ["manual_grid_v1", "onset_energy_v1"],
            "manual_preview_available": True,
            "manual_preview_max_beats": MAX_MANUAL_BEAT_MAP_EVENTS,
            "frequency_focus": ["full", "low", "mid", "high"],
            "sample_rate": BEAT_ANALYSIS_SAMPLE_RATE,
            "max_duration_seconds": BEAT_ANALYSIS_MAX_SECONDS,
            "whole_operation_wall_timeout_seconds": VME_BEAT_TIMEOUT_SECONDS,
            "max_source_bytes": VME_BEAT_MAX_SOURCE_BYTES,
            "max_pcm_bytes": VME_BEAT_MAX_PCM_BYTES,
            "h2_outer_operation_governance_configured": bool(
                self.process_runner is not None
                and self.resource_authority is not None
                and self.resource_vector is not None
            ),
            "contained": bool(
                self.process_runner is not None
                and self.process_runner.containment is not None
            ),
            "accepts_artifact_ids": True,
            "accepts_paths": False,
            "accepts_commands": False,
            "accepts_ffmpeg_arguments": False,
            "downloads_implicitly": False,
            "loads_models": False,
            "uses_gpu": False,
            "adds_worker": False,
            "adds_listener": False,
            "adds_python_environment": False,
            "unsupported_source_modes": ["audio_track", "generated", "mix"],
            "unsupported_frequency_focus": [],
            "render_reactor_attachment": False,
        }

    def _require_accepting(self) -> None:
        with self._lock:
            if not self._accepting:
                raise VmeBeatAnalysisRuntimeError("VME beat runtime is shutting down")

    def _operation_deadline(self, caller_deadline_ns: int | None) -> int:
        owned_deadline = self._monotonic_ns() + int(
            VME_BEAT_TIMEOUT_SECONDS * 1_000_000_000
        )
        if caller_deadline_ns is None:
            return owned_deadline
        return min(owned_deadline, caller_deadline_ns)

    def _transition_interrupted(
        self,
        snapshot: JobDocumentSnapshot,
        cancellation: _CombinedCancellation,
        *,
        cancellation_code: str,
    ) -> JobDocumentSnapshot:
        if cancellation.deadline_expired():
            return self.operations.transition(
                snapshot,
                "failed",
                failure_code="vme.beats.operation_timed_out",
            )
        return self.operations.transition(
            snapshot,
            "cancelled",
            failure_code=cancellation_code,
        )

    def shutdown(
        self,
        *,
        timeout_seconds: float = VME_BEAT_SHUTDOWN_TIMEOUT_SECONDS,
    ) -> Mapping[str, Any]:
        """Fence submissions, cancel exact work, and prove analysis stopped."""

        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(float(timeout_seconds))
            or not 0.0 <= float(timeout_seconds) <= 60.0
        ):
            raise ValueError("timeout_seconds must be between 0 and 60")
        deadline = time.monotonic() + float(timeout_seconds)
        with self._active_condition:
            self._accepting = False
            requested = tuple(sorted(self._active))
            for event in self._active.values():
                event.set()
            while self._active:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._active_condition.wait(timeout=remaining)
            survivors = tuple(sorted(self._active))
        if survivors:
            raise VmeBeatAnalysisRuntimeError(
                "VME beat shutdown left active in-process analysis"
            )
        return {
            "accepting": False,
            "cancellation_requested_operation_ids": list(requested),
            "active_survivors": [],
            "clean": True,
        }

    def _source_manifest(
        self,
        artifact_id: str,
    ) -> Any:
        try:
            manifest = self.artifacts.require(artifact_id)
        except KeyError:
            raise VmeBeatAnalysisConflict("source artifact was not found") from None
        if not manifest.media_type.startswith("audio/"):
            raise VmeBeatAnalysisConflict("source artifact is not audio")
        if manifest.size_bytes < 1 or manifest.size_bytes > VME_BEAT_MAX_SOURCE_BYTES:
            raise VmeBeatAnalysisConflict("source artifact exceeds its byte limit")
        return manifest

    @staticmethod
    def _source_hold_id(operation_id: str) -> str:
        return "vme-beats-source:" + hashlib.sha256(operation_id.encode("utf-8")).hexdigest()[:48]

    def _hold_source(self, snapshot: JobDocumentSnapshot) -> None:
        """storage-engine piece 4: the job's reference on its source (owner the operation). Recovery reads the source
        again, so the hold stays until the job is completed, failed or cancelled."""
        operation_id = str(snapshot.document["operation_id"])
        self.artifacts.ensure_reference(ProductArtifactReference(
            reference_id=self._source_hold_id(operation_id),
            artifact_id=str(snapshot.document["plan"]["source_artifact_id"]),
            owner_kind="operation", owner_id=operation_id, purpose="vme-beats-source",
            created_at_ns=snapshot.created_at_ns, retain_until_ns=None,
        ))

    def _release_source_if_ended(self, document_id: str) -> None:
        """The source hold goes once the saved job is terminal. Any failure leaves it (the source is only kept
        longer) and is noted; it never changes the job's own outcome."""
        try:
            latest = self.operations.store.load(document_id)
            if latest.document.get("state") not in _TERMINAL_STATES:
                return
            self.artifacts.remove_reference(
                self._source_hold_id(str(latest.document["operation_id"])),
                expected_artifact_id=str(latest.document["plan"]["source_artifact_id"]),
            )
        except Exception as error:  # noqa: BLE001
            if self.operation_log is not None:
                self.operation_log.emit(
                    level="WARNING", event_type="vme.beats.source_hold_not_released", component="vme.beats",
                    message="The beat analysis hold on its source could not be released; the source is kept.",
                    correlation={"capability_id": "vme.beats"},
                    details={"error_type": type(error).__name__}, outcome="cleanup_failed", durable=True,
                )

    def _verified_source(
        self,
        artifact_id: str,
        *,
        cancel_check: Any,
    ) -> tuple[Any, Path]:
        manifest = self._source_manifest(artifact_id)
        root = self.artifacts.root.absolute()
        if not _real_parent_chain(root):
            raise VmeBeatAnalysisRuntimeError(
                "artifact store is not a real directory tree"
            )
        unresolved = self.artifacts.root / manifest.relative_path
        try:
            leaf_mode = unresolved.lstat().st_mode
        except OSError as exc:
            raise VmeBeatAnalysisRuntimeError("source artifact is unavailable") from exc
        if (
            stat.S_ISLNK(leaf_mode)
            or _is_junction(unresolved)
            or not stat.S_ISREG(leaf_mode)
        ):
            raise VmeBeatAnalysisRuntimeError("source artifact is not a regular file")
        if not _real_parent_chain(unresolved.parent, stop=root):
            raise VmeBeatAnalysisRuntimeError(
                "source artifact parent is not a regular directory"
            )
        # Full content verification is deliberately inside the outer H2
        # operation lease; dry-run and planning remain manifest-only.
        verified = self.artifacts.verify(
            artifact_id,
            cancel_check=cancel_check,
        )
        if verified != manifest:
            raise VmeBeatAnalysisConflict(
                "source artifact manifest changed before execution"
            )
        source = unresolved.resolve(strict=True)
        if not source.is_relative_to(root.resolve(strict=True)):
            raise VmeBeatAnalysisRuntimeError(
                "source artifact escaped the managed store"
            )
        return manifest, source

    def plan(
        self,
        payload: Mapping[str, Any],
        *,
        cancel_check: Any = None,
    ) -> dict[str, Any]:
        allowed = {
            "action",
            "source_artifact_id",
            "operation_id",
            "idempotency_key",
            "settings",
            "max_duration_seconds",
        }
        unexpected = sorted(set(payload) - allowed)
        if unexpected:
            raise ValueError(
                "VME beat request contains unsupported fields: " + ", ".join(unexpected)
            )
        artifact_id = payload.get("source_artifact_id")
        if not isinstance(artifact_id, str) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", artifact_id
        ):
            raise ValueError("source_artifact_id must be a SHA-256 artifact identity")
        settings_value = payload.get("settings", {})
        if not isinstance(settings_value, Mapping):
            raise ValueError("settings must be an object")
        settings = normalize_audio_beat_settings(settings_value)
        maximum_duration = payload.get(
            "max_duration_seconds", BEAT_ANALYSIS_MAX_SECONDS
        )
        if (
            isinstance(maximum_duration, bool)
            or not isinstance(maximum_duration, (int, float))
            or not math.isfinite(float(maximum_duration))
            or not 0.1 <= float(maximum_duration) <= BEAT_ANALYSIS_MAX_SECONDS
        ):
            raise ValueError("max_duration_seconds must be between 0.1 and 1800")
        if cancel_check is not None and cancel_check():
            raise AudioBeatAnalysisCancelled("VME beat planning was cancelled")
        manifest = self._source_manifest(artifact_id)
        maximum_duration = float(maximum_duration)
        decode_probe_seconds = maximum_duration + 0.25
        max_samples = math.floor(maximum_duration * BEAT_ANALYSIS_SAMPLE_RATE + 1e-9)
        max_decode_samples = math.floor(
            decode_probe_seconds * BEAT_ANALYSIS_SAMPLE_RATE + 1e-9
        )
        return {
            "source_artifact_id": manifest.artifact_id,
            "source_media_type": manifest.media_type,
            "source_size_bytes": manifest.size_bytes,
            "settings": settings,
            "max_duration_seconds": maximum_duration,
            "duration_policy": "reject_source_over_limit",
            "decode_probe_seconds": decode_probe_seconds,
            "sample_rate": BEAT_ANALYSIS_SAMPLE_RATE,
            "channels": 1,
            "sample_format": "f32le",
            "max_samples": max_samples,
            "max_pcm_bytes": max_samples * 4,
            "max_decode_pcm_bytes": max_decode_samples * 4,
            "estimated_working_bytes": min(
                VME_BEAT_MAX_PCM_BYTES + BEAT_ANALYSIS_SAMPLE_RATE + 32 * 1024 * 1024,
                max_decode_samples * 4 + 32 * 1024 * 1024,
            ),
            "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
            "analysis_backend": BEAT_ANALYSIS_BACKEND,
            "executes_ffmpeg": True,
            "resource_governance": "required_at_execution",
            "whole_operation_wall_timeout_seconds": VME_BEAT_TIMEOUT_SECONDS,
            "analysis_window_truncation": False,
            "accepts_paths": False,
            "accepts_commands": False,
            "uses_gpu": False,
        }

    @staticmethod
    def _resource_operation_id(
        operation_id: str,
        *,
        recovery_attempt: int,
    ) -> str:
        digest = hashlib.sha256(
            f"{operation_id}\0{recovery_attempt}".encode("utf-8")
        ).hexdigest()
        return "vme-beats-resource:" + digest

    def _activity_vector(self, plan: Mapping[str, Any]) -> ResourceVector:
        if self.resource_vector is None:
            raise VmeBeatAnalysisRuntimeError("outer H2 resource vector is unavailable")
        value = self.resource_vector.as_dict()
        value.update(
            cpu_millicores=max(value["cpu_millicores"], 1_000),
            ram_bytes=max(
                value["ram_bytes"],
                min(int(plan["estimated_working_bytes"]), 256 * 1024**2),
            ),
            process_slots=max(value["process_slots"], 1),
            io_read_bytes_per_second=max(
                value["io_read_bytes_per_second"], 96 * 1024**2
            ),
            io_write_bytes_per_second=max(
                value["io_write_bytes_per_second"], 96 * 1024**2
            ),
            vram_bytes_by_device={},
            network_receive_bytes_per_second=0,
            network_send_bytes_per_second=0,
            provider_slots_by_provider={},
        )
        return ResourceVector.from_dict(value)

    def _log_untrusted_temporary_pcm(
        self,
        operation_id: str | None,
        pcm: Path | None,
        reason: str,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="WARNING",
            event_type="vme.beats.startup_pcm_untrusted",
            component="vme.beats",
            message="An untrusted VME beat temporary entry was left untouched.",
            correlation={
                "operation_id": operation_id,
                "capability_id": "vme.beats",
            },
            details={
                "reason": reason,
                "target_sha256": (
                    None
                    if pcm is None
                    else hashlib.sha256(str(pcm).encode("utf-8")).hexdigest()
                ),
                "path_exposed": False,
            },
            outcome="left_untouched",
            durable=True,
        )

    def reconcile_terminal_temporary_pcm(self) -> Mapping[str, Any]:
        """Remove only exact terminal-operation PCM files after a restart."""

        temporary_root = self.artifacts.temporary_root.absolute()
        root_trusted = _real_parent_chain(temporary_root)
        scanned = 0
        removed = 0
        missing = 0
        untrusted = 0
        after_document_id: str | None = None
        while True:
            page = self.operations.store.enumerate_current_checked(
                after_document_id=after_document_id,
                document_schema=VME_BEAT_OPERATION_SCHEMA,
                include_deleted=False,
                limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
            )
            if not page:
                break
            for row in page:
                snapshot = row.snapshot
                if snapshot is None:
                    # Its record fails the store's integrity check: it and any PCM it names are left untouched.
                    untrusted += 1
                    note_failure(
                        "job_document.saved_record_damaged",
                        "A saved record failed its integrity check at start; it was left as saved and not used.",
                        component="vme_beat_analysis",
                        error=row.error,
                        code="job_document.saved_record_damaged",
                        correlation={"document_id": row.document_id},
                        log=self.operation_log,
                        collection=VME_BEAT_OPERATION_SCHEMA,
                    )
                    continue
                document = snapshot.document
                if document.get("state") not in _TERMINAL_STATES:
                    continue
                scanned += 1
                operation_id = document.get("operation_id")
                try:
                    operation_id = _identifier(operation_id, "operation_id")
                except ValueError:
                    untrusted += 1
                    self._log_untrusted_temporary_pcm(
                        None, None, "terminal_document_operation_id_invalid"
                    )
                    continue
                if snapshot.document_id != f"vme-beats:{operation_id}":
                    untrusted += 1
                    self._log_untrusted_temporary_pcm(
                        operation_id, None, "terminal_document_identity_mismatch"
                    )
                    continue
                if (self.operations.operation_directory is not None
                        and operation_id not in self.operations._registered):
                    # Restore refused this record (its identity is another owner's): leave it alone.
                    untrusted += 1
                    self._log_untrusted_temporary_pcm(
                        operation_id, None, "terminal_document_not_registered"
                    )
                    continue
                pcm = self._temporary_path(operation_id)
                try:
                    mode = pcm.lstat().st_mode
                except FileNotFoundError:
                    missing += 1
                    continue
                except OSError:
                    untrusted += 1
                    self._log_untrusted_temporary_pcm(
                        operation_id, pcm, "temporary_entry_lstat_failed"
                    )
                    continue
                if (
                    not root_trusted
                    or not stat.S_ISREG(mode)
                    or stat.S_ISLNK(mode)
                    or _is_junction(pcm)
                    or not _real_parent_chain(pcm.parent, stop=temporary_root)
                ):
                    untrusted += 1
                    self._log_untrusted_temporary_pcm(
                        operation_id, pcm, "temporary_entry_not_owned_regular_file"
                    )
                    continue
                try:
                    pcm.unlink()
                except OSError:
                    untrusted += 1
                    self._log_untrusted_temporary_pcm(
                        operation_id, pcm, "temporary_entry_unlink_failed"
                    )
                    continue
                removed += 1
            if len(page) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE:
                break
            after_document_id = page[-1].cursor
        return {
            "enabled": True,
            "terminal_operations_scanned": scanned,
            "removed": removed,
            "missing": missing,
            "untrusted_left_untouched": untrusted,
        }

    def reconcile_abandoned_resource_activities(self) -> Mapping[str, Any]:
        """Release beat leases whose in-process owner cannot survive restart."""

        if self.resource_authority is None:
            return {"enabled": False, "released": 0}
        released = 0
        # A legacy authority without a broker has no process bindings to keep.
        broker = getattr(self.resource_authority, "broker", None)
        process_leases = (
            set() if broker is None
            else {item.lease_id for item in broker.process_bindings(active_only=True)}
        )
        # Rows are read one by one, so one damaged stored row is noted and left
        # as it is while every healthy lease is still released.
        checked_page = getattr(self.resource_authority, "active_record_page_checked", None)
        after_rowid: int | None = None
        after_operation_id: str | None = None
        while True:
            if checked_page is not None:
                page = tuple(checked_page(capability_id="vme.beats", after_rowid=after_rowid, limit=128))
            else:
                page = tuple(
                    CreativeResourceRecordCheck(record.operation_id, record)
                    for record in self.resource_authority.active_record_page(
                        capability_id="vme.beats",
                        after_operation_id=after_operation_id,
                        limit=128,
                    )
                )
            for checked in page:
                record = checked.record
                if record is None:
                    note_failure(
                        "vme.beats.restart_activity_unreadable",
                        "A VME beat activity from before the restart could not be read at start; "
                        "its stored row was left as it is.",
                        component="vme_beat_analysis",
                        error=checked.error,
                        code="vme.beats.restart_activity_unreadable",
                        correlation={"resource_operation_id": checked.operation_id},
                        log=self.operation_log,
                    )
                    continue
                if record.receipt is not None and record.receipt.lease_id in process_leases:
                    # A process bound to the lease can outlive ingress. Releasing here would
                    # stop its activity binding before the broker refuses the lease release.
                    continue
                try:
                    self.resource_authority.release(
                        record.operation_id,
                        now_ns=max(time.time_ns(), 1),
                        reason="vme_beat_activity_cannot_survive_runtime_restart",
                    )
                # The errors CreativeResourceLeaseAuthority.shutdown() expects from one release.
                except (CreativeResourceLeaseError, GlobalResourceBrokerConflict, GlobalResourceLeaseRejected,
                        KeyError, OSError, sqlite3.Error, TypeError, ValueError) as exc:
                    # Refused (for one, a process still bound to the lease) or failed: the lease is
                    # left as it is and the start goes on; AR's clean stop or a later start retries.
                    note_failure(
                        "vme.beats.restart_activity_not_released",
                        "A VME beat activity from before the restart could not be released at start; "
                        "its resource lease was left as it is.",
                        component="vme_beat_analysis",
                        error=exc,
                        code="vme.beats.restart_activity_not_released",
                        correlation={"resource_operation_id": record.operation_id},
                        log=self.operation_log,
                    )
                    continue
                released += 1
            if len(page) < 128:
                break
            if checked_page is None:
                after_operation_id = page[-1].operation_id
                continue
            next_rowid = page[-1].rowid
            if next_rowid is None or (after_rowid is not None and next_rowid <= after_rowid):
                break
            after_rowid = next_rowid
        return {"enabled": True, "released": released}

    def _admit_resource_activity(
        self,
        operation_id: str,
        *,
        recovery_attempt: int,
        plan: Mapping[str, Any],
    ) -> tuple[str, Any]:
        if self.resource_authority is None:
            raise VmeBeatAnalysisRuntimeError(
                "outer H2 resource authority is unavailable"
            )
        resource_operation_id = self._resource_operation_id(
            operation_id,
            recovery_attempt=recovery_attempt,
        )
        now_ns = max(time.time_ns(), 1)
        existing = self.resource_authority.get(resource_operation_id)
        request = (
            existing.request
            if existing is not None
            else creative_resource_request(
                capability_id="vme.beats",
                operation_id=resource_operation_id,
                workload_kind="vme",
                owner_instance_id=self.resource_authority.owner_instance_id,
                requested=self._activity_vector(plan),
                submitted_at_ns=now_ns,
            )
        )
        record = self.resource_authority.admit(
            request,
            capability_id="vme.beats",
            activity_kind="media_job",
            activity_id=creative_activity_id("vme.beats", resource_operation_id),
            now_ns=now_ns,
        )
        if record.status != "active" or record.receipt is None:
            raise CreativeResourceLeaseError(
                "VME beat resource activity is not active and fenced"
            )
        try:
            record = self.resource_authority.attach_external_job(
                resource_operation_id,
                operation_id,
                now_ns=max(time.time_ns(), 1),
            )
            if record.receipt is None:
                raise CreativeResourceLeaseError("VME beat resource receipt is missing")
        except BaseException:
            self.resource_authority.release(
                resource_operation_id,
                now_ns=max(time.time_ns(), 1),
                reason="vme_beat_product_operation_attachment_failed",
            )
            raise
        return resource_operation_id, record.receipt

    def _release_resource_activity(
        self,
        resource_operation_id: str | None,
        reason: str,
    ) -> None:
        if self.resource_authority is None or resource_operation_id is None:
            return
        self.resource_authority.release(
            resource_operation_id,
            now_ns=max(time.time_ns(), 1),
            reason=reason,
        )

    def _temporary_path(self, operation_id: str) -> Path:
        digest = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
        return self.artifacts.temporary_root / f"vme-beats-{digest}.f32le"

    @staticmethod
    def _decode_arguments(
        ffmpeg: Path,
        source: Path,
        output: Path,
        decode_probe_seconds: float,
        frequency_focus: str,
    ) -> tuple[str, ...]:
        focus_arguments = _FIXED_FREQUENCY_FILTER_ARGUMENTS.get(frequency_focus)
        if focus_arguments is None:
            raise VmeBeatAnalysisRuntimeError(
                "VME beat frequency focus has no fixed decoder profile"
            )
        return (
            str(ffmpeg),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostats",
            "-n",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            *focus_arguments,
            "-threads",
            "1",
            "-ac",
            "1",
            "-ar",
            str(BEAT_ANALYSIS_SAMPLE_RATE),
            "-t",
            format(decode_probe_seconds, ".6f"),
            "-c:a",
            "pcm_f32le",
            "-f",
            "f32le",
            str(output),
        )

    def analyze(
        self,
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        self._require_accepting()
        operation_deadline_ns = self._operation_deadline(context.deadline_monotonic_ns)
        cancellation = _CombinedCancellation(
            threading.Event(),
            context.effective_cancellation,
            operation_deadline_ns,
            self._monotonic_ns,
        )
        plan = self.plan(payload, cancel_check=cancellation.is_set)
        availability = self.availability()
        if not availability["available"]:
            raise VmeBeatAnalysisConflict(
                "VME beat analysis is blocked: " + ", ".join(availability["blockers"])
            )
        operation_id = _identifier(payload.get("operation_id"), "operation_id")
        idempotency_key = normalize_product_idempotency_key(
            payload.get("idempotency_key")
        )
        request_sha256 = _canonical_hash(
            {
                "source_artifact_id": plan["source_artifact_id"],
                "settings": plan["settings"],
                "max_duration_seconds": plan["max_duration_seconds"],
            }
        )
        reserved, fresh = self.operations.reserve(
            operation_id=operation_id,
            owner_id=context.principal.principal_id,
            idempotency_key=idempotency_key,
            request_sha256=request_sha256,
            plan=plan,
        )
        if not fresh:
            return self.operations.project(reserved)
        return self._execute(
            reserved,
            request_cancellation=context.effective_cancellation,
            deadline_monotonic_ns=operation_deadline_ns,
            recovery=False,
        )

    def _persist(
        self,
        snapshot: JobDocumentSnapshot,
        beat_map: Mapping[str, Any],
        *,
        outer_resource_evidence: Mapping[str, Any],
        cancel_check: Any,
    ) -> JobDocumentSnapshot:
        document = snapshot.document
        plan = document["plan"]
        operation_id = str(document["operation_id"])
        resource_evidence = dict(outer_resource_evidence)
        process_evidence = document.get("process_evidence")
        if (
            document.get("resource_evidence") != resource_evidence
            or resource_evidence.get("status") != "active"
            or resource_evidence.get("scope")
            != "source_verify_decode_analyze_persist_cleanup"
            or not isinstance(process_evidence, Mapping)
            or any(
                process_evidence.get(field) != resource_evidence.get(field)
                for field in ("lease_id", "fencing_token", "request_sha256")
            )
        ):
            raise VmeBeatAnalysisRuntimeError(
                "VME beat H2 execution evidence is absent or inconsistent"
            )
        beat_bytes = _canonical_bytes(beat_map)
        parent_artifact_ids = (str(plan["source_artifact_id"]),)
        provenance = {
            "service": "vme.beats",
            "request_sha256": document["request_sha256"],
            "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
            "analysis_backend": BEAT_ANALYSIS_BACKEND,
        }
        metadata = {
            "artifact_kind": "vme_beat_map",
            "beat_count": beat_map["beat_count"],
            "duration_seconds": beat_map["duration"],
            "source_mode": "audio_clip",
        }
        beat_id = "sha256:" + hashlib.sha256(beat_bytes).hexdigest()
        existing = self.artifacts.get(beat_id)
        if existing is None:
            try:
                beat_artifact = self.artifacts.put_bytes(
                    beat_bytes,
                    media_type=VME_BEAT_MAP_MEDIA_TYPE,
                    producer="agent-rocko.vme.beat-analysis",
                    operation_id=operation_id,
                    job_id="vme-beats:" + operation_id,
                    parent_artifact_ids=parent_artifact_ids,
                    provenance=provenance,
                    metadata=metadata,
                    cancel_check=cancel_check,
                )
            except ProductArtifactConflict:
                beat_artifact = self.artifacts.verify(beat_id, cancel_check=cancel_check)
                existing = beat_artifact
        else:
            beat_artifact = self.artifacts.verify(beat_id, cancel_check=cancel_check)
        if existing is not None and (
            beat_artifact.media_type != VME_BEAT_MAP_MEDIA_TYPE
            or beat_artifact.producer != "agent-rocko.vme.beat-analysis"
            or beat_artifact.size_bytes != len(beat_bytes)
            or tuple(beat_artifact.parent_artifact_ids) != parent_artifact_ids
            or dict(beat_artifact.provenance) != provenance
            or dict(beat_artifact.metadata) != metadata
        ):
            raise ProductArtifactConflict(beat_id)
        public_resource_evidence = _redact_fencing_tokens(resource_evidence)
        public_process_evidence = _redact_fencing_tokens(process_evidence)
        receipt = {
            "schema_version": 1,
            "service": "vme.beats",
            "operation_id": operation_id,
            "request_sha256": document["request_sha256"],
            "source_artifact_id": plan["source_artifact_id"],
            "beat_map_artifact_id": beat_artifact.artifact_id,
            "settings": dict(plan["settings"]),
            "analysis": {
                "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
                "analysis_backend": BEAT_ANALYSIS_BACKEND,
                "frequency_focus": plan["settings"]["frequency_focus"],
                "sample_rate": BEAT_ANALYSIS_SAMPLE_RATE,
                "duration": beat_map["duration"],
                "beat_count": beat_map["beat_count"],
                "estimated_bpm": beat_map["estimated_bpm"],
                "truncated": beat_map["truncated"],
            },
            "outer_resource_activity": public_resource_evidence,
            "decode_process": public_process_evidence,
            "h2_governed": True,
            "contained": bool(
                self.process_runner is not None
                and self.process_runner.containment is not None
            ),
            "cas_persisted": True,
            "gpu_used": False,
            "paths_exposed": False,
        }
        receipt_artifact = self.artifacts.put_bytes(
            _canonical_bytes(receipt),
            media_type=VME_BEAT_RECEIPT_MEDIA_TYPE,
            producer="agent-rocko.vme.beat-analysis",
            operation_id=operation_id,
            job_id="vme-beats:" + operation_id,
            parent_artifact_ids=(beat_artifact.artifact_id,),
            provenance={
                "service": "vme.beats",
                "request_sha256": document["request_sha256"],
            },
            metadata={"document_kind": "processing_receipt"},
            cancel_check=cancel_check,
        )
        for artifact, purpose in (
            (beat_artifact, "vme.beats.map"),
            (receipt_artifact, "vme.beats.receipt"),
        ):
            self.artifacts.add_reference(
                ProductArtifactReference(
                    reference_id=(
                        "vme-beats:"
                        + hashlib.sha256(
                            f"{operation_id}\0{artifact.artifact_id}".encode("utf-8")
                        ).hexdigest()[:32]
                    ),
                    artifact_id=artifact.artifact_id,
                    owner_kind="operation",
                    owner_id=operation_id,
                    purpose=purpose,
                    created_at_ns=snapshot.created_at_ns,
                    retain_until_ns=None,
                )
            )
        result = {
            "operation_id": operation_id,
            "source_artifact_id": plan["source_artifact_id"],
            "beat_map_artifact": _public_manifest(beat_artifact),
            "processing_receipt_artifact_id": receipt_artifact.artifact_id,
            "analysis": {
                "schema": beat_map["schema"],
                "engine_version": beat_map["engine_version"],
                "analysis_backend": beat_map["analysis_backend"],
                "frequency_focus": beat_map["source"]["analysis"]["frequency_focus"],
                "duration": beat_map["duration"],
                "estimated_bpm": beat_map["estimated_bpm"],
                "beat_count": beat_map["beat_count"],
                "truncated": beat_map["truncated"],
                "sample_rate": beat_map["sample_rate"],
                "channels": beat_map["channels"],
                "sample_format": beat_map["sample_format"],
            },
            "technical_validation": {
                "valid": True,
                "strict_artifact_lineage": True,
                "bounded_streaming_analysis": True,
                "exact_outer_h2_evidence": True,
                "path_free": True,
            },
            "composition": {
                "native_process_authority": "resource_governed_native_process",
                "artifact_authority": "product_artifacts",
                "operation_authority": "vme.beats",
                "outer_resource_activity": public_resource_evidence,
                "adds_runtime": False,
                "adds_worker": False,
                "adds_listener": False,
                "adds_python_environment": False,
                "uses_gpu": False,
            },
        }
        return self.operations.transition(
            snapshot,
            "completed",
            result=result,
            artifact_ids=(beat_artifact.artifact_id, receipt_artifact.artifact_id),
        )

    def _execute(
        self,
        snapshot: JobDocumentSnapshot,
        *,
        request_cancellation: CancellationSignal | None,
        deadline_monotonic_ns: int | None,
        recovery: bool,
    ) -> dict[str, Any]:
        operation_id = str(snapshot.document["operation_id"])
        local = threading.Event()
        cancellation = _CombinedCancellation(
            local,
            request_cancellation,
            deadline_monotonic_ns,
            self._monotonic_ns,
        )
        with self._lock:
            if operation_id in self._active:
                raise VmeBeatAnalysisConflict("VME beat operation is already active")
            latest = self.operations.store.load(snapshot.document_id)
            if latest.revision != snapshot.revision:
                if latest.document.get("state") in _TERMINAL_STATES:
                    return self.operations.project(latest)
                raise VmeBeatAnalysisConflict(
                    "VME beat operation changed before active ownership"
                )
            if not self._accepting:
                cancelled = self.operations.transition(
                    latest,
                    "cancelled",
                    failure_code="vme.beats.shutdown_before_start",
                )
                return self.operations.project(cancelled)
            self._active[operation_id] = local
        current = snapshot
        pcm = self._temporary_path(operation_id)
        preserve_pcm = False
        cas_committed = False
        stage = "preflight"
        resource_operation_id: str | None = None
        resource_receipt: Any = None
        release_reason = "vme_beat_activity_stopped"
        try:
            temporary_root = self.artifacts.temporary_root.absolute()
            if not _real_parent_chain(temporary_root):
                raise VmeBeatAnalysisRuntimeError(
                    "managed temporary root is not a real directory tree"
                )
            if recovery:
                try:
                    pcm_mode = pcm.lstat().st_mode
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    raise VmeBeatAnalysisRuntimeError(
                        "VME beat recovery could not inspect its temporary PCM"
                    ) from exc
                else:
                    if (
                        not stat.S_ISREG(pcm_mode)
                        or stat.S_ISLNK(pcm_mode)
                        or _is_junction(pcm)
                        or not _real_parent_chain(
                            pcm.parent,
                            stop=temporary_root,
                        )
                    ):
                        preserve_pcm = True
                        current = self.operations.transition(
                            current,
                            "failed",
                            failure_code="vme.beats.recovery_pcm_untrusted",
                        )
                        return self.operations.project(current)
                    # An aligned partial decode is indistinguishable from a
                    # complete decode after a crash.  Recovery never trusts it.
                    pcm.unlink()
            else:
                if pcm.exists() or pcm.is_symlink() or _is_junction(pcm):
                    current = self.operations.transition(
                        current,
                        "indeterminate",
                        failure_code="vme.beats.preexisting_temporary_pcm",
                    )
                    preserve_pcm = True
                    return self.operations.project(current)
            if cancellation.is_set():
                current = self._transition_interrupted(
                    current,
                    cancellation,
                    cancellation_code="vme.beats.cancelled_before_decode",
                )
                return self.operations.project(current)
            try:
                resource_operation_id, resource_receipt = self._admit_resource_activity(
                    operation_id,
                    recovery_attempt=int(current.document.get("recovery_attempt", 0)),
                    plan=current.document["plan"],
                )
            except CreativeResourceAdmissionRejected:
                resource_operation_id = self._resource_operation_id(
                    operation_id,
                    recovery_attempt=int(current.document.get("recovery_attempt", 0)),
                )
                self._release_resource_activity(
                    resource_operation_id,
                    "vme_beat_admission_rejected",
                )
                resource_operation_id = None
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.resource_admission_rejected",
                )
                return self.operations.project(current)
            except CreativeResourceLeaseError as exc:
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.resource_lifecycle_failed",
                )
                raise VmeBeatAnalysisRuntimeError(
                    "VME beat resource ownership could not be established"
                ) from exc
            outer_resource_evidence = _internal_resource_activity(
                resource_operation_id,
                resource_receipt,
            )
            current = self.operations.record_resource_activity(
                current,
                outer_resource_evidence,
            )
            ffmpeg = _binary(self.ffmpeg_executable)
            if ffmpeg is None or self.process_runner is None:
                raise VmeBeatAnalysisRuntimeError(
                    "managed audio decoder is unavailable"
                )
            # storage-engine piece 4: the job holds its source until it ends (_release_source_if_ended), so a cleanup
            # can never take it while it is read; taken first, verified after (a missing source raises KeyError
            # here and the job fails as any unreadable source does).
            self._hold_source(current)
            try:
                manifest, source = self._verified_source(
                    str(current.document["plan"]["source_artifact_id"]),
                    cancel_check=cancellation.is_set,
                )
            except ProductArtifactCancellationError:
                current = self._transition_interrupted(
                    current,
                    cancellation,
                    cancellation_code=(
                        "vme.beats.cancelled_during_source_verification"
                    ),
                )
                return self.operations.project(current)
            if (
                manifest.media_type != current.document["plan"]["source_media_type"]
                or manifest.size_bytes != current.document["plan"]["source_size_bytes"]
            ):
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.source_manifest_changed",
                )
                return self.operations.project(current)
            stage = "decode"
            process = self.process_runner.run_borrowed(
                resource_receipt,
                self._decode_arguments(
                    ffmpeg,
                    source,
                    pcm,
                    float(current.document["plan"]["decode_probe_seconds"]),
                    str(current.document["plan"]["settings"]["frequency_focus"]),
                ),
                execution_id=(
                    f"vme-beats:{operation_id}:"
                    f"{current.document.get('recovery_attempt', 0)}"
                ),
                cwd=self.artifacts.temporary_root,
                timeout_seconds=cancellation.remaining_seconds(
                    VME_BEAT_TIMEOUT_SECONDS
                ),
                cancellation=cancellation,
                environment_overrides={
                    "OMP_NUM_THREADS": "1",
                    "OPENBLAS_NUM_THREADS": "1",
                    "MKL_NUM_THREADS": "1",
                },
            )
            if process.status == "cancelled" or cancellation.is_set():
                current = self._transition_interrupted(
                    current,
                    cancellation,
                    cancellation_code="vme.beats.decode_cancelled",
                )
                return self.operations.project(current)
            if process.status != "completed":
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.decode_" + process.status,
                )
                return self.operations.project(current)
            try:
                observed_after_decode = self.artifacts.verify(
                    manifest.artifact_id,
                    cancel_check=cancellation.is_set,
                )
            except ProductArtifactCancellationError:
                current = self._transition_interrupted(
                    current,
                    cancellation,
                    cancellation_code="vme.beats.cancelled_during_source_recheck",
                )
                return self.operations.project(current)
            except ProductArtifactError:
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.source_changed_during_decode",
                )
                return self.operations.project(current)
            if observed_after_decode != manifest:
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.source_changed_during_decode",
                )
                return self.operations.project(current)
            process_evidence = _internal_process_evidence(process)
            if any(
                process_evidence[field] != outer_resource_evidence[field]
                for field in ("lease_id", "fencing_token", "request_sha256")
            ):
                raise VmeBeatAnalysisRuntimeError(
                    "decoder did not borrow the admitted outer H2 receipt"
                )
            preserve_pcm = True
            current = self.operations.record_process(
                current,
                process_evidence,
            )
            if cancellation.is_set():
                current = self._transition_interrupted(
                    current,
                    cancellation,
                    cancellation_code="vme.beats.cancelled_before_analysis",
                )
                preserve_pcm = False
                return self.operations.project(current)
            try:
                pcm_mode = pcm.lstat().st_mode
            except OSError:
                pcm_mode = 0
            if (
                not stat.S_ISREG(pcm_mode)
                or stat.S_ISLNK(pcm_mode)
                or _is_junction(pcm)
                or not _real_parent_chain(pcm.parent, stop=temporary_root)
            ):
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.decode_output_missing",
                )
                preserve_pcm = False
                return self.operations.project(current)
            maximum_bytes = int(current.document["plan"]["max_pcm_bytes"])
            maximum_decode_bytes = int(current.document["plan"]["max_decode_pcm_bytes"])
            pcm_bytes = pcm.stat().st_size
            if pcm_bytes < 4 or pcm_bytes > maximum_decode_bytes or pcm_bytes % 4:
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.decode_output_invalid",
                )
                preserve_pcm = False
                return self.operations.project(current)
            if pcm_bytes > maximum_bytes:
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.source_duration_exceeded",
                )
                preserve_pcm = False
                return self.operations.project(current)
            stage = "analysis"
            try:
                with pcm.open("rb") as stream:
                    beat_map = analyze_f32le_stream(
                        stream,
                        settings=current.document["plan"]["settings"],
                        max_samples=int(current.document["plan"]["max_samples"]),
                        cancel_check=cancellation.is_set,
                    )
            except AudioBeatAnalysisCancelled:
                current = self._transition_interrupted(
                    current,
                    cancellation,
                    cancellation_code="vme.beats.analysis_cancelled",
                )
                preserve_pcm = False
                return self.operations.project(current)
            except AudioBeatAnalysisError:
                current = self.operations.transition(
                    current,
                    "failed",
                    failure_code="vme.beats.analysis_invalid_pcm",
                )
                preserve_pcm = False
                return self.operations.project(current)
            beat_map["source"].update(
                {
                    "artifact_id": current.document["plan"]["source_artifact_id"],
                    "input_bytes": current.document["plan"]["source_size_bytes"],
                    "analysis_window_seconds": current.document["plan"][
                        "max_duration_seconds"
                    ],
                }
            )
            beat_map["truncation"] = {
                "beat_limit_reached": bool(beat_map["truncated"]),
                "analysis_window_reached": False,
            }
            if cancellation.is_set():
                current = self._transition_interrupted(
                    current,
                    cancellation,
                    cancellation_code="vme.beats.cancelled_before_persist",
                )
                preserve_pcm = False
                return self.operations.project(current)
            stage = "persist"
            try:
                current = self._persist(
                    current,
                    beat_map,
                    outer_resource_evidence=outer_resource_evidence,
                    cancel_check=cancellation.is_set,
                )
            except ProductArtifactCancellationError:
                latest = self.operations.store.load(current.document_id)
                current = self._transition_interrupted(
                    latest,
                    cancellation,
                    cancellation_code="vme.beats.cancelled_during_beat_commit",
                )
                preserve_pcm = False
                return self.operations.project(current)
            cas_committed = True
            preserve_pcm = False
            release_reason = "vme_beat_analysis_completed"
            return self.operations.project(current)
        except (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError):
            raise
        except BaseException as exc:
            note_failure(
                "vme.beat_analysis_error",
                "A beat analysis raised an error; its operation was recorded as failed or as needing recovery.",
                component="vme_beat_analysis",
                error=exc,
                code="vme.beats.analysis_error",
                correlation={"operation_id": operation_id},
                log=self.operation_log,
                stage=stage,
            )
            requested_state = (
                "indeterminate"
                if stage == "persist" or cas_committed or preserve_pcm
                else "failed"
            )
            requested_code = (
                "vme.beats.persistence_indeterminate"
                if requested_state == "indeterminate"
                else "vme.beats.execution_failed"
            )
            try:
                latest = self.operations.store.load(current.document_id)
                if latest.document.get("state") not in _TERMINAL_STATES:
                    current = self.operations.transition(
                        latest,
                        requested_state,
                        failure_code=requested_code,
                    )
            except Exception as terminal_error:
                exc.add_note(
                    "VME beat terminal-state recording failed "
                    f"({type(terminal_error).__name__}); durable state is uncertain."
                )
            preserve_pcm = requested_state == "indeterminate"
            release_reason = (
                "vme_beat_waiting_for_recovery"
                if preserve_pcm
                else "vme_beat_analysis_failed"
            )
            raise VmeBeatAnalysisRuntimeError(
                "VME beat analysis did not complete"
            ) from exc
        finally:
            try:
                if not preserve_pcm:
                    try:
                        pcm.unlink(missing_ok=True)
                    except OSError:
                        if self.operation_log is not None:
                            self.operation_log.emit(
                                level="WARNING",
                                event_type="vme.beats.cleanup_failed",
                                component="vme.beats",
                                message="VME beat temporary PCM cleanup failed.",
                                correlation={
                                    "operation_id": operation_id,
                                    "capability_id": "vme.beats",
                                },
                                details={
                                    "target_sha256": hashlib.sha256(
                                        str(pcm).encode("utf-8")
                                    ).hexdigest(),
                                    "path_exposed": False,
                                },
                                outcome="cleanup_failed",
                                durable=True,
                            )
            finally:
                try:
                    self._release_resource_activity(
                        resource_operation_id,
                        release_reason,
                    )
                finally:
                    try:
                        self._release_source_if_ended(current.document_id)
                    finally:
                        with self._lock:
                            self._active.pop(operation_id, None)
                            self._active_condition.notify_all()

    def operation(self, operation_id: str, owner_id: str) -> dict[str, Any]:
        return self.operations.project(
            self.operations.require_owned(operation_id, owner_id)
        )

    def cancel(self, operation_id: str, owner_id: str) -> dict[str, Any]:
        with self._lock:
            snapshot = self.operations.require_owned(operation_id, owner_id)
            if snapshot.document.get("state") in _TERMINAL_STATES:
                return self.operations.project(snapshot)
            event = self._active.get(operation_id)
            if event is not None:
                event.set()
                result = self.operations.project(
                    self.operations.require_owned(operation_id, owner_id)
                )
                result["cancellation_requested"] = True
                return result
            cancelled = self.operations.transition(
                snapshot,
                "cancelled",
                failure_code="vme.beats.cancelled_while_inactive",
            )
            self._release_source_if_ended(cancelled.document_id)
            return self.operations.project(cancelled)

    def recover(
        self,
        context: ApplicationServiceContext,
        operation_id: str,
    ) -> dict[str, Any]:
        self._require_accepting()
        operation_deadline_ns = self._operation_deadline(context.deadline_monotonic_ns)
        snapshot = self.operations.require_owned(
            operation_id, context.principal.principal_id
        )
        if snapshot.document.get("state") in _TERMINAL_STATES:
            self._release_source_if_ended(snapshot.document_id)  # A hold an earlier process could not release.
            return self.operations.project(snapshot)
        snapshot = self.operations.begin_recovery(snapshot)
        return self._execute(
            snapshot,
            request_cancellation=context.effective_cancellation,
            deadline_monotonic_ns=operation_deadline_ns,
            recovery=True,
        )


@dataclass
class VmeBeatShutdownParticipant:
    """Stop in-process beat work before creative H2 leases are released."""

    runtime: VmeBeatAnalysisRuntime
    timeout_seconds: float = VME_BEAT_SHUTDOWN_TIMEOUT_SECONDS
    participant_id: str = "resource-analysis-vme-beats"

    def __post_init__(self) -> None:
        if not isinstance(self.runtime, VmeBeatAnalysisRuntime):
            raise TypeError("runtime must be VmeBeatAnalysisRuntime")

    def stop(self) -> Mapping[str, Any]:
        return self.runtime.shutdown(timeout_seconds=self.timeout_seconds)


# The actions handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
VME_BEAT_ACTIONS = frozenset({
    "analyze", "cancel", "capabilities", "dry_run", "events", "manual_preview", "operation", "recover",
})


def build_vme_beat_analysis_application_service_binding(
    runtime: VmeBeatAnalysisRuntime,
) -> ApplicationServiceBinding:
    """Expose the bounded audio-derived beat map through port 10190."""

    if not isinstance(runtime, VmeBeatAnalysisRuntime):
        raise TypeError("runtime must be VmeBeatAnalysisRuntime")

    def text(value: Any, field: str, *, maximum: int = 160) -> str:
        if (
            not isinstance(value, str)
            or not value
            or len(value.encode("utf-8")) > maximum
        ):
            raise ApplicationServiceError(
                "vme.beats.invalid_request", f"{field} must be bounded nonempty text"
            )
        return value

    def fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
        unexpected = sorted(set(payload) - allowed)
        if unexpected:
            raise ApplicationServiceError(
                "vme.beats.invalid_request",
                "VME beat request contains unsupported fields: "
                + ", ".join(unexpected),
            )

    def integer(
        payload: Mapping[str, Any],
        field: str,
        default: int,
        maximum: int,
        *,
        minimum: int = 0,
    ) -> int:
        value = payload.get(field, default)
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not minimum <= value <= maximum
        ):
            raise ApplicationServiceError(
                "vme.beats.invalid_request", f"{field} is outside its allowed range"
            )
        return value

    def handle(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        try:
            action = text(payload.get("action"), "action", maximum=32)
            if not isinstance(action, str) or action not in VME_BEAT_ACTIONS:
                raise ApplicationServiceError(
                    "vme.beats.action_unsupported",
                    "VME beat-analysis action is unsupported",
                )
            if action == "capabilities":
                fields(payload, {"action"})
                return runtime.availability()
            if action == "dry_run":
                fields(
                    payload,
                    {
                        "action",
                        "source_artifact_id",
                        "settings",
                        "max_duration_seconds",
                    },
                )
                return {
                    "plan": runtime.plan(
                        payload,
                        cancel_check=(
                            lambda: context.cancelled() or context.deadline_expired()
                        ),
                    ),
                    "executes": False,
                }
            if action == "manual_preview":
                fields(payload, {"action", "bpm", "duration", "offset", "max_beats"})
                return {
                    "beat_map": build_manual_beat_map(
                        bpm=payload.get("bpm", 120.0),
                        duration=payload.get("duration", 0.0),
                        offset=payload.get("offset", 0.0),
                        max_beats=payload.get(
                            "max_beats", MAX_MANUAL_BEAT_MAP_EVENTS
                        ),
                    ),
                    "executes": False,
                    "mutates_state": False,
                }
            if action == "analyze":
                fields(
                    payload,
                    {
                        "action",
                        "source_artifact_id",
                        "operation_id",
                        "idempotency_key",
                        "settings",
                        "max_duration_seconds",
                    },
                )
                return {"operation": runtime.analyze(context, payload)}
            if action == "operation":
                fields(payload, {"action", "operation_id"})
                return {
                    "operation": runtime.operation(
                        text(payload.get("operation_id"), "operation_id"),
                        context.principal.principal_id,
                    )
                }
            if action == "cancel":
                fields(payload, {"action", "operation_id"})
                return {
                    "operation": runtime.cancel(
                        text(payload.get("operation_id"), "operation_id"),
                        context.principal.principal_id,
                    )
                }
            if action == "recover":
                fields(payload, {"action", "operation_id"})
                return {
                    "operation": runtime.recover(
                        context,
                        text(payload.get("operation_id"), "operation_id"),
                    )
                }
            if action == "events":
                fields(
                    payload,
                    {"action", "operation_id", "after_cursor", "limit", "generation"},
                )
                generation = payload.get("generation")
                if generation is not None:
                    generation = text(generation, "generation", maximum=128)
                page = runtime.operations.events(
                    text(payload.get("operation_id"), "operation_id"),
                    context.principal.principal_id,
                    after_cursor=integer(payload, "after_cursor", 0, 2**63 - 1),
                    limit=integer(payload, "limit", 1000, 10_000, minimum=1),
                    generation=generation,
                )
                return {"event_page": page.as_dict()}
            raise ApplicationServiceError(
                "vme.beats.action_unsupported",
                "VME beat-analysis action is unsupported",
            )
        except ApplicationServiceError:
            raise
        except KeyError:
            raise ApplicationServiceError(
                "vme.beats.operation_not_found",
                "VME beat-analysis operation was not found",
                status=404,
            ) from None
        except VmeBeatAnalysisConflict as exc:
            raise ApplicationServiceError(
                "vme.beats.conflict", str(exc), status=409
            ) from None
        except (
            AudioBeatAnalysisError,
            ManualBeatMapError,
            ProductArtifactConflict,
            ProductArtifactError,
            TypeError,
            ValueError,
        ) as exc:
            raise ApplicationServiceError(
                "vme.beats.invalid_request", str(exc), status=400
            ) from None
        except (OSError, VmeBeatAnalysisRuntimeError):
            raise ApplicationServiceError(
                "vme.beats.runtime_failed",
                "VME beat analysis failed inside the managed runtime",
                status=503,
            ) from None

    def stream(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: Any,
    ) -> Mapping[str, Any]:
        page = handle(context, {**dict(payload), "action": "events"})["event_page"]
        delivered = 0
        replacement = page["replacement_snapshot"]
        if replacement is not None:
            if emit(
                ApplicationServiceStreamEvent(
                    1, "vme.beats.snapshot_replaced", replacement
                )
            ):
                delivered = 1
        else:
            for sequence, event in enumerate(page["events"], 1):
                if context.cancelled() or context.deadline_expired():
                    break
                if not emit(
                    ApplicationServiceStreamEvent(
                        sequence, "vme.beats.operation_event", event
                    )
                ):
                    break
                delivered = sequence
        return {
            "generation": page["generation"],
            "next_cursor": page["next_cursor"],
            "has_more": page["has_more"],
            "delivered_events": delivered,
        }

    def status() -> ApplicationCapabilityStatus:
        availability = runtime.availability()
        if availability["available"]:
            return ApplicationCapabilityStatus(
                "vme.beats",
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "Artifact-native full-band onset analysis is H2-governed, "
                    "contained, bounded, durable, and CAS-backed"
                ),
            )
        return ApplicationCapabilityStatus(
            "vme.beats",
            "degraded",
            "blocked",
            "qualified_with_limits",
            False,
            reason="VME beat analysis is blocked: "
            + ", ".join(availability["blockers"]),
        )

    return ApplicationServiceBinding("vme.beats", handle, status, stream, actions=VME_BEAT_ACTIONS)


__all__ = [
    "VME_BEAT_MAP_MEDIA_TYPE",
    "VME_BEAT_MAX_PCM_BYTES",
    "VME_BEAT_MAX_SOURCE_BYTES",
    "VME_BEAT_OPERATION_PROFILE",
    "VME_BEAT_OPERATION_SCHEMA",
    "VME_BEAT_OPERATION_SCHEMA_VERSION",
    "VME_BEAT_RECEIPT_MEDIA_TYPE",
    "VME_BEAT_SHUTDOWN_TIMEOUT_SECONDS",
    "VME_BEAT_TIMEOUT_SECONDS",
    "VmeBeatAnalysisConflict",
    "VmeBeatAnalysisRuntime",
    "VmeBeatAnalysisRuntimeError",
    "VmeBeatOperationAuthority",
    "VmeBeatShutdownParticipant",
    "build_vme_beat_analysis_application_service_binding",
]
