"""Unified application-service bindings for the private TTS engine family."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceStreamEvent,
)
from .creative_resource_leases import (
    CreativeResourceAdmissionRejected,
    CreativeResourceLeaseAuthority,
    CreativeResourceLeaseError,
    creative_activity_id,
    creative_resource_request,
)
from .job_document_store import (
    MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
    DurableJobDocumentStore,
    JobDocumentConflict,
    JobDocumentError,
    JobDocumentPageCursor,
    JobDocumentSnapshot,
)
from .job_document_operation_projection import (
    JobDocumentOperationProfile,
    JobDocumentOperationSource,
    restore_job_document_operation_sources,
)
from .log_failure_note import note_failure
from .model_cancellation import cancellation_deadline_unix_ns
from .operation_debug_log import OperationDebugLog, OperationDebugLogError
from .media_type_compatibility import same_verified_media_type
from .product_artifacts import (
    ProductArtifactError,
    ProductArtifactReference,
    ProductArtifactStore,
)
from .product_operation_contracts import (
    ProductOperationProjectionDirectory,
    normalize_product_idempotency_key,
)
from .product_operation_identity import ProductOperationIdentityConflict
from .resource_contracts import ResourceVector
from .tts_private_api import (
    MAX_TTS_REFERENCE_ARTIFACT_BYTES,
    MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES,
    TtsPrivateApiClient,
    TtsPrivateApiError,
    TtsPrivateReferenceArtifact,
    TtsPrivateUploadLifetime,
    TtsRuntimeProtocol,
    tts_audio_filename,
    tts_route_segment,
    tts_vibevoice_audio_filename,
)
from .tts_capacity_preflight import review_tts_capacity
from .tts_placement import engine_parts, normalize_part_placement
from .tts_engine_registry import TTS_ENGINES
from .tts_precision import normalize_precision, precision_options
from .tts_transcription_operations import TranscriptionOperations
from .tts_static_planning import (
    MAX_TTS_STATIC_TEXT_CHARS,
    MAX_TTS_REFERENCE_ARTIFACTS,
    TTS_TRANSCRIPTION_TASKS,
    TTS_WHISPER_SIZES,
    TtsStaticPlanningError,
    plan_tts_synthesis,
    tts_synthesis_contract_catalog,
    validate_tts_voice_identifier,
    validate_tts_worker_id,
    validate_vibevoice_reference_artifact_ids,
)


TTS_APPLICATION_OPERATION_SCHEMA = "creator.tts.operation"
TTS_APPLICATION_OPERATION_SCHEMA_VERSION = 1
TTS_APPLICATION_OPERATION_PROFILE = JobDocumentOperationProfile(
    document_schema=TTS_APPLICATION_OPERATION_SCHEMA,
    document_schema_version=TTS_APPLICATION_OPERATION_SCHEMA_VERSION,
    document_id_prefix="tts:",
    source_authority="tts.application_operation",
    mode="immediate",
)
MAX_TTS_SYNTHESIS_TEXT_CHARS = MAX_TTS_STATIC_TEXT_CHARS
TTS_VIBEVOICE_REFERENCE_RETENTION_NS = 72 * 60 * 60 * 1_000_000_000

_TERMINAL_TTS_STATES = frozenset({"cancelled", "completed", "failed"})
_PRIVATE_RESPONSE_KEYS = frozenset(
    {
        "auth",
        "directory",
        "endpoint",
        "path",
        "poll_url",
        "port",
        "process_start_token",
        "_reference_job_dir",
        "_reference_job_id",
        "reference_artifacts",
        "reference_audio",
        "reference_audios",
        "save_path",
        "storage_name",
        "token",
        "url",
        "worker_url",
        "workers_url",
        "resource_worker_bindings",
    }
)
_FORBIDDEN_SYNTHESIS_FIELDS = frozenset(
    {
        "deliver_to",
        "reference_audio",
        "reference_audios",
        "save_path",
    }
)


def _canonical_hash(value: Mapping[str, Any]) -> str:
    def plain(current: Any) -> Any:
        if isinstance(current, Mapping):
            return {str(key): plain(item) for key, item in current.items()}
        if isinstance(current, (list, tuple)):
            return [plain(item) for item in current]
        return current

    try:
        encoded = json.dumps(
            plain(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ApplicationServiceError(
            "tts.invalid_request", "TTS request must be finite JSON"
        ) from exc
    if not encoded or len(encoded) > 16 * 1024 * 1024:
        raise ApplicationServiceError(
            "tts.invalid_request", "TTS request exceeds its byte limit"
        )
    return hashlib.sha256(encoded).hexdigest()


def _text(payload: Mapping[str, Any], field: str, *, maximum: int = 256) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > maximum:
        raise ApplicationServiceError(
            "tts.invalid_request", f"{field} must be bounded nonempty text"
        )
    return value


def _product_idempotency_key(value: Any) -> str:
    try:
        return normalize_product_idempotency_key(value)
    except ValueError as exc:
        raise ApplicationServiceError(
            "tts.invalid_request",
            "idempotency_key must be bounded control-free text",
        ) from exc


def _optional_text(
    payload: Mapping[str, Any], field: str, *, maximum: int = 256
) -> str | None:
    value = payload.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > maximum:
        raise ApplicationServiceError(
            "tts.invalid_request", f"{field} must be bounded nonempty text or null"
        )
    return value


def _boolean(payload: Mapping[str, Any], field: str, default: bool) -> bool:
    value = payload.get(field, default)
    if not isinstance(value, bool):
        raise ApplicationServiceError("tts.invalid_request", f"{field} must be boolean")
    return value


def _integer(
    payload: Mapping[str, Any],
    field: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    value = payload.get(field, default)
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ApplicationServiceError(
            "tts.invalid_request", f"{field} is outside its allowed range"
        )
    return value


def _number(
    payload: Mapping[str, Any],
    field: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
) -> float:
    value = payload.get(field, default)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not minimum <= float(value) <= maximum
    ):
        raise ApplicationServiceError(
            "tts.invalid_request", f"{field} is outside its allowed range"
        )
    return float(value)


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        raise ApplicationServiceError(
            "tts.invalid_request",
            "TTS request contains unsupported fields: " + ", ".join(unexpected),
        )


def _model(payload: Mapping[str, Any]) -> str:
    value = _text(payload, "model", maximum=128)
    try:
        tts_route_segment(value, "model")
    except ValueError as exc:
        raise ApplicationServiceError("tts.invalid_request", str(exc)) from exc
    return value


def _job_id(value: str) -> str:
    try:
        return tts_route_segment(value, "job_id")
    except ValueError as exc:
        raise ApplicationServiceError("tts.invalid_request", str(exc)) from exc


def _route_segment(value: str, field: str) -> str:
    try:
        return tts_route_segment(value, field)
    except ValueError as exc:
        raise ApplicationServiceError("tts.invalid_request", str(exc)) from exc


def _sanitize_private(value: Any) -> tuple[Any, int]:
    redactions = 0

    def visit(current: Any) -> Any:
        nonlocal redactions
        if isinstance(current, Mapping):
            result: dict[str, Any] = {}
            for key, item in current.items():
                name = str(key)
                lowered = name.casefold()
                if (
                    lowered in _PRIVATE_RESPONSE_KEYS
                    or lowered.endswith("_path")
                    or lowered.endswith("_dir")
                    or lowered.endswith("_token")
                ):
                    redactions += 1
                    continue
                result[name] = visit(item)
            return result
        if isinstance(current, (list, tuple)):
            return [visit(item) for item in current]
        if isinstance(current, str) and (
            re.search(r"(?i)(?:^|\s)[a-z]:[\\/]", current)
            or "\\\\" in current
            or "file://" in current.casefold()
            or re.search(
                r"(?:^|\s)/(?:home|tmp|var|opt|srv|run|mnt|private)(?:/|\b)",
                current,
            )
        ):
            redactions += 1
            return "[private path redacted]"
        return current

    return visit(value), redactions


def _safe_result(value: Mapping[str, Any]) -> Mapping[str, Any]:
    sanitized, redactions = _sanitize_private(value)
    if not isinstance(sanitized, Mapping):
        raise TypeError("sanitized TTS result must remain an object")
    return {"upstream": dict(sanitized), "private_fields_redacted": redactions}


def _voice_consent(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    value = payload.get("consent")
    if not isinstance(value, Mapping) or set(value) != {"confirmed", "basis"}:
        raise ApplicationServiceError(
            "tts.voice_consent_required",
            "Voice use requires an exact consent object",
            status=409,
        )
    if value.get("confirmed") is not True or value.get("basis") not in {
        "authorized",
        "licensed",
        "public_domain",
        "self",
        "synthetic",
    }:
        raise ApplicationServiceError(
            "tts.voice_consent_required",
            "Voice consent is not confirmed with a supported basis",
            status=409,
        )
    receipt = {
        "confirmed": True,
        "basis": value["basis"],
        "policy": "agent-rocko.voice-consent/1",
    }
    return {**receipt, "sha256": _canonical_hash(receipt)}


def _media_signature(path: Path, media_type: str) -> bool:
    with path.open("rb") as stream:
        prefix = stream.read(16)
    checks: dict[str, Callable[[bytes], bool]] = {
        "audio/flac": lambda data: data.startswith(b"fLaC"),
        "audio/mpeg": lambda data: (
            data.startswith(b"ID3")
            or data[:2] in {b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"}
        ),
        "audio/ogg": lambda data: data.startswith(b"OggS"),
        "audio/wav": lambda data: data.startswith(b"RIFF") and data[8:12] == b"WAVE",
        "audio/x-wav": lambda data: data.startswith(b"RIFF") and data[8:12] == b"WAVE",
        "audio/mp4": lambda data: len(data) >= 12 and data[4:8] == b"ftyp",
        "application/zip": lambda data: data.startswith(b"PK"),
        "application/x-subrip": lambda _data: True,
        "application/json": lambda data: data.lstrip().startswith((b"{", b"[")),
    }
    probe = checks.get(media_type)
    return probe is not None and probe(prefix)


class TtsApplicationOperationAuthority:
    """Crash-safe exactly-once fence around mutating private TTS calls."""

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
            raise TypeError("operation_log must be OperationDebugLog or null")
        self.store = store
        self.operation_directory = operation_directory
        self.operation_log = operation_log
        self._lock = threading.RLock()
        self._source_lock = threading.Lock()
        self._registered_sources: set[str] = set()
        if self.operation_directory is not None:
            restored = restore_job_document_operation_sources(
                self.operation_directory,
                self.store,
                TTS_APPLICATION_OPERATION_PROFILE,
                component="tts_application_services",
                operation_log=self.operation_log,
            )
            with self._source_lock:
                self._registered_sources.update(restored)

    def _register_source(
        self, snapshot: JobDocumentSnapshot
    ) -> JobDocumentOperationSource:
        source = JobDocumentOperationSource.from_snapshot(
            self.store,
            TTS_APPLICATION_OPERATION_PROFILE,
            snapshot,
        )
        if self.operation_directory is not None:
            with self._source_lock:
                if source.operation_id in self._registered_sources:
                    return source
                self.operation_directory.register(source)
                self._registered_sources.add(source.operation_id)
        return source

    def _require_registered(self, snapshot: JobDocumentSnapshot) -> None:
        """Acting on a saved record needs its registration; one another owner holds is left alone."""
        try:
            self._register_source(snapshot)
        except ProductOperationIdentityConflict as exc:
            raise ApplicationServiceError(
                "tts.operation_identity_conflict",
                "The operation identifier belongs to another product operation",
                status=409,
            ) from exc

    def _tombstone_identity_conflict(
        self, snapshot: JobDocumentSnapshot,
        *, failure_code: str = "tts.operation_identity_conflict",
    ) -> None:
        # Only called for synchronous registration refusals before any effect.
        # Persist known rejection before deletion so pending-work protection
        # continues to include genuinely uncertain deleted reservations.
        snapshot = self.transition(snapshot, "rejected", failure_code=failure_code)
        self.store.delete(
            snapshot.document_id,
            expected_revision=snapshot.revision,
            command_id=(
                f"{snapshot.document['operation_id']}:identity-conflict-delete:"
                f"{snapshot.revision}"
            ),
            confirmation=f"delete:{snapshot.document_id}:{snapshot.revision}",
        )

    def _log(
        self,
        event_type: str,
        operation_id: str,
        outcome: str,
        details: Mapping[str, Any],
        *,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=("ERROR" if outcome in {"indeterminate", "rejected"} else "INFO"),
            event_type=event_type,
            component="tts.application_operations",
            message="TTS application operation state changed",
            correlation={"operation_id": operation_id},
            details=details,
            outcome=outcome,
            durable=durable,
        )

    @staticmethod
    def _document_id(operation_id: str) -> str:
        return "tts:" + operation_id

    def require_owned(self, operation_id: str, owner_id: str) -> JobDocumentSnapshot:
        snapshot = self.store.load(self._document_id(operation_id))
        if snapshot.document.get("owner_id") != owner_id:
            raise ApplicationServiceError(
                "tts.operation_not_found", "TTS operation was not found", status=404
            )
        self._require_registered(snapshot)
        return snapshot

    def _refuse_pending_transcription(self, owner_id, identity):
        # create() holds BEGIN IMMEDIATE while this callback reads committed
        # state. Competing authorities cannot both commit matching admissions.
        # Query only one matching row; do not deserialize every historical job.
        with self.store._connection() as connection:
            row = connection.execute(
                "SELECT document_id FROM job_documents WHERE document_schema=? "
                "AND json_extract(CAST(current_json AS TEXT), '$.owner_id') = ? "
                "AND json_extract(CAST(current_json AS TEXT), '$.transcription_identity.semantic_sha256') = ? "
                "AND COALESCE(json_extract(CAST(current_json AS TEXT), '$.state'), 'unknown') "
                "NOT IN ('completed', 'rejected') LIMIT 1",
                (TTS_APPLICATION_OPERATION_SCHEMA, owner_id, identity['semantic_sha256']),
            ).fetchone()
        if row is not None:
            pending = self.store.load(row['document_id'], include_deleted=True)
            if (pending.document.get('owner_id') != owner_id
                    or pending.document.get('transcription_identity', {}).get('semantic_sha256') != identity['semantic_sha256']):
                raise JobDocumentError('Transcription identity changed during admission')
            raise ApplicationServiceError(
                'tts.transcription_pending',
                'The same audio and transcription settings have an unresolved attempt. '
                f'Original transcription request ID: {pending.document["operation_id"]}. '
                'Check that request and recover its saved transcript before starting again.',
                status=409,
            )

    def reserve(
        self,
        *,
        operation_id: str,
        owner_id: str,
        idempotency_key: str,
        capability_id: str,
        action: str,
        request: Mapping[str, Any],
        model: str | None,
        transcription_identity: Mapping[str, Any] | None = None,
    ) -> tuple[JobDocumentSnapshot, bool]:
        idempotency_key = _product_idempotency_key(idempotency_key)
        request_sha256 = _canonical_hash(request)
        if transcription_identity is not None:
            transcription_identity = dict(transcription_identity)
            if (capability_id != 'tts.transcribe' or action != 'transcribe' or model != 'whisper'
                    or transcription_identity.get('schema_version') != 1
                    or set(transcription_identity) != {'schema_version', 'input_artifact_id', 'input_sha256',
                        'size_bytes', 'media_type', 'settings', 'semantic_sha256'}
                    or _canonical_hash({k: v for k, v in transcription_identity.items() if k != 'semantic_sha256'})
                        != transcription_identity['semantic_sha256']):
                raise ValueError('Invalid host transcription identity')
        document_id = self._document_id(operation_id)
        with self._lock:
            try:
                current = self.store.load(document_id)
            except KeyError:
                try:
                    current = self.store.load(document_id, include_deleted=True)
                except KeyError:
                    try:
                        created = self.store.create(
                            document_id,
                            {
                                "schema_version": TTS_APPLICATION_OPERATION_SCHEMA_VERSION,
                                "operation_id": operation_id,
                                "owner_id": owner_id,
                                "idempotency_key": idempotency_key,
                                "capability_id": capability_id,
                                "action": action,
                                "model": model,
                                "request_sha256": request_sha256,
                                "state": "reserved",
                                "donor_job_id": None,
                                "result": None,
                                "failure_code": None,
                                "attempt": 1,
                                "artifact_ids": [],
                                **({'transcription_identity': transcription_identity}
                                   if transcription_identity is not None else {}),
                            },
                            document_schema=TTS_APPLICATION_OPERATION_SCHEMA,
                            document_schema_version=(
                                TTS_APPLICATION_OPERATION_SCHEMA_VERSION
                            ),
                            command_id=f"{operation_id}:reserve",
                            before_commit=(lambda: self._refuse_pending_transcription(owner_id, transcription_identity))
                                if transcription_identity is not None else None,
                        )
                    except JobDocumentConflict as exc:
                        try:
                            current = self.store.load(document_id, include_deleted=True)
                        except KeyError:
                            raise ApplicationServiceError(
                                "tts.operation_identity_conflict",
                                "The operation identifier belongs to another product operation",
                                status=409,
                            ) from exc
                    else:
                        try:
                            self._register_source(created)
                        except ProductOperationIdentityConflict:
                            self._tombstone_identity_conflict(created)
                            raise ApplicationServiceError(
                                "tts.operation_identity_conflict",
                                "The operation identifier belongs to another product operation",
                                status=409,
                            ) from None
                        except ValueError:
                            self._tombstone_identity_conflict(
                                created, failure_code="tts.operation_registration_failed"
                            )
                            raise ApplicationServiceError(
                                "tts.operation_registration_failed",
                                "The TTS operation could not register with the operation directory; "
                                "use a new operation identifier",
                                status=409,
                            ) from None
                        self._log(
                            "tts.operation.reserved",
                            operation_id,
                            "reserved",
                            {
                                "capability_id": capability_id,
                                "action": action,
                                "model": model,
                                "request_sha256": request_sha256,
                            },
                            durable=True,
                        )
                        return created, True
                if current.deleted:
                    raise ApplicationServiceError(
                        "tts.operation_identity_conflict",
                        "The operation identifier belongs to another product operation",
                        status=409,
                    )
            document = current.document
            expected = (
                owner_id,
                idempotency_key,
                capability_id,
                action,
                model,
                request_sha256,
            )
            observed = tuple(
                document.get(name)
                for name in (
                    "owner_id",
                    "idempotency_key",
                    "capability_id",
                    "action",
                    "model",
                    "request_sha256",
                )
            )
            if (observed != expected or (transcription_identity is not None
                    and document.get('transcription_identity') is not None
                    and document['transcription_identity'] != transcription_identity)):
                raise ApplicationServiceError(
                    "tts.idempotency_conflict",
                    "TTS operation identity was reused with different inputs",
                    status=409,
                )
            self._require_registered(current)
            self._log(
                "tts.operation.replayed",
                operation_id,
                str(document.get("state") or "unknown"),
                {"revision": current.revision, "request_sha256": request_sha256},
            )
            return current, False

    def transition(
        self,
        snapshot: JobDocumentSnapshot,
        state: str,
        *,
        result: Mapping[str, Any] | None = None,
        donor_job_id: str | None = None,
        failure_code: str | None = None,
    ) -> JobDocumentSnapshot:
        document = dict(snapshot.document)
        document.update(
            state=state,
            result=None if result is None else dict(result),
            donor_job_id=donor_job_id,
            failure_code=failure_code,
        )
        updated = self.store.save(
            snapshot.document_id,
            document,
            expected_revision=snapshot.revision,
            command_id=(f"{document['operation_id']}:{state}:{snapshot.revision + 1}"),
        )
        self._log(
            "tts.operation.transitioned",
            str(document["operation_id"]),
            state,
            {
                "revision": updated.revision,
                "failure_code": failure_code,
                "private_job_id_sha256": (
                    None
                    if donor_job_id is None
                    else hashlib.sha256(donor_job_id.encode("utf-8")).hexdigest()
                ),
            },
            durable=state in {"completed", "indeterminate", "rejected"},
        )
        return updated

    def append_artifact(
        self, snapshot: JobDocumentSnapshot, artifact_id: str
    ) -> JobDocumentSnapshot:
        current = self.store.load(snapshot.document_id)
        document = dict(current.document)
        artifact_ids = list(document.get("artifact_ids") or [])
        if artifact_id in artifact_ids:
            return current
        artifact_ids.append(artifact_id)
        document["artifact_ids"] = artifact_ids
        updated = self.store.save(
            current.document_id,
            document,
            expected_revision=current.revision,
            command_id=f"{document['operation_id']}:artifact:{current.revision + 1}",
        )
        self._log(
            "tts.operation.artifact_linked",
            str(document["operation_id"]),
            "persisted",
            {"artifact_id": artifact_id, "revision": updated.revision},
            durable=True,
        )
        return updated


# The actions transcription() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
TTS_TRANSCRIBE_ACTIONS = frozenset({"recover_result", "transcribe"})


# The actions synthesis() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
TTS_SYNTHESIZE_ACTIONS = frozenset({
    "cancel", "dry_run", "edit_chunk", "generate_srt", "history", "output_import", "reference_cleanup",
    "rerun_chunk", "srt_import", "status", "submit", "timing_import", "verification",
})


# The actions manage() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
TTS_MANAGE_ACTIONS = frozenset({
    "about", "cache_clear", "cache_preview", "capabilities", "catalog", "chunk_audio_import", "connect", "devices",
    "diagnostics", "disk", "environment", "gateway_logs", "job", "job_delete", "job_manifest", "job_output_info",
    "job_recover", "job_verification", "job_zip_import", "jobs", "load", "model_capabilities", "model_voices",
    "project", "project_delete", "project_zip_import", "projects", "scale", "setup_status", "status", "stop",
    "transcription_status", "unload", "version", "voice_audio_import", "voice_delete", "voice_import",
    "voice_info", "voice_rename", "voice_transcribe", "voices", "whisper_load", "whisper_status", "whisper_unload",
    "worker_logs", "worker_restart", "worker_review", "worker_spawn", "worker_stop", "worker_unload", "workers",
})


# CLI27: Speech history scans at most this many store pages per request.
_HISTORY_SCAN_PAGES = 32
_HISTORY_UNREADABLE = "tts.history_record_unreadable"
# CLI27: the public after_operation_id bound (UTF-8 bytes); a listed operation_id must fit it to be a cursor.
_HISTORY_CURSOR_MAX_BYTES = 160


def _note_history_unreadable(checked: Any) -> None:
    """CLI27: one saved TTS operation row history could not read; it is left exactly as saved."""
    note_failure(
        _HISTORY_UNREADABLE,
        "A saved Speech operation record could not be read or lacks required fields; "
        "it was left as saved and not listed in history.",
        component="tts_application_services",
        code=_HISTORY_UNREADABLE,
        error=getattr(checked, "error", None),
        correlation={"document_id": checked.document_id},
    )


def _history_entry(
    authority: TtsApplicationOperationAuthority, row: JobDocumentSnapshot
) -> dict[str, Any] | None:
    """CLI27: the history projection of one verified owned operation, else None if malformed.

    Every projected field keeps its saved type: a nonempty text operation_id that names this row
    and fits the public after_operation_id bound (so it can always be handed back as a cursor);
    text action and state; a text or null model; a missing, null or text donor_job_id; and a
    missing, null or list artifact_ids whose entries are all text.
    """
    document = row.document
    operation_id = document.get("operation_id")
    action = document.get("action")
    state = document.get("state")
    model = document.get("model")
    donor_job_id = document.get("donor_job_id")
    artifact_ids = document.get("artifact_ids")
    if artifact_ids is None:
        artifact_ids = ()
    if (
        not isinstance(operation_id, str)
        or not operation_id
        or len(operation_id.encode("utf-8")) > _HISTORY_CURSOR_MAX_BYTES
        or authority._document_id(operation_id) != row.document_id
        or not isinstance(action, str)
        or not isinstance(state, str)
        or "model" not in document
        or (model is not None and not isinstance(model, str))
        or (donor_job_id is not None and not isinstance(donor_job_id, str))
        or not isinstance(artifact_ids, (list, tuple))
        or not all(isinstance(artifact_id, str) for artifact_id in artifact_ids)
    ):
        return None
    return {
        "operation_id": operation_id,
        "action": action,
        "model": model,
        "submission_state": state,
        "private_job_confirmed": bool(donor_job_id),
        "artifact_ids": list(artifact_ids)[:16],
        "artifact_count": len(artifact_ids),
        "created_at_ns": row.created_at_ns,
        "updated_at_ns": row.updated_at_ns,
    }


def build_tts_application_service_bindings(
    runtime: TtsRuntimeProtocol | None,
    artifact_store: ProductArtifactStore,
    operation_store: DurableJobDocumentStore,
    *,
    operation_directory: ProductOperationProjectionDirectory | None = None,
    operation_log: OperationDebugLog | None = None,
    resource_authority: CreativeResourceLeaseAuthority | None = None,
    resource_vector: ResourceVector | None = None,
    runtime_starter: Callable[[ApplicationServiceContext], object] | None = None,
    runtime_stopper: Callable[[Callable[[], None]], Mapping[str, object]] | None = None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Bind TTS without exposing a donor route proxy or private listener."""

    if not isinstance(artifact_store, ProductArtifactStore):
        raise TypeError("artifact_store must be ProductArtifactStore")
    if runtime_starter is not None and (runtime is None or not callable(runtime_starter)):
        raise ValueError("runtime_starter requires a runtime and a callable starter")
    if (resource_authority is None) != (resource_vector is None):
        raise ValueError(
            "resource_authority and resource_vector must be configured together"
        )
    if resource_authority is not None and not isinstance(
        resource_authority, CreativeResourceLeaseAuthority
    ):
        raise TypeError("resource_authority has the wrong type")
    if resource_vector is not None and not isinstance(resource_vector, ResourceVector):
        raise TypeError("resource_vector must be a ResourceVector or null")
    authority = TtsApplicationOperationAuthority(
        operation_store,
        operation_directory=operation_directory,
        operation_log=operation_log,
    )

    def admit_tts_resources(operation_id: str) -> None:
        if resource_authority is None or resource_vector is None:
            return
        now_ns = max(time.time_ns(), 1)
        existing = resource_authority.get(operation_id)
        request = (
            existing.request
            if existing is not None
            else creative_resource_request(
                capability_id="tts.synthesize",
                operation_id=operation_id,
                workload_kind="tts",
                owner_instance_id=resource_authority.owner_instance_id,
                requested=ResourceVector.from_dict({
                    **resource_vector.as_dict(),
                    # One serial finishing lane per job. Model workers keep
                    # their separate residency and inference reservations.
                    "cpu_millicores": max(1000, resource_vector.cpu_millicores),
                }),
                submitted_at_ns=now_ns,
            )
        )
        record = resource_authority.admit(
            request,
            capability_id="tts.synthesize",
            activity_kind="tts_job",
            activity_id=creative_activity_id("tts.synthesize", operation_id),
            now_ns=now_ns,
        )
        if record.status != "active":
            raise CreativeResourceLeaseError(
                "TTS resource activity is already terminal"
            )

    def reconcile_tts_resources(
        operation_id: str,
        donor_job_id: str,
        upstream: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        if resource_authority is None:
            return None
        existing = resource_authority.get(operation_id)
        if existing is None or existing.status == "prepared":
            admit_tts_resources(operation_id)
        resource_authority.attach_external_job(
            operation_id, donor_job_id, now_ns=max(time.time_ns(), 1)
        )
        status = upstream.get("status")
        if not isinstance(status, str) or not status:
            raise CreativeResourceLeaseError(
                "private TTS job status omitted its lifecycle state"
            )
        bindings = upstream.get("resource_worker_bindings", ())
        if bindings is None:
            bindings = ()
        if isinstance(bindings, (str, bytes)) or not isinstance(
            bindings, (list, tuple)
        ):
            raise CreativeResourceLeaseError(
                "private TTS worker binding history is malformed"
            )
        resource_authority.observe_external_status(
            operation_id,
            status,
            now_ns=max(time.time_ns(), 1),
            worker_bindings=bindings,
        )
        return resource_authority.public_summary(operation_id)

    def client(
        context: ApplicationServiceContext, *, timeout_seconds: float | None = None
    ) -> TtsPrivateApiClient:
        if runtime is None:
            raise ApplicationServiceError(
                "tts.runtime_unavailable",
                "The private TTS runtime is disabled",
                status=503,
            )
        status = runtime.status()
        if not bool(getattr(status, "ready", False)):
            message = "The private TTS runtime is not ready"
            step = None
            if runtime_starter is not None and managed_runtime_state() == "stopped":
                # Source243: the way forward, typed. Not "covered": whether it needs the person's card depends on
                # which Full auto stops they chose, which this service doesn't know.
                step = {"tool_id": "application.tts.manage", "action": "connect", "covered": False}
                message += (
                    ". Use tts.manage action connect to start the installed gateway "
                    "without loading weights, then inspect status/workers. If no "
                    "suitable model is ready, review and execute tts.manage action "
                    "load, then observe readiness before synthesis. This read did "
                    "not start the gateway or load any model."
                )
            else:
                message += "; inspect tts.manage action gateway_logs for diagnostics"
            raise ApplicationServiceError(
                "tts.runtime_unavailable", message, status=503, next_step=step,
            )
        timeout = 30.0 if timeout_seconds is None else timeout_seconds
        if timeout_seconds is None and context.deadline_monotonic_ns is not None:
            remaining = (context.deadline_monotonic_ns - time.monotonic_ns()) / 1e9
            if remaining <= 0:
                raise ApplicationServiceError(
                    "tts.deadline_expired",
                    "The TTS request deadline expired",
                    status=408,
                )
            timeout = min(900.0, max(0.05, remaining))
        return TtsPrivateApiClient.from_runtime(
            runtime, timeout_seconds=timeout, operation_log=operation_log
        )

    def call_json(
        context: ApplicationServiceContext,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
        *, worker_load: bool = False,
    ) -> Mapping[str, Any]:
        # Cold worker loads can take minutes. Existing caller deadlines still
        # win; a caller without one gets the same bound as the native UI.
        api = (client(context, timeout_seconds=900.0)
               if worker_load and context.deadline_monotonic_ns is None else client(context))
        if worker_load and path.endswith('/srt'):
            # Settle the guarded command before its caller's timeout, leaving
            # a bounded margin even for callers with a shorter own deadline.
            margin = min(30.0, api.timeout_seconds * 0.1)
            api = client(context, timeout_seconds=max(0.05, api.timeout_seconds - margin))
        if worker_load and method == "POST":
            parsed = urllib.parse.urlsplit(path)
            query = dict(urllib.parse.parse_qsl(parsed.query))
            if parsed.path.startswith("/api/models/") and parsed.path.endswith("/load") and query.get("wait") == "true":
                # Leave time to deliver the gateway's observable 202 response;
                # never race its wait_for deadline against the HTTP timeout.
                remaining_wait = api.timeout_seconds - 30.0
                if remaining_wait < 1:
                    query["wait"] = "false"
                else:
                    query["wait_timeout"] = str(min(float(query.get("wait_timeout", "55")), remaining_wait))
                path = urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(query)))
        return api.request_json(method, path, payload=payload)

    def checked_load_result(value, placement):
        if placement is not None and (
            value.get("placement") != placement
            or value.get("placement_source") != "explicit"
        ):
            raise ApplicationServiceError(
                "tts.placement_unsupported_by_gateway",
                "The speech service did not confirm the requested part placement. "
                "Inspect its workers before retrying; update the speech runtime to use custom placement.",
                status=409,
            )
        return _safe_result(value)

    def _reference_pin_id(operation_id: str, slot: int) -> str:
        digest = hashlib.sha256(
            (
                "agent-rocko.tts.vibevoice-reference-pin.v1\0"
                f"{operation_id}\0{slot}"
            ).encode("utf-8")
        ).hexdigest()
        return f"tts-vibevoice-pin:{digest}"

    def pin_vibevoice_references(
        operation_id: str, artifact_ids: tuple[str, ...]
    ) -> tuple[str, ...]:
        created_at_ns = max(time.time_ns(), 1)
        created: list[tuple[str, str]] = []
        try:
            for slot, artifact_id in enumerate(artifact_ids, start=1):
                reference_id = _reference_pin_id(operation_id, slot)
                _reference, was_created = artifact_store.ensure_reference(
                    ProductArtifactReference(
                        reference_id=reference_id,
                        artifact_id=artifact_id,
                        owner_kind="operation",
                        owner_id=operation_id,
                        purpose=f"tts.vibevoice.reference.{slot}",
                        created_at_ns=created_at_ns,
                        retain_until_ns=None,
                    )
                )
                if was_created:
                    created.append((reference_id, artifact_id))
            return tuple(reference_id for reference_id, _artifact_id in created)
        except BaseException as error:
            try:
                for reference_id, artifact_id in reversed(created):
                    artifact_store.remove_reference(
                        reference_id,
                        expected_artifact_id=artifact_id,
                        now_ns=max(time.time_ns(), 1),
                    )
            except BaseException as cleanup_error:
                cleanup_error.add_note(
                    "VibeVoice reference pinning also failed before cleanup"
                )
                raise cleanup_error from error
            raise

    def release_vibevoice_references(
        operation_id: str, artifact_ids: tuple[str, ...]
    ) -> int:
        released = 0
        for slot in range(len(artifact_ids), 0, -1):
            artifact_id = artifact_ids[slot - 1]
            reference_id = _reference_pin_id(operation_id, slot)
            existing = artifact_store.get_reference(reference_id)
            if existing is None:
                continue
            if (
                existing.artifact_id != artifact_id
                or existing.owner_kind != "operation"
                or existing.owner_id != operation_id
                or existing.purpose != f"tts.vibevoice.reference.{slot}"
            ):
                raise ProductArtifactError(
                    "VibeVoice reference pin ownership is inconsistent"
                )
            released += int(
                artifact_store.remove_reference(
                    reference_id,
                    expected_artifact_id=artifact_id,
                    now_ns=max(time.time_ns(), 1),
                )
            )
        return released

    def remove_created_vibevoice_references(
        operation_id: str,
        artifact_ids: tuple[str, ...],
        created_reference_ids: tuple[str, ...],
    ) -> int:
        """Remove only pins created by the current precommit attempt."""

        created = frozenset(created_reference_ids)
        removed = 0
        for slot in range(len(artifact_ids), 0, -1):
            reference_id = _reference_pin_id(operation_id, slot)
            if reference_id not in created:
                continue
            removed += int(
                artifact_store.remove_reference(
                    reference_id,
                    expected_artifact_id=artifact_ids[slot - 1],
                    now_ns=max(time.time_ns(), 1),
                )
            )
        return removed

    def probe_vibevoice_references(operation_id: str) -> tuple[str, ...]:
        """Recover ordered pins by four exact identities, never a prefix scan."""

        observed: list[str | None] = []
        for slot in range(1, MAX_TTS_REFERENCE_ARTIFACTS + 1):
            reference = artifact_store.get_reference(
                _reference_pin_id(operation_id, slot)
            )
            if reference is None:
                observed.append(None)
                continue
            if (
                reference.owner_kind != "operation"
                or reference.owner_id != operation_id
                or reference.purpose != f"tts.vibevoice.reference.{slot}"
            ):
                raise ProductArtifactError(
                    "VibeVoice reference pin ownership is inconsistent"
                )
            observed.append(reference.artifact_id)
        populated = [item for item in observed if item is not None]
        if observed[: len(populated)] != populated or any(
            item is not None for item in observed[len(populated) :]
        ):
            raise ProductArtifactError("VibeVoice reference pin slots are not contiguous")
        return tuple(populated)

    def vibevoice_reference_manifests(
        artifact_ids: tuple[str, ...]
    ) -> tuple[Any, ...]:
        manifests: list[Any] = []
        total = 0
        for artifact_id in artifact_ids:
            manifest = artifact_store.require(artifact_id)
            if manifest.size_bytes > MAX_TTS_REFERENCE_ARTIFACT_BYTES:
                raise ApplicationServiceError(
                    "tts.input_too_large",
                    "A VibeVoice reference exceeds 50 MiB",
                    status=413,
                )
            total += manifest.size_bytes
            if total > MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES:
                raise ApplicationServiceError(
                    "tts.input_too_large",
                    "VibeVoice references exceed 200 MiB in aggregate",
                    status=413,
                )
            try:
                tts_vibevoice_audio_filename(
                    manifest.media_type, manifest.artifact_id
                )
            except ValueError as exc:
                raise ApplicationServiceError(
                    "tts.invalid_reference_media",
                    "A VibeVoice reference has an unsupported audio media type",
                    status=415,
                ) from exc
            manifests.append(manifest)
        return tuple(manifests)

    def import_private_artifact(
        context: ApplicationServiceContext,
        *,
        path: str,
        artifact_kind: str,
        operation_id: str,
        maximum: int | None = None,
        parent_artifact_ids: tuple[str, ...] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".tts-import-", dir=artifact_store.temporary_root
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            with temporary.open("wb") as stream:
                private_client = client(context)
                if maximum is None:
                    receipt = private_client.download(path, stream)
                else:
                    receipt = private_client.download(path, stream, maximum=maximum)
                stream.flush()
                os.fsync(stream.fileno())
            if not _media_signature(temporary, receipt.media_type):
                raise ApplicationServiceError(
                    "tts.output_invalid",
                    "TTS output signature does not match its media type",
                    status=502,
                )
            artifact_id = f"sha256:{receipt.sha256}"
            artifact = artifact_store.get(artifact_id)
            deduplicated = artifact is not None
            if artifact is None:
                artifact = artifact_store.put_file(
                    temporary,
                    media_type=receipt.media_type,
                    producer="agent-rocko.tts",
                    operation_id=operation_id,
                    job_id=f"tts:{operation_id}",
                    parent_artifact_ids=parent_artifact_ids,
                    provenance={
                        "private_route_sha256": hashlib.sha256(
                            path.encode("utf-8")
                        ).hexdigest(),
                        "transfer_sha256": receipt.sha256,
                    },
                    metadata={
                        "artifact_kind": artifact_kind,
                        "technical_validation": "media_signature_passed",
                        **dict(metadata or {}),
                    },
                )
            else:
                artifact = artifact_store.verify(artifact_id)
                if parent_artifact_ids and (
                    artifact.parent_artifact_ids != parent_artifact_ids
                ):
                    raise ApplicationServiceError(
                        "tts.output_lineage_conflict",
                        "Existing TTS output has different immutable lineage",
                        status=409,
                    )
                if (
                    artifact.size_bytes != receipt.size_bytes
                    or not same_verified_media_type(artifact.media_type, receipt.media_type)
                ):
                    raise ApplicationServiceError(
                        "tts.output_integrity_failed",
                        "Existing artifact metadata disagrees with the private transfer",
                        status=502,
                    )
            if artifact.artifact_id != artifact_id:
                raise ApplicationServiceError(
                    "tts.output_integrity_failed",
                    "TTS artifact hash changed during import",
                    status=502,
                )
            public_artifact = artifact.as_dict()
            public_artifact.pop("relative_path", None)
            return {
                "operation_id": operation_id,
                "artifact_kind": artifact_kind,
                "artifact": public_artifact,
                "technical_validation": {
                    "valid": True,
                    "media_signature": "passed",
                    "size_bytes": receipt.size_bytes,
                    "sha256": receipt.sha256,
                    "deduplicated": deduplicated,
                },
                "perceptual_review": {"status": "not_run"},
            }
        finally:
            temporary.unlink(missing_ok=True)

    def _guarded_effect(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        *,
        capability_id: str,
        action: str,
        model: str | None,
        effect: Callable[[], Mapping[str, Any]],
        resource_external_job_id: str | None = None,
        before_effect: Callable[[], None] | None = None,
        transcription_identity: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        operation_id = _text(payload, "operation_id", maximum=160)
        idempotency_key = _product_idempotency_key(payload.get("idempotency_key"))
        reservation, fresh = authority.reserve(
            operation_id=operation_id,
            owner_id=context.principal.principal_id,
            idempotency_key=idempotency_key,
            capability_id=capability_id,
            action=action,
            request=payload,
            model=model,
            transcription_identity=transcription_identity,
        )
        if not fresh:
            state = reservation.document["state"]
            if state == "completed":
                result = reservation.document.get("result")
                if not isinstance(result, Mapping):
                    raise ApplicationServiceError(
                        "tts.operation_corrupt",
                        "Stored TTS result is invalid",
                        status=500,
                    )
                return dict(result)
            if state == "rejected":
                raise ApplicationServiceError(
                    "tts.prior_request_rejected",
                    "The exact prior TTS request was rejected",
                    status=409,
                )
            raise ApplicationServiceError(
                "tts.indeterminate_prior_attempt",
                "The prior TTS attempt is not safe to submit automatically",
                status=409,
            )
        if context.cancelled():
            authority.transition(
                reservation, "rejected", failure_code="tts.cancelled_before_effect"
            )
            raise ApplicationServiceError(
                "tts.cancelled",
                "TTS request was cancelled before execution",
                status=409,
            )
        resource_admitted = False
        newly_admitted_command_lease = False
        pre_dispatch_client = action in {"job_recover", "rerun_chunk"}
        # A submit's ApplicationServiceError 408/503 comes from client(), before transmission.
        pre_dispatch_effect = pre_dispatch_client or (
            capability_id == "tts.synthesize" and action == "submit"
        )

        def release_new_command_lease() -> None:
            if not newly_admitted_command_lease:
                return
            try:
                resource_authority.release(
                    operation_id,
                    now_ns=max(time.time_ns(), 1),
                    reason="tts_predispatch_rejected",
                )
            except Exception as cleanup_error:
                note_failure(
                    "tts.predispatch_lease_unreleased",
                    "TTS pre-dispatch command lease could not be released; "
                    "the original client error is preserved.",
                    component="tts_application_services",
                    code="tts.predispatch_lease_unreleased",
                    error=cleanup_error,
                    correlation={"operation_id": operation_id},
                )

        def settle_predispatch_failure(exc: ApplicationServiceError) -> None:
            if exc.status not in {408, 503}:
                return
            try:
                authority.transition(
                    reservation, "rejected", failure_code=exc.code
                )
            except Exception as settle_error:
                note_failure(
                    "tts.predispatch_rejection_unsettled",
                    "TTS pre-dispatch rejection could not be persisted; "
                    "the original client error is preserved.",
                    component="tts_application_services",
                    code="tts.predispatch_rejection_unsettled",
                    error=settle_error,
                    correlation={"operation_id": operation_id},
                )
            release_new_command_lease()

        if pre_dispatch_client:
            # Replay already returned. 503/408 from client() is pre-dispatch.
            try:
                client(context)
            except ApplicationServiceError as exc:
                settle_predispatch_failure(exc)
                raise
        resource_governed = capability_id == "tts.synthesize" and action in {
            "job_recover",
            "rerun_chunk",
            "submit",
        }
        if resource_governed:
            prior_resources = (None if resource_authority is None
                               else resource_authority.get(operation_id))
            if (prior_resources is not None
                    and prior_resources.request.requested.cpu_millicores < 1000):
                # Do not rewrite an old booking or release possibly live work.
                # Status/collection remain available; only a new native effect
                # needs the finishing lane admitted under the current floor.
                authority.transition(reservation, "rejected",
                    failure_code="tts.resource_reservation_too_small")
                raise ApplicationServiceError(
                    "tts.resource_reservation_too_small",
                    "This saved Speech reservation cannot cover audio finishing. "
                    "Check the existing job first; use a new operation for new work.",
                    status=409,
                )
            try:
                admit_tts_resources(operation_id)
                resource_admitted = resource_authority is not None
                newly_admitted_command_lease = (
                    resource_admitted and prior_resources is None
                )
                if resource_admitted and resource_external_job_id is not None:
                    resource_authority.attach_external_job(
                        operation_id,
                        resource_external_job_id,
                        now_ns=max(time.time_ns(), 1),
                    )
            except CreativeResourceAdmissionRejected:
                authority.transition(
                    reservation,
                    "rejected",
                    failure_code="tts.resource_admission_rejected",
                )
                if resource_authority is not None:
                    resource_authority.release(
                        operation_id,
                        now_ns=max(time.time_ns(), 1),
                        reason="tts_resource_admission_rejected",
                    )
                raise
            except CreativeResourceLeaseError:
                authority.transition(
                    reservation,
                    "rejected",
                    failure_code="tts.resource_ownership_not_established",
                )
                if (
                    resource_authority is not None
                    and resource_authority.get(operation_id) is not None
                ):
                    resource_authority.release(
                        operation_id,
                        now_ns=max(time.time_ns(), 1),
                        reason="tts_resource_ownership_not_established",
                    )
                raise
        if before_effect is not None:
            try:
                before_effect()
            except ApplicationServiceError as exc:
                # Preparation has not submitted any model request. Preserve a
                # definite rejection rather than an ambiguous prior attempt.
                authority.transition(reservation, "rejected", failure_code=exc.code)
                release_new_command_lease()
                raise
        try:
            result = dict(effect())
        except ApplicationServiceError as exc:
            if pre_dispatch_effect:
                settle_predispatch_failure(exc)
            raise
        except TtsPrivateApiError as exc:
            authority.transition(
                reservation,
                "indeterminate"
                if exc.ambiguous or exc.status is None or exc.status >= 500
                else "rejected",
                failure_code=(
                    "tts.private_outcome_unknown"
                    if exc.ambiguous or exc.status is None or exc.status >= 500
                    else "tts.private_rejected"
                ),
            )
            if resource_admitted and not (
                exc.ambiguous or exc.status is None or exc.status >= 500
            ):
                resource_authority.release(
                    operation_id,
                    now_ns=max(time.time_ns(), 1),
                    reason="tts_submission_rejected",
                )
            raise
        donor_job_id = resource_external_job_id
        upstream = result.get("upstream")
        if isinstance(upstream, Mapping) and isinstance(upstream.get("job_id"), str):
            observed_job_id = upstream["job_id"]
            if donor_job_id not in {None, observed_job_id}:
                authority.transition(
                    reservation,
                    "indeterminate",
                    failure_code="tts.private_job_identity_changed",
                )
                raise CreativeResourceLeaseError(
                    "TTS recovery response changed its exact private job identity"
                )
            donor_job_id = observed_job_id
        if resource_admitted and donor_job_id is None:
            authority.transition(
                reservation,
                "indeterminate",
                failure_code="tts.private_job_identity_missing",
            )
            raise CreativeResourceLeaseError(
                "TTS submission succeeded without an exact private job identity"
            )
        if resource_admitted and donor_job_id is not None:
            resource_authority.attach_external_job(
                operation_id,
                donor_job_id,
                now_ns=max(time.time_ns(), 1),
            )
            result["resource"] = resource_authority.public_summary(operation_id)
        authority.transition(
            reservation,
            "completed",
            result=result,
            donor_job_id=donor_job_id,
        )
        return result

    in_flight = {"effects": 0}
    in_flight_lock = threading.Lock()

    def effects_in_flight() -> int:
        with in_flight_lock:
            return in_flight["effects"]

    def guarded_effect(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        *,
        capability_id: str,
        action: str,
        **arguments: Any,
    ) -> Mapping[str, Any]:
        """sw23b: counts each speech effect in flight (stop itself excluded) from before its before_effect to its
        end, so a stop under the supervisor's lifecycle lock never ends the gateway under a load or a submission."""
        counted = not (capability_id == "tts.manage" and action == "stop")
        if counted:
            with in_flight_lock:
                in_flight["effects"] += 1
        try:
            return _guarded_effect(context, payload, capability_id=capability_id, action=action, **arguments)
        finally:
            if counted:
                with in_flight_lock:
                    in_flight["effects"] -= 1

    def model_request(payload: Mapping[str, Any]) -> dict[str, Any]:
        request = payload.get("request")
        if not isinstance(request, Mapping):
            raise ApplicationServiceError(
                "tts.invalid_request", "request must be an object"
            )
        if set(request) & _FORBIDDEN_SYNTHESIS_FIELDS:
            raise ApplicationServiceError(
                "tts.private_path_forbidden",
                "TTS requests cannot contain paths or raw reference-audio fields",
            )
        text = request.get("text")
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > MAX_TTS_SYNTHESIS_TEXT_CHARS
        ):
            raise ApplicationServiceError(
                "tts.invalid_request", "TTS text is empty or exceeds its limit"
            )
        return dict(request)

    def prepare_model_load(context: ApplicationServiceContext) -> None:
        def check_request() -> None:
            if context.cancelled():
                raise ApplicationServiceError(
                    "tts.cancelled", "TTS request was cancelled before model loading", status=409
                )
            if (
                context.deadline_monotonic_ns is not None
                and time.monotonic_ns() >= context.deadline_monotonic_ns
            ):
                raise ApplicationServiceError(
                    "tts.deadline_expired", "The TTS request deadline expired", status=408
                )

        check_request()
        if runtime_starter is not None:
            try:
                runtime_starter(context)
            except Exception as exc:
                if operation_log is not None:
                    try:
                        operation_log.exception(
                            event_type="tts.gateway_start.failed",
                            component="tts.application_services",
                            message="Private TTS gateway startup failed",
                            error=exc,
                            correlation={"request_id": context.request_id},
                        )
                    except (OSError, OperationDebugLogError):
                        # An unavailable diagnostics disk must not turn a
                        # known pre-model failure into an ambiguous operation.
                        pass
                check_request()
                raise ApplicationServiceError(
                    "tts.gateway_start_failed",
                    "The private TTS gateway could not start; check the application diagnostics",
                    status=503,
                ) from None
        check_request()
        client(context)

    def managed_runtime_state() -> str:
        try:
            running = getattr(runtime, "gateway_running", None)
        except Exception:
            return "unknown"
        return "running" if running is True else "stopped" if running is False else "unknown"

    # sw23 (the user's decision 1 of 11-16) and sw23b: stop ends only the speech gateway. By default it is refused
    # while any worker is registered (loaded, loading or busy), while another speech effect is in flight, or when the
    # gateway's workers can't be read; it then never cuts a job or a load and adds no lease code, because unload
    # releases each model's claims. force, with confirmation "stop:force" (the user's word of 11-17), stops anyway
    # through the same path: the gateway's own shutdown ends its workers and settles their claims as AR's own
    # shutdown does; a gateway that doesn't answer is ended as a crashed one is: its workers (each in its own
    # session) keep running with their resource claims until its next start ends them (kill_orphan_workers), marks
    # their jobs failed (recover_stale_running_jobs) and releases the claims of exited workers (its health loop's
    # recover_stopped_speech_resources). Without process containment AR's stop ends the workers by their script;
    # their claims are then still held until that next start. No new release code (the auditor, point 9).
    STOP_REFUSAL_CHARS = 1000  # ApplicationServiceError keeps 1024 characters.
    STOP_WORKERS_READ_SECONDS = 5.0  # The read under the supervisor's lifecycle lock must not hold that lock long.
    STOP_FORCE_CONFIRMATION = "stop:force"
    STOP_FORCE_WORDS = (' To stop anyway, send stop again with a new operation_id and idempotency_key, "force":true '
                        'and "confirmation":"stop:force": this ends ')
    STOP_NOT_ANSWERING = ("The speech gateway is not answering, so its workers cannot be checked; nothing was "
                          "stopped. Restarting Agent Rocko ends it." + STOP_FORCE_WORDS
                          + "the gateway and any workers it could not report, and any job they are running.")
    STOP_IN_PROGRESS = ("Another speech action is in progress; nothing was stopped. Try again when it has finished."
                        + STOP_FORCE_WORDS + "the gateway under that action.")
    UNLOAD_CALL = ('{"action":"unload","model":"%s","dry_run":false,"confirmation":"unload:%s",'
                   '"operation_id":"<new>","idempotency_key":"<new>"}')

    def worker_word(worker: Mapping[str, Any], key: str) -> str:
        return re.sub(r"[^A-Za-z0-9_.:-]", "?", str(worker.get(key) or "unknown"))[:64]

    def read_workers(context: ApplicationServiceContext) -> tuple[Mapping[str, Any], ...] | None:
        """The gateway's registered workers; () when it isn't running; None when they can't be read: no answer
        within STOP_WORKERS_READ_SECONDS, or anything but a list of objects."""
        if managed_runtime_state() == "stopped":
            return ()
        try:
            listed = client(context, timeout_seconds=STOP_WORKERS_READ_SECONDS).request_json("GET", "/api/workers")
        except (ApplicationServiceError, TtsPrivateApiError, OSError, ValueError) as error:
            note_failure("tts.gateway_workers_unreadable",
                         "The speech gateway's worker list could not be read, so it is treated as not answering.",
                         component="tts_application_services", error=error,
                         code="tts.gateway_workers_unreadable", log=operation_log,
                         correlation={"request_id": context.request_id})
            return None
        workers = listed.get("workers") if isinstance(listed, Mapping) else None
        if not isinstance(workers, (list, tuple)) or not all(isinstance(w, Mapping) for w in workers):
            return None
        return tuple(workers)

    def jobs_running(workers: tuple[Mapping[str, Any], ...]) -> int:
        jobs = {str(w.get("current_job")) for w in workers if w.get("current_job")}
        return len(jobs) + sum(1 for w in workers if not w.get("current_job") and worker_word(w, "status") == "busy")

    def workers_loaded_message(workers: tuple[Mapping[str, Any], ...]) -> str:
        entries = [f"{worker_word(w, 'worker_id')} ({worker_word(w, 'model')}, {worker_word(w, 'status')})"
                   for w in workers[:32]]
        every_model = list(dict.fromkeys(worker_word(w, "model") for w in workers))
        models = every_model[:32]
        tail = ((" A busy worker is running a job: let it finish before its unload." if jobs_running(workers) else "")
                + " Then stop again with a new operation_id and idempotency_key."
                + STOP_FORCE_WORDS + "the listed workers and any job they are running.")

        def text(shown_workers: int, shown_models: int) -> str:
            named = ", ".join(entries[:shown_workers]) + (
                f" and {len(workers) - shown_workers} more (read workers)" if shown_workers < len(workers) else "")
            calls = "; ".join(UNLOAD_CALL % (model, model) for model in models[:shown_models]) + (
                f"; and {len(every_model) - shown_models} more models (read workers)"
                if shown_models < len(every_model) else "")
            return ("The speech gateway still has workers: " + named + ". Unload each model first with "
                    "application.tts.manage " + calls + "." + tail)

        shown_workers, shown_models = len(entries), len(models)
        while len(text(shown_workers, shown_models)) > STOP_REFUSAL_CHARS and (shown_workers > 1 or shown_models > 1):
            if shown_workers > 1:
                shown_workers -= 1  # Whole workers and whole calls only; the closing words always stay.
            else:
                shown_models -= 1
        return text(shown_workers, shown_models)

    def gateway_row(context: ApplicationServiceContext, payload: Mapping[str, Any], event_type: str, message: str,
                    details: Mapping[str, Any]) -> None:
        if operation_log is None:
            return
        try:
            operation_log.emit(level="INFO", event_type=event_type, component="tts.application_services",
                               message=message, details=details,
                               correlation={"request_id": context.request_id,
                                            "operation_id": str(payload.get("operation_id"))[:160]})
        except (OSError, OperationDebugLogError):
            pass  # As at a failed start: an unavailable diagnostics disk does not change the outcome.

    def refuse_stop(context: ApplicationServiceContext, payload: Mapping[str, Any], code: str, message: str,
                    reason: str, details: Mapping[str, Any]) -> None:
        gateway_row(context, payload, "tts.gateway.stop_refused", "The speech gateway stop was refused",
                    {"reason": reason, **details})
        raise ApplicationServiceError(code, message, status=503 if reason == "not_answering" else 409)

    def live_synthesis_leases() -> tuple[Any, ...]:
        if resource_authority is None:
            return ()
        records: list[Any] = []
        after = None
        while True:
            page = resource_authority.active_record_page(
                capability_id="tts.synthesize", after_operation_id=after, limit=128
            )
            records.extend(page)
            if len(page) < 128:
                return tuple(records)
            after = page[-1].operation_id

    def reconcile_live_leases(context: ApplicationServiceContext) -> tuple[Any, ...]:
        """Release leases whose jobs the gateway reports finished; return the rest."""
        deadline = time.monotonic() + STOP_WORKERS_READ_SECONDS
        for record in live_synthesis_leases():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if not record.external_job_id:
                continue
            try:
                status = client(context, timeout_seconds=max(0.05, remaining)).request_json(
                    "GET", f"/api/jobs/{_job_id(record.external_job_id)}"
                )
                reconcile_tts_resources(record.operation_id, record.external_job_id, status)
            except (ApplicationServiceError, TtsPrivateApiError, CreativeResourceLeaseError,
                    OSError, ValueError) as error:
                note_failure("tts.stop_lease_unreconciled",
                             "A speech job could not be checked before the gateway stop; its lease is kept.",
                             component="tts_application_services", error=error,
                             code="tts.stop_lease_unreconciled", log=operation_log,
                             correlation={"operation_id": record.operation_id})
        return live_synthesis_leases()

    def release_stopped_leases() -> None:
        for record in live_synthesis_leases():
            try:
                resource_authority.release(
                    record.operation_id, now_ns=max(time.time_ns(), 1), reason="tts_gateway_stopped"
                )
            except Exception as error:
                note_failure("tts.stop_lease_unreleased",
                             "The speech gateway stopped but one job's lease could not be released.",
                             component="tts_application_services", error=error,
                             code="tts.stop_lease_unreleased", log=operation_log,
                             correlation={"operation_id": record.operation_id})

    def check_stop(context: ApplicationServiceContext, payload: Mapping[str, Any], seen: dict[str, Any], *,
                   force: bool, under_lock: bool) -> None:
        """One check before the stop. Without force a reason not to stop refuses; with force it is noted in seen."""
        if under_lock:
            busy = effects_in_flight()
            if busy:
                if not force:
                    refuse_stop(context, payload, "tts.speech_action_in_progress", STOP_IN_PROGRESS,
                                "action_in_progress", {"effects_in_flight": busy})
                seen["effects_in_flight"] = busy
            if force and "workers" in seen and seen["workers"] is None:
                return  # A forced stop does not wait twice on a gateway that did not answer.
        workers = read_workers(context)
        if workers is None:
            if not force:
                refuse_stop(context, payload, "tts.gateway_not_answering", STOP_NOT_ANSWERING, "not_answering", {})
            seen.setdefault("workers", None)
            return
        seen["workers"] = workers
        if workers and not force:
            refuse_stop(context, payload, "tts.workers_loaded", workers_loaded_message(workers), "workers_loaded",
                        {"workers": [{key: worker_word(w, key) for key in ("worker_id", "model", "status")}
                                     for w in workers[:8]], "worker_count": len(workers)})
        if not force and not under_lock and managed_runtime_state() != "stopped":
            live = reconcile_live_leases(context)
            if live:
                named = ", ".join(record.operation_id[:64] for record in live[:3])
                refuse_stop(context, payload, "tts.jobs_active",
                            f"{len(live)} speech job(s) still hold resource reservations ({named}); nothing was "
                            "stopped. Check each with tts.synthesize action status." + STOP_FORCE_WORDS
                            + "the gateway and those jobs.",
                            "jobs_active", {"job_count": len(live)})

    def stop_or_refuse(context: ApplicationServiceContext, payload: Mapping[str, Any], force: bool) -> dict[str, Any]:
        seen: dict[str, Any] = {}
        check_stop(context, payload, seen, force=force, under_lock=False)
        try:
            stopped = runtime_stopper(lambda: check_stop(context, payload, seen, force=force, under_lock=True))
        except ApplicationServiceError:
            raise
        except RuntimeError as error:
            survivors = getattr(error, "survivor_count", None)
            if survivors is None:
                raise
            gateway_row(context, payload, "tts.gateway.stop_failed", "The speech gateway stop did not finish",
                        {"survivor_count": survivors, "forced": force})
            raise ApplicationServiceError(
                "tts.gateway_stop_failed",
                f"The speech gateway stop did not finish: {survivors} of its processes are still running. "
                "Restarting Agent Rocko ends them; gateway_logs shows what the gateway said.", status=500) from None
        result: dict[str, Any] = {"status": "stopped", "was_running": stopped.get("was_running") is True}
        # Jobs are certainly over unless a forced stop left workers it could not read or sweep.
        if (stopped.get("was_running") is not True or seen.get("workers") is not None
                or stopped.get("workers_swept") is True):
            release_stopped_leases()
        row = {**result, "forced": force}
        if force:
            workers = seen.get("workers")
            cut_actions = seen.get("effects_in_flight", 0)
            ended = "unknown" if workers is None else len(workers)
            jobs = "unknown" if workers is None else jobs_running(workers)
            swept = stopped.get("workers_swept") is True
            note = (("Ended the speech gateway and every speech worker process; its workers could not be read, "
                     "so their resource claims stay held until the speech service next starts, which marks their "
                     "jobs failed and releases the claims." if swept else
                     "Ended the speech gateway; its workers could not be read, so any it still had keep running, "
                     "with their resource claims, until the speech service next starts: that start ends them, "
                     "marks their jobs failed and releases their claims.")
                    if workers is None else
                    f"Ended the speech gateway, {ended} worker(s) and {jobs} running job(s); a cut job shows as "
                    "failed once the speech service starts again.")
            if cut_actions:
                note += f" {cut_actions} speech action(s) in progress were cut; check them before repeating them."
            result.update(forced=True, workers_ended=ended, jobs_cut=jobs, note=note)
            row.update(workers=ended, jobs_cut=jobs, effects_in_flight=cut_actions)
            if workers is None:  # What is left until the speech service next starts.
                row["left_until_next_start"] = "worker_claims" if swept else "workers_and_claims"
        gateway_row(context, payload, "tts.gateway.stopped", "The speech gateway was stopped", row)
        return result

    def manage(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload, "action")
            if not isinstance(action, str) or action not in TTS_MANAGE_ACTIONS:
                raise ApplicationServiceError(
                    "tts.action_unsupported", "TTS management action is unsupported. Supported actions: " + ", ".join(sorted(TTS_MANAGE_ACTIONS))
                )
            if action == "transcription_status":
                _fields(payload, {"action", "operation_id"})
                return transcriptions.status(context, _text(payload, "operation_id", maximum=160))
            if action in {"cache_preview", "cache_clear"}:
                _fields(payload, {"action"} if action == "cache_preview" else {
                    "action", "review_id", "confirmation", "operation_id", "idempotency_key"})
                if runtime is None or not callable(getattr(runtime, "speech_cache_maintenance", None)):
                    raise ApplicationServiceError("tts.runtime_unavailable", "Speech cache maintenance is unavailable", status=503)
                if action == "cache_preview":
                    return _safe_result(runtime.speech_cache_maintenance())
                token = _text(payload, "review_id", maximum=64)
                if not re.fullmatch(r"[a-f0-9]{64}", token) or payload.get("confirmation") != f"clear-speech-cache:{token}":
                    raise ApplicationServiceError("tts.confirmation_required", "Review and confirm the exact Speech cache first", status=409)
                return guarded_effect(context, payload, capability_id="tts.manage", action=action, model=None,
                                      effect=lambda: _safe_result(runtime.speech_cache_maintenance(review_id=token)))
            if action == "catalog":
                _fields(payload, {"action"})
                result = dict(_safe_result(tts_synthesis_contract_catalog()))
                result["precision_options"] = {model: list(precision_options(model))
                                               for model in (*result["upstream"]["models"], "whisper")}
                result["placement_options"] = {
                    model: {"requires_gpu": bool(TTS_ENGINES[model].get("requires_gpu")),
                            "primary_part": next(iter(engine_parts(model))),
                            "parts": engine_parts(model, estimate_gb=TTS_ENGINES[model].get("worker_base_vram_gb"))}
                    for model in (*result["upstream"]["models"], "whisper")}
                if runtime_starter is not None:
                    result["runtime_control"] = {
                        "managed_start_on_load": True,
                        "state": managed_runtime_state(),
                    }
                return result
            if action == "connect":
                _fields(payload, {"action", "operation_id", "idempotency_key"})
                return guarded_effect(
                    context,
                    payload,
                    capability_id="tts.manage",
                    action=action,
                    model=None,
                    before_effect=lambda: prepare_model_load(context),
                    effect=lambda: _safe_result(
                        {"status": "ready", "loads_weights": False}
                    ),
                )
            if action == "stop":
                if "force" in payload or "confirmation" in payload:
                    _fields(payload, {"action", "operation_id", "idempotency_key", "force", "confirmation"})
                    if payload.get("force") is not True or payload.get("confirmation") != STOP_FORCE_CONFIRMATION:
                        raise ApplicationServiceError(
                            "tts.confirmation_required",
                            'A forced stop needs "force":true and "confirmation":"stop:force"', status=409)
                    force = True
                else:
                    _fields(payload, {"action", "operation_id", "idempotency_key"})
                    force = False
                if runtime_stopper is None:
                    raise ApplicationServiceError(
                        "tts.runtime_unavailable", "The speech gateway can't be stopped in this session", status=503)
                stop_answer: dict[str, Any] = {}
                # The whole stop runs as guarded_effect's before_effect: a refusal or a known failure there is an
                # ApplicationServiceError, which settles the operation as rejected with its own code, so a refusal
                # is never recorded as an unknown outcome. The effect only hands back the answer.
                return guarded_effect(
                    context,
                    payload,
                    capability_id="tts.manage",
                    action=action,
                    model=None,
                    before_effect=lambda: stop_answer.update(stop_or_refuse(context, payload, force)),
                    effect=lambda: _safe_result(dict(stop_answer)),
                )
            if action == "gateway_logs":
                _fields(payload, {"action", "lines"})
                if runtime is None or not callable(getattr(runtime, "speech_log_tail", None)):
                    raise ApplicationServiceError("tts.runtime_unavailable", "Speech gateway diagnostics are unavailable", status=503)
                return _safe_result({"source": "gateway", **runtime.speech_log_tail(
                    _integer(payload, "lines", 200, minimum=1, maximum=500)
                ), "setup_owner": "models.components", "setup_note": "Package installation diagnostics are in Models > Install; no standalone pip/setup process is run."})
            if action == "worker_logs":
                _fields(payload, {"action", "worker_id", "lines"})
                worker_id = validate_tts_worker_id(_text(payload, "worker_id", maximum=128))
                lines = _integer(payload, "lines", 200, minimum=1, maximum=500)
                return _safe_result(call_json(context, "GET", f"/api/workers/{worker_id}/logs?lines={lines}"))
            if action in {"whisper_load", "whisper_unload"}:
                _fields(payload, {"action", "size", "worker_id", "dry_run", "confirmation", "operation_id", "idempotency_key"})
                size = _text(payload, "size")
                worker_id = validate_tts_worker_id(_text(payload, "worker_id", maximum=128))
                if size not in TTS_WHISPER_SIZES or not worker_id.startswith("whisper-"):
                    raise ValueError("Select a supported Whisper size and exact Whisper worker")
                if _boolean(payload, "dry_run", True):
                    observed = call_json(context, "GET", "/api/whisper")
                    worker = next((w for w in observed.get("workers", []) if w.get("worker_id") == worker_id), {})
                    installed = size in observed.get("installed_sizes", [])
                    known = worker.get("observation") == "observed"
                    return {"status": "planned", "starts_process": False, "plan": {
                        "action": action, "size": size, "worker_id": worker_id,
                        "device": worker.get("device"), "status": worker.get("status", "missing"),
                        "installed": installed, "loaded": size in (worker.get("loaded_sizes") or []) if known else None,
                        "allowed": known and worker.get("status") == "ready" and (installed or action == "whisper_unload"),
                        "downloads": False,
                    }}
                if payload.get("confirmation") != f"{action}:{worker_id}:{size}":
                    raise ApplicationServiceError("tts.confirmation_required", "Exact Whisper worker and size confirmation is required", status=409)
                suffix = action.removeprefix("whisper_")
                return guarded_effect(context, payload, capability_id="tts.manage", action=action,
                                      model="whisper", effect=lambda: _safe_result(call_json(
                                          context, "POST", f"/api/whisper/{size}/{suffix}?worker_id={worker_id}")))
            if action == "worker_review":
                _fields(payload, {"action", "worker_action", "worker_ids"})
                selected_action = _text(payload, "worker_action")
                if selected_action not in {"worker_unload", "worker_stop", "worker_restart"}:
                    raise ValueError("worker_action is unsupported")
                worker_ids = payload.get("worker_ids")
                if not isinstance(worker_ids, (list, tuple)) or not 1 <= len(worker_ids) <= 64:
                    raise ValueError("Select between 1 and 64 workers")
                ids = [validate_tts_worker_id(value) for value in worker_ids]
                if None in ids or len(set(ids)) != len(ids):
                    raise ValueError("Worker handles must be unique and nonempty")
                workers = call_json(context, "GET", "/api/workers").get("workers", [])
                selected = {w.get("worker_id"): w for w in workers if w.get("worker_id") in ids}
                plans = []
                for worker_id in ids:
                    worker = selected.get(worker_id, {})
                    plans.append({"worker_id": worker_id, "model": worker.get("model"),
                                  "device": worker.get("device"), "precision": worker.get("precision", "auto"),
                                  "status": worker.get("status", "missing"),
                                  "allowed": worker.get("status") in (("ready", "idle") if selected_action == "worker_unload"
                                                                       else ("ready", "idle", "dead", "maintenance_failed"))})
                return {"status": "planned", "starts_process": False, "action": selected_action,
                        "plans": plans, "allowed": all(row["allowed"] for row in plans)}
            if action == "worker_spawn":
                _fields(payload, {"action", "model", "device", "precision", "placement", "dry_run", "operation_id", "idempotency_key"})
                model = _model(payload)
                device = _optional_text(payload, "device", maximum=128)
                precision = normalize_precision(model, payload.get("precision"))
                placement = normalize_part_placement(model, payload.get("placement"), requested_device=device)
                part_args = {"placement": placement} if placement is not None else {}
                if _boolean(payload, "dry_run", True):
                    return {"status": "planned", "starts_process": False, "plan": {
                        "action": action, "model": model, "device": device, "precision": precision, "dedicated": True, **part_args},
                        "capacity_preflight": review_tts_capacity(model, device, precision=precision, **part_args)}
                return guarded_effect(context, payload, capability_id="tts.manage", action=action, model=model,
                    before_effect=lambda: prepare_model_load(context),
                    effect=lambda: checked_load_result(call_json(context, "POST", "/api/workers/spawn",
                        {"model": model, "device": device, "precision": precision, **part_args}, worker_load=True), placement))
            if action in {"worker_unload", "worker_stop", "worker_restart"}:
                _fields(payload, {"action", "worker_id", "dry_run", "confirmation", "operation_id", "idempotency_key"})
                worker_id = validate_tts_worker_id(_text(payload, "worker_id", maximum=128))
                dry_run = _boolean(payload, "dry_run", True)
                if dry_run:
                    workers = call_json(context, "GET", "/api/workers").get("workers", [])
                    worker = next((w for w in workers if w.get("worker_id") == worker_id), None)
                    if worker is None:
                        raise ApplicationServiceError("tts.worker_unavailable", "Worker is no longer registered; refresh the list", status=409)
                    return {"status": "planned", "starts_process": False, "plan": {
                        "action": action, "worker_id": worker_id,
                        "model": worker.get("model"), "device": worker.get("device"),
                        "precision": worker.get("precision", "auto"), "status": worker.get("status"),
                        "stops_process": action != "worker_unload", "loads_weights": action == "worker_restart",
                        "allowed": worker.get("status") in (("ready", "idle") if action == "worker_unload"
                                                             else ("ready", "idle", "dead", "maintenance_failed")),
                    }}
                if payload.get("confirmation") != f"{action}:{worker_id}":
                    raise ApplicationServiceError("tts.confirmation_required", "Exact worker-action confirmation is required", status=409)
                method = "DELETE" if action == "worker_stop" else "POST"
                suffix = "" if action == "worker_stop" else "/" + action.removeprefix("worker_")
                return guarded_effect(context, payload, capability_id="tts.manage", action=action,
                                      model=worker_id.rsplit("-", 1)[0],
                                      effect=lambda: _safe_result(call_json(context, method, f"/api/workers/{worker_id}{suffix}",
                                          worker_load=action == "worker_restart")))
            if action == "diagnostics":
                _fields(payload, {"action"})
                try:
                    api = client(context)
                except ApplicationServiceError as error:
                    if error.code != "tts.runtime_unavailable":
                        raise
                    runtime_state = "disabled" if runtime is None else managed_runtime_state()
                    reason = "runtime_disabled" if runtime is None else "runtime_not_ready"
                    return _safe_result({
                        "available": False,
                        "runtime_state": runtime_state,
                        "reason": reason,
                        "message": error.message,
                        "managed_start_on_load": runtime_starter is not None,
                        **({"next_step": dict(error.next_step)} if error.next_step is not None else {}),
                    })
                return _safe_result(api.request_json("GET", "/api/diagnostics", payload=None))
            read_actions = {
                "about": "/api/about",
                "capabilities": "/api/capabilities",
                "devices": "/api/devices",
                "disk": "/api/disk",
                "environment": "/api/env",
                "projects": "/api/projects",
                "setup_status": "/api/setup/status",
                "status": "/api/models/status",
                "version": "/api/version",
                "voices": "/api/voices",
                "workers": "/api/workers",
                "whisper_status": "/api/whisper",
            }
            if action in read_actions:
                _fields(payload, {"action"})
                return _safe_result(call_json(context, "GET", read_actions[action]))
            if action in {"model_capabilities", "model_voices"}:
                _fields(payload, {"action", "model"})
                model = _model(payload)
                suffix = "capabilities" if action == "model_capabilities" else "voices"
                return _safe_result(
                    call_json(
                        context,
                        "GET",
                        f"/api/tts/{tts_route_segment(model, 'model')}/{suffix}",
                    )
                )
            if action == "jobs":
                _fields(
                    payload,
                    {"action", "model", "status", "since", "until", "limit", "offset"},
                )
                status_filter = _optional_text(payload, "status", maximum=32)
                if status_filter not in {
                    None,
                    "cancelled",
                    "completed",
                    "failed",
                    "running",
                }:
                    raise ApplicationServiceError(
                        "tts.invalid_request", "status is not a supported job state"
                    )
                model_filter = _optional_text(payload, "model", maximum=128)
                if model_filter is not None:
                    _route_segment(model_filter, "model")
                query = urllib.parse.urlencode(
                    {
                        "limit": _integer(payload, "limit", 50, minimum=1, maximum=500),
                        "offset": _integer(
                            payload, "offset", 0, minimum=0, maximum=1_000_000
                        ),
                        **({} if model_filter is None else {"model": model_filter}),
                        **({} if status_filter is None else {"status": status_filter}),
                        **(
                            {}
                            if payload.get("since") is None
                            else {"since": _text(payload, "since", maximum=64)}
                        ),
                        **(
                            {}
                            if payload.get("until") is None
                            else {"until": _text(payload, "until", maximum=64)}
                        ),
                    }
                )
                return _safe_result(call_json(context, "GET", f"/api/jobs?{query}"))
            if action == "job":
                _fields(payload, {"action", "job_id"})
                return _safe_result(
                    call_json(
                        context, "GET", f"/api/jobs/{_job_id(_text(payload, 'job_id'))}"
                    )
                )
            if action in {"job_manifest", "job_verification"}:
                _fields(payload, {"action", "job_id"})
                suffix = "manifest" if action == "job_manifest" else "verification"
                return _safe_result(
                    call_json(
                        context,
                        "GET",
                        f"/api/jobs/{_job_id(_text(payload, 'job_id'))}/{suffix}",
                    )
                )
            if action == "job_output_info":
                _fields(payload, {"action", "job_id"})
                return _safe_result(
                    call_json(
                        context,
                        "GET",
                        f"/api/jobs/{_job_id(_text(payload, 'job_id'))}/output/info",
                    )
                )
            if action == "project":
                _fields(payload, {"action", "project_name"})
                project = _route_segment(
                    _text(payload, "project_name", maximum=128), "project_name"
                )
                return _safe_result(
                    call_json(context, "GET", f"/api/projects/{project}")
                )
            if action == "voice_info":
                _fields(payload, {"action", "filename"})
                filename = _route_segment(
                    _text(payload, "filename", maximum=128), "filename"
                )
                return _safe_result(
                    call_json(context, "GET", f"/api/voices/{filename}/info")
                )
            if action in {"load", "unload", "scale"}:
                allowed = {
                    "action",
                    "model",
                    "device",
                    "count",
                    "wait",
                    "wait_timeout_seconds",
                    "dry_run",
                    "confirmation",
                    "operation_id",
                    "idempotency_key",
                    "precision",
                    "placement",
                }
                _fields(payload, allowed)
                model = _model(payload)
                if action != "load" and "precision" in payload:
                    raise ValueError("precision is only selectable for a model load")
                if action != "load" and "placement" in payload:
                    raise ValueError("Part placement is only selectable for a model load")
                selected_placement = normalize_part_placement(model, payload.get("placement"),
                    requested_device=_optional_text(payload, "device", maximum=128))
                selected_precision = normalize_precision(model, payload.get("precision"))
                dry_run = _boolean(payload, "dry_run", True)
                if (
                    action == "unload"
                    and payload.get("confirmation") != f"unload:{model}"
                ):
                    raise ApplicationServiceError(
                        "tts.confirmation_required",
                        "Exact model-unload confirmation is required",
                        status=409,
                    )
                plan = {
                    "action": action,
                    "model": model,
                    "device": _optional_text(payload, "device", maximum=128),
                    "loads_weights": action == "load",
                    "changes_worker_count": action == "scale",
                    "stops_workers": action == "unload",
                }
                if "precision" in payload:
                    plan["precision"] = selected_precision
                if selected_placement is not None:
                    plan["placement"] = selected_placement
                if dry_run:
                    result = {"status": "planned", "plan": plan, "starts_process": False}
                    if action == "load":
                        result["capacity_preflight"] = review_tts_capacity(
                            model, plan["device"], **({"precision": selected_precision} if "precision" in payload else {}),
                            **({"placement": selected_placement} if selected_placement is not None else {})
                        )
                    return result
                segment = tts_route_segment(model, "model")
                if action == "load":
                    query = urllib.parse.urlencode(
                        {
                            **({"precision": selected_precision} if "precision" in payload else {}),
                            "wait": str(_boolean(payload, "wait", False)).lower(),
                            "wait_timeout": _number(
                                payload,
                                "wait_timeout_seconds",
                                55,
                                minimum=1,
                                maximum=900,
                            ),
                            **(
                                {}
                                if plan["device"] is None
                                else {"device": plan["device"]}
                            ),
                        }
                    )
                    path = f"/api/models/{segment}/load?{query}"
                    body = {"placement": selected_placement} if selected_placement is not None else None
                elif action == "scale":
                    path = f"/api/models/{segment}/scale"
                    body = {
                        "count": _integer(payload, "count", 1, minimum=0, maximum=16),
                        "device": plan["device"],
                    }
                else:
                    path = f"/api/models/{segment}/unload"
                    body = None
                return guarded_effect(
                    context,
                    payload,
                    capability_id="tts.manage",
                    action=action,
                    model=model,
                    effect=lambda: checked_load_result(call_json(context, "POST", path, body,
                        worker_load=action == "scale" or (action == "load" and _boolean(payload, "wait", False))), selected_placement),
                    before_effect=(
                        (lambda: prepare_model_load(context)) if action == "load" else None
                    ),
                )
            if action == "voice_import":
                _fields(
                    payload,
                    {
                        "action",
                        "artifact_id",
                        "consent",
                        "operation_id",
                        "idempotency_key",
                    },
                )
                artifact_id = _text(payload, "artifact_id", maximum=80)
                manifest = artifact_store.verify(artifact_id)
                filename = tts_audio_filename(manifest.media_type, manifest.artifact_id)
                consent = _voice_consent(payload)

                def import_voice() -> Mapping[str, Any]:
                    result = client(context).upload_audio_artifact(
                        "/api/voices/upload",
                        fields={},
                        filename=filename,
                        media_type=manifest.media_type,
                        size_bytes=manifest.size_bytes,
                        chunks=artifact_store.iter_range(manifest.artifact_id),
                    )
                    return {
                        **_safe_result(result),
                        "source_artifact_id": manifest.artifact_id,
                        "voice_name": filename,
                        "consent_receipt": consent,
                    }

                return guarded_effect(
                    context,
                    payload,
                    capability_id="tts.manage",
                    action=action,
                    model=None,
                    effect=import_voice,
                )
            if action == "voice_transcribe":
                _fields(
                    payload,
                    {
                        "action",
                        "filename",
                        "idempotency_key",
                        "language",
                        "operation_id",
                        "task",
                        "whisper_size",
                        "word_timestamps",
                    },
                )
                filename = _route_segment(
                    _text(payload, "filename", maximum=128), "filename"
                )
                whisper_size = (
                    _optional_text(payload, "whisper_size", maximum=32) or "base"
                )
                if whisper_size not in TTS_WHISPER_SIZES:
                    raise ApplicationServiceError(
                        "tts.invalid_request", "whisper_size is unsupported"
                    )
                task = _optional_text(payload, "task", maximum=32) or "transcribe"
                if task not in TTS_TRANSCRIPTION_TASKS:
                    raise ApplicationServiceError(
                        "tts.invalid_request", "task must be transcribe or translate"
                    )
                language = _optional_text(payload, "language", maximum=32)
                query = urllib.parse.urlencode(
                    {
                        "size": whisper_size,
                        "word_timestamps": str(
                            _boolean(payload, "word_timestamps", False)
                        ).lower(),
                        "task": task,
                        **({} if language is None else {"language": language}),
                    }
                )
                path = f"/api/voices/{filename}/transcribe?{query}"
                return guarded_effect(
                    context,
                    payload,
                    capability_id="tts.manage",
                    action=action,
                    model="whisper",
                    effect=lambda: _safe_result(
                        call_json(context, "POST", path)
                    ),
                )
            if action in {"job_recover", "job_delete"}:
                _fields(
                    payload,
                    {
                        "action",
                        "job_id",
                        "confirmation",
                        "operation_id",
                        "idempotency_key",
                    },
                )
                job_id = _text(payload, "job_id", maximum=128)
                job = _job_id(job_id)
                if (
                    action == "job_delete"
                    and payload.get("confirmation") != f"delete-job:{job_id}"
                ):
                    raise ApplicationServiceError(
                        "tts.confirmation_required",
                        "Exact job-delete confirmation is required",
                        status=409,
                    )
                return guarded_effect(
                    context,
                    payload,
                    capability_id=(
                        "tts.synthesize" if action == "job_recover" else "tts.manage"
                    ),
                    action=action,
                    model=None,
                    effect=lambda: _safe_result(
                        call_json(
                            context,
                            "POST",
                            (
                                f"/api/jobs/{job}/recover"
                                if action == "job_recover"
                                else "/api/jobs/delete"
                            ),
                            None if action == "job_recover" else {"job_ids": [job_id]},
                        )
                    ),
                    resource_external_job_id=(
                        job_id if action == "job_recover" else None
                    ),
                )
            if action == "project_delete":
                _fields(
                    payload,
                    {
                        "action",
                        "project_name",
                        "confirmation",
                        "operation_id",
                        "idempotency_key",
                    },
                )
                project_name = _text(payload, "project_name", maximum=128)
                if payload.get("confirmation") != f"delete-project:{project_name}":
                    raise ApplicationServiceError(
                        "tts.confirmation_required",
                        "Exact project-delete confirmation is required",
                        status=409,
                    )
                project = _route_segment(project_name, "project_name")
                return guarded_effect(
                    context,
                    payload,
                    capability_id="tts.manage",
                    action=action,
                    model=None,
                    effect=lambda: _safe_result(
                        call_json(context, "DELETE", f"/api/projects/{project}")
                    ),
                )
            if action in {"voice_delete", "voice_rename"}:
                _fields(
                    payload,
                    {
                        "action",
                        "filename",
                        "new_name",
                        "confirmation",
                        "operation_id",
                        "idempotency_key",
                    },
                )
                filename_value = _text(payload, "filename", maximum=128)
                filename = _route_segment(filename_value, "filename")
                if action == "voice_delete":
                    if payload.get("confirmation") != f"delete-voice:{filename_value}":
                        raise ApplicationServiceError(
                            "tts.confirmation_required",
                            "Exact voice-delete confirmation is required",
                            status=409,
                        )
                    method = "DELETE"
                    path = f"/api/voices/{filename}"
                    body = None
                else:
                    new_name = _text(payload, "new_name", maximum=128)
                    _route_segment(new_name, "new_name")
                    method = "POST"
                    path = f"/api/voices/{filename}/rename"
                    body = {"new_name": new_name}
                return guarded_effect(
                    context,
                    payload,
                    capability_id="tts.manage",
                    action=action,
                    model=None,
                    effect=lambda: _safe_result(call_json(context, method, path, body)),
                )
            if action in {
                "chunk_audio_import",
                "job_zip_import",
                "project_zip_import",
                "voice_audio_import",
            }:
                _fields(
                    payload,
                    {
                        "action",
                        "chunk_index",
                        "filename",
                        "job_id",
                        "operation_id",
                        "project_name",
                    },
                )
                operation_id = _text(payload, "operation_id", maximum=160)
                if action == "chunk_audio_import":
                    job = _job_id(_text(payload, "job_id", maximum=128))
                    chunk = _integer(
                        payload, "chunk_index", 0, minimum=0, maximum=100_000
                    )
                    path = f"/api/jobs/{job}/chunks/{chunk}/audio"
                    kind = "audio_chunk"
                    maximum = None
                    identity = {
                        "private_job_id_sha256": hashlib.sha256(
                            job.encode()
                        ).hexdigest(),
                        "chunk_index": chunk,
                    }
                elif action == "job_zip_import":
                    job = _job_id(_text(payload, "job_id", maximum=128))
                    path = f"/api/jobs/{job}/zip"
                    kind = "job_archive"
                    maximum = None
                    identity = {
                        "private_job_id_sha256": hashlib.sha256(
                            job.encode()
                        ).hexdigest()
                    }
                elif action == "project_zip_import":
                    project = _route_segment(
                        _text(payload, "project_name", maximum=128), "project_name"
                    )
                    path = f"/api/projects/{project}/zip"
                    kind = "project_archive"
                    maximum = None
                    identity = {
                        "private_project_sha256": hashlib.sha256(
                            project.encode()
                        ).hexdigest()
                    }
                else:
                    filename = _route_segment(
                        _text(payload, "filename", maximum=128), "filename"
                    )
                    path = f"/api/voices/{filename}/audio"
                    kind = "voice_audio"
                    maximum = MAX_TTS_REFERENCE_ARTIFACT_BYTES
                    identity = {
                        "private_voice_sha256": hashlib.sha256(
                            filename.encode()
                        ).hexdigest()
                    }
                return import_private_artifact(
                    context,
                    path=path,
                    artifact_kind=kind,
                    operation_id=operation_id,
                    maximum=maximum,
                    metadata=identity,
                )
            raise ApplicationServiceError(
                "tts.action_unsupported", "TTS management action is unsupported. Supported actions: " + ", ".join(sorted(TTS_MANAGE_ACTIONS))
            )
        except ApplicationServiceError:
            raise
        except BaseException as exc:
            raise _translate(exc) from None

    def synthesis(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload, "action")
            if not isinstance(action, str) or action not in TTS_SYNTHESIZE_ACTIONS:
                raise ApplicationServiceError(
                    "tts.action_unsupported", "TTS synthesis action is unsupported. Supported actions: " + ", ".join(sorted(TTS_SYNTHESIZE_ACTIONS))
                )
            if action == "history":
                _fields(payload, {"action", "limit", "after_operation_id", "order"})
                order = payload.get("order", "id")
                if not isinstance(order, str) or order not in {"id", "newest"}:
                    raise ValueError("Speech history order must be id or newest")
                limit = _integer(payload, "limit", default=20, minimum=1, maximum=50)
                cursor = _optional_text(
                    payload, "after_operation_id", maximum=_HISTORY_CURSOR_MAX_BYTES
                )
                owner_id = context.principal.principal_id
                newest_first = order == "newest"
                # CLI27: one damaged, truncated or malformed saved operation never breaks history.
                # Ownership is never filtered in SQL (its json_extract aborts the whole query on
                # one row of invalid JSON); it is checked here on integrity-verified rows only.
                page_cursor: str | JobDocumentPageCursor | None = None
                if cursor is not None:
                    if newest_first:
                        # The caller's cursor must be this owner's operation (fail-closed:
                        # a missing or damaged cursor row still raises).
                        cursor_snap = authority.store.load(
                            authority._document_id(cursor), include_deleted=True
                        )
                        if (cursor_snap.document_schema != TTS_APPLICATION_OPERATION_SCHEMA
                                or not isinstance(cursor_snap.document, Mapping)
                                or cursor_snap.document.get("owner_id") != owner_id):
                            raise ValueError("enumeration cursor is outside this owner and schema")
                        page_cursor = JobDocumentPageCursor(
                            True, cursor_snap.created_at_ns, cursor_snap.document_id
                        )
                    else:
                        page_cursor = authority._document_id(cursor)
                matched: list[dict[str, Any]] = []
                for _page_index in range(_HISTORY_SCAN_PAGES):
                    raw_page = authority.store.enumerate_current_checked(
                        document_schema=TTS_APPLICATION_OPERATION_SCHEMA,
                        owner_id=None,
                        after_document_id=page_cursor,
                        newest_first=newest_first,
                        limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
                    )
                    for checked in raw_page:
                        row = checked.snapshot
                        if row is None:
                            _note_history_unreadable(checked)
                            continue
                        document = row.document
                        if not isinstance(document, Mapping) or document.get("owner_id") != owner_id:
                            continue
                        entry = _history_entry(authority, row)
                        if entry is None:
                            _note_history_unreadable(checked)
                            continue
                        matched.append(entry)
                        if len(matched) > limit:
                            break
                    if len(matched) > limit or len(raw_page) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE:
                        break
                    # Continue after the last stored row's key; a damaged row is never loaded.
                    page_cursor = raw_page[-1].cursor
                operations = matched[:limit]
                # More exists only when the lookahead found a further verified owned operation.
                has_more = len(matched) > limit
                return {
                    "operations": operations,
                    "has_more": has_more,
                    "next_cursor": operations[-1]["operation_id"] if has_more else None,
                    "read_only": True,
                    "polls_private_worker": False,
                    **({"order": order} if "order" in payload else {}),
                }
            if action in {"dry_run", "submit"}:
                _fields(
                    payload,
                    {
                        "action",
                        "model",
                        "request",
                        "operation_id",
                        "idempotency_key",
                        "consent",
                    },
                )
                model = _model(payload)
                request = model_request(payload)
                segment = tts_route_segment(model, "model")
                suffix = "dryrun" if action == "dry_run" else "submit"
                try:
                    voice = validate_tts_voice_identifier(model, request.get("voice"))
                    if voice is not None:
                        request["voice"] = voice
                    plan = plan_tts_synthesis(model, request)
                    reference_artifact_ids = (
                        validate_vibevoice_reference_artifact_ids(
                            model,
                            request.get("reference_artifact_ids"),
                            voice=voice,
                            mode=request.get("mode") if model == "chatterbox" else None,
                        )
                    )
                except TtsStaticPlanningError as exc:
                    raise ApplicationServiceError(
                        "tts.invalid_request", str(exc)
                    ) from None
                consent = (
                    _voice_consent(payload) if reference_artifact_ids else None
                )
                if payload.get("consent") is not None and consent is None:
                    raise ApplicationServiceError(
                        "tts.invalid_request",
                        "consent is accepted only with reference_artifact_ids",
                    )
                if action == "dry_run":
                    return {
                        **_safe_result(plan),
                        **(
                            {}
                            if consent is None
                            else {"consent_receipt": dict(consent)}
                        ),
                    }
                # A disabled runtime is an action-level rejection, not a
                # durable submission attempt.  Check it before reserving the
                # idempotency identity now that static planning keeps this
                # partially available capability callable.
                private_client = client(context)
                reference_manifests = (
                    vibevoice_reference_manifests(reference_artifact_ids)
                    if reference_artifact_ids
                    else ()
                )

                def submit() -> Mapping[str, Any]:
                    if not reference_artifact_ids:
                        result = _safe_result(
                            call_json(
                                context,
                                "POST",
                                f"/api/tts/{segment}/{suffix}",
                                request,
                            )
                        )
                        project_assignment = plan.get("project_assignment")
                        if isinstance(project_assignment, Mapping):
                            return {
                                **result,
                                "project_assignment": dict(project_assignment),
                            }
                        return result

                    operation_id = _text(payload, "operation_id", maximum=160)
                    try:
                        created_pins = pin_vibevoice_references(
                            operation_id, reference_artifact_ids
                        )
                    except BaseException as exc:
                        raise TtsPrivateApiError(
                            "VibeVoice reference ownership could not be established",
                            status=409,
                        ) from exc
                    try:
                        verified_by_id: dict[str, Any] = {}
                        verified_manifests: list[Any] = []
                        for manifest in reference_manifests:
                            verified = verified_by_id.get(manifest.artifact_id)
                            if verified is None:
                                verified = artifact_store.verify(
                                    manifest.artifact_id,
                                    cancel_check=context.cancelled,
                                )
                                verified_by_id[manifest.artifact_id] = verified
                            if verified != manifest:
                                raise ProductArtifactError(
                                    "VibeVoice reference manifest changed before dispatch"
                                )
                            verified_manifests.append(verified)
                    except BaseException as exc:
                        try:
                            remove_created_vibevoice_references(
                                operation_id,
                                reference_artifact_ids,
                                created_pins,
                            )
                        except BaseException as cleanup_error:
                            raise TtsPrivateApiError(
                                "VibeVoice verification cleanup failed",
                                ambiguous=True,
                            ) from cleanup_error
                        raise TtsPrivateApiError(
                            "VibeVoice reference integrity verification failed",
                            status=409,
                        ) from exc
                    try:
                        private_request = dict(request)
                        private_request.pop("reference_artifact_ids", None)
                        artifacts = tuple(
                            TtsPrivateReferenceArtifact(
                                artifact_id=manifest.artifact_id,
                                filename=tts_vibevoice_audio_filename(
                                    manifest.media_type, manifest.artifact_id
                                ),
                                media_type=manifest.media_type,
                                size_bytes=manifest.size_bytes,
                                chunks=artifact_store.iter_verified_range(
                                    manifest,
                                    cancel_check=context.cancelled,
                                ),
                            )
                            for manifest in verified_manifests
                        )
                        signal = context.effective_cancellation
                        try:
                            parent_deadline = cancellation_deadline_unix_ns(signal)
                        except ValueError as exc:
                            raise TtsPrivateApiError("TTS VibeVoice parent deadline is invalid", status=400) from exc
                        now_mono = time.monotonic_ns()
                        cutoff = now_mono + max(int(private_client.timeout_seconds * 1_000_000_000), 1)
                        if context.deadline_monotonic_ns is not None:
                            cutoff = min(cutoff, context.deadline_monotonic_ns)
                        if parent_deadline is not None:
                            cutoff = min(cutoff, now_mono + parent_deadline - time.time_ns())
                        vibevoice_lifetime = TtsPrivateUploadLifetime(cutoff, signal)
                        vibevoice_lifetime.remaining_seconds(submitted=False)
                        if model == "chatterbox":
                            if not str(private_request.get("text") or "").strip():
                                private_request["text"] = "[voice_conversion]"
                            upstream = private_client.submit_vibevoice_reference_artifacts(
                                private_request, artifacts, lifetime=vibevoice_lifetime, model="chatterbox"
                            )
                        else:
                            upstream = private_client.submit_vibevoice_reference_artifacts(
                                private_request, artifacts, lifetime=vibevoice_lifetime
                            )
                    except (TypeError, ValueError) as exc:
                        try:
                            remove_created_vibevoice_references(
                                operation_id,
                                reference_artifact_ids,
                                created_pins,
                            )
                        except BaseException as cleanup_error:
                            raise TtsPrivateApiError(
                                "VibeVoice precommit cleanup failed",
                                ambiguous=True,
                            ) from cleanup_error
                        raise TtsPrivateApiError(
                            "VibeVoice private submission contract was rejected",
                            status=409,
                        ) from exc
                    except TtsPrivateApiError as exc:
                        definite_rejection = (
                            not exc.ambiguous
                            and exc.status is not None
                            and exc.status < 500
                        )
                        if definite_rejection:
                            try:
                                remove_created_vibevoice_references(
                                    operation_id,
                                    reference_artifact_ids,
                                    created_pins,
                                )
                            except BaseException as cleanup_error:
                                raise TtsPrivateApiError(
                                    "VibeVoice rejected-reference cleanup failed",
                                    ambiguous=True,
                                ) from cleanup_error
                        raise
                    return {
                        **_safe_result(upstream),
                        "reference_artifact_ids": list(reference_artifact_ids),
                        "reference_artifact_count": len(reference_artifact_ids),
                        "reference_artifact_order_sha256": plan[
                            "reference_artifact_order_sha256"
                        ],
                        "consent_receipt": dict(consent or {}),
                    }

                return guarded_effect(
                    context,
                    payload,
                    capability_id="tts.synthesize",
                    action=action,
                    model=model,
                    effect=submit,
                )
            if action in {
                "cancel",
                "edit_chunk",
                "generate_srt",
                "output_import",
                "reference_cleanup",
                "rerun_chunk",
                "srt_import",
                "status",
                "timing_import",
                "verification",
            }:
                allowed = {
                    "action",
                    "operation_id",
                    "chunk_index",
                    "command_id",
                    "idempotency_key",
                    "text",
                    "words_per_line",
                    "whisper_size",
                    "source_guided",
                    "confirmation",
                }
                _fields(payload, allowed)
                operation_id = _text(payload, "operation_id", maximum=160)
                snapshot = authority.require_owned(
                    operation_id, context.principal.principal_id
                )
                donor_job_id = snapshot.document.get("donor_job_id")
                model = snapshot.document.get("model")
                if action == "reference_cleanup":
                    if model not in {"vibevoice", "chatterbox"}:
                        raise ApplicationServiceError(
                            "tts.action_unsupported",
                            "Reference cleanup belongs to VibeVoice or Chatterbox operations only",
                        )
                    if payload.get("confirmation") != (
                        f"release-vibevoice-references:{operation_id}"
                    ):
                        raise ApplicationServiceError(
                            "tts.confirmation_required",
                            "Exact VibeVoice reference-release confirmation is required",
                            status=409,
                        )
                    command_id = _text(payload, "command_id", maximum=160)
                    command_payload = {
                        **dict(payload),
                        "source_operation_id": operation_id,
                        "operation_id": command_id,
                    }
                    command_payload.pop("command_id", None)
                    reference_artifact_ids = probe_vibevoice_references(operation_id)
                    if not reference_artifact_ids:
                        return guarded_effect(
                            context,
                            command_payload,
                            capability_id="tts.synthesize",
                            action=action,
                            model=model,
                            effect=lambda: {
                                "source_operation_id": operation_id,
                                "reference_pins_released": 0,
                                "already_released": True,
                            },
                        )
                    private_job_absent = False
                    if isinstance(donor_job_id, str) and donor_job_id:
                        try:
                            call_json(
                                context,
                                "GET",
                                f"/api/jobs/{_job_id(donor_job_id)}",
                            )
                        except TtsPrivateApiError as exc:
                            if exc.status != 404 or exc.ambiguous:
                                raise
                            private_job_absent = True
                        if not private_job_absent:
                            raise ApplicationServiceError(
                                "tts.reference_job_retained",
                                "Delete or expire the private job before releasing references",
                                status=409,
                            )
                    else:
                        state = snapshot.document.get("state")
                        old_enough = (
                            time.time_ns() - snapshot.updated_at_ns
                            >= TTS_VIBEVOICE_REFERENCE_RETENTION_NS
                        )
                        if state not in {"indeterminate", "reserved"} or not old_enough:
                            raise ApplicationServiceError(
                                "tts.reference_job_unconfirmed",
                                "An unconfirmed VibeVoice submission retains references for recovery",
                                status=409,
                            )

                    def release_references() -> Mapping[str, Any]:
                        try:
                            source_resource_released = False
                            if resource_authority is not None:
                                source_resource = resource_authority.get(operation_id)
                                if (
                                    source_resource is not None
                                    and source_resource.status != "released"
                                ):
                                    resource_authority.release(
                                        operation_id,
                                        now_ns=max(time.time_ns(), 1),
                                        reason="tts_vibevoice_references_released",
                                    )
                                    source_resource_released = True
                            released = release_vibevoice_references(
                                operation_id, reference_artifact_ids
                            )
                        except BaseException as exc:
                            raise TtsPrivateApiError(
                                "VibeVoice reference cleanup could not be committed",
                                status=409,
                            ) from exc
                        return {
                            "source_operation_id": operation_id,
                            "reference_pins_released": released,
                            "reference_artifact_count": len(
                                reference_artifact_ids
                            ),
                            "private_job_absent": private_job_absent,
                            "source_resource_released": source_resource_released,
                            "expired_indeterminate_submission": (
                                not isinstance(donor_job_id, str)
                                or not donor_job_id
                            ),
                        }

                    return guarded_effect(
                        context,
                        command_payload,
                        capability_id="tts.synthesize",
                        action=action,
                        model=model,
                        effect=release_references,
                    )
                if not isinstance(donor_job_id, str) or not donor_job_id:
                    raise ApplicationServiceError(
                        "tts.operation_indeterminate",
                        "TTS operation has no confirmed private job identity",
                        status=409,
                    )
                job_segment = _job_id(donor_job_id)
                if action == "status":
                    upstream_status = call_json(
                        context, "GET", f"/api/jobs/{job_segment}"
                    )
                    resource = reconcile_tts_resources(
                        operation_id, donor_job_id, upstream_status
                    )
                    return {
                        "operation_id": operation_id,
                        **_safe_result(upstream_status),
                        **({} if resource is None else {"resource": resource}),
                    }
                if action == "verification":
                    return {
                        "operation_id": operation_id,
                        **_safe_result(
                            call_json(
                                context, "GET", f"/api/jobs/{job_segment}/verification"
                            )
                        ),
                    }
                if action == "cancel":
                    if not isinstance(model, str):
                        raise ApplicationServiceError(
                            "tts.operation_corrupt",
                            "Stored TTS model is invalid",
                            status=500,
                        )
                    result = call_json(
                        context,
                        "POST",
                        f"/api/tts/{tts_route_segment(model, 'model')}/cancel",
                        {"job_id": donor_job_id},
                    )
                    upstream_status = call_json(
                        context, "GET", f"/api/jobs/{job_segment}"
                    )
                    resource = reconcile_tts_resources(
                        operation_id, donor_job_id, upstream_status
                    )
                    return {
                        "operation_id": operation_id,
                        **_safe_result(result),
                        **({} if resource is None else {"resource": resource}),
                    }
                if action in {"edit_chunk", "rerun_chunk"}:
                    chunk = _integer(
                        payload, "chunk_index", 0, minimum=0, maximum=100_000
                    )
                    command_id = _text(payload, "command_id", maximum=160)
                    command_payload = {
                        **dict(payload),
                        "source_operation_id": operation_id,
                        "operation_id": command_id,
                    }
                    command_payload.pop("command_id", None)
                    if action == "edit_chunk":
                        method = "PUT"
                        path = f"/api/jobs/{job_segment}/chunks/{chunk}"
                        body = {
                            "text": _text(
                                payload,
                                "text",
                                maximum=MAX_TTS_SYNTHESIS_TEXT_CHARS,
                            )
                        }
                    else:
                        method = "POST"
                        path = f"/api/jobs/{job_segment}/chunks/{chunk}/rerun"
                        body = None
                    result = guarded_effect(
                        context,
                        command_payload,
                        capability_id="tts.synthesize",
                        action=action,
                        model=model if isinstance(model, str) else None,
                        effect=lambda: _safe_result(
                            call_json(context, method, path, body)
                        ),
                        resource_external_job_id=(
                            donor_job_id if action == "rerun_chunk" else None
                        ),
                    )
                    return {
                        "operation_id": operation_id,
                        "command_operation_id": command_id,
                        **result,
                    }
                if action == "generate_srt":
                    command_id = _text(payload, "command_id", maximum=160)
                    command_payload = {
                        **dict(payload),
                        "source_operation_id": operation_id,
                        "operation_id": command_id,
                    }
                    command_payload.pop("command_id", None)
                    result = guarded_effect(
                        context,
                        command_payload,
                        capability_id="tts.synthesize",
                        action=action,
                        model=model if isinstance(model, str) else None,
                        effect=lambda: _safe_result(
                            call_json(
                                context,
                                "POST",
                                f"/api/jobs/{job_segment}/srt",
                                {
                                    "words_per_line": _integer(
                                        payload,
                                        "words_per_line",
                                        3,
                                        minimum=1,
                                        maximum=20,
                                    ),
                                    "size": _optional_text(
                                        payload, "whisper_size", maximum=32
                                    )
                                    or "base",
                                    "source_guided": _boolean(
                                        payload, "source_guided", True
                                    ),
                                },
                                worker_load=True,
                            )
                        ),
                    )
                    return {
                        "operation_id": operation_id,
                        "command_operation_id": command_id,
                        **result,
                    }
                import_routes = {
                    "output_import": ("output", "audio"),
                    "srt_import": ("srt", "captions"),
                    "timing_import": ("srt/timing", "timing"),
                }
                route_suffix, artifact_kind = import_routes[action]
                reference_artifact_ids: tuple[str, ...] = ()
                if artifact_kind == "audio" and model in {"vibevoice", "chatterbox"}:
                    stored_result = snapshot.document.get("result")
                    if isinstance(stored_result, Mapping):
                        stored_references = stored_result.get(
                            "reference_artifact_ids"
                        )
                        if stored_references is not None:
                            try:
                                reference_artifact_ids = (
                                    validate_vibevoice_reference_artifact_ids(
                                        model,
                                        stored_references,
                                        voice=None,
                                        mode="voice_conversion" if model == "chatterbox" else None,
                                    )
                                )
                            except TtsStaticPlanningError as exc:
                                raise ApplicationServiceError(
                                    "tts.operation_corrupt",
                                    "Stored VibeVoice reference identity is invalid",
                                    status=500,
                                ) from exc
                ordered_parents = tuple(dict.fromkeys(reference_artifact_ids))
                imported = import_private_artifact(
                    context,
                    path=f"/api/jobs/{job_segment}/{route_suffix}",
                    artifact_kind=artifact_kind,
                    operation_id=operation_id,
                    parent_artifact_ids=(
                        ordered_parents
                        if artifact_kind == "audio"
                        else tuple(snapshot.document.get("artifact_ids") or ())[:1]
                    ),
                    metadata={
                        "private_job_id_sha256": hashlib.sha256(
                            donor_job_id.encode("utf-8")
                        ).hexdigest(),
                        "model": model,
                    },
                )
                authority.append_artifact(
                    snapshot, str(imported["artifact"]["artifact_id"])
                )
                # storage-engine piece 4: the job's output carries a reference to the job that made it (owner the
                # operation), as every other generator's output does, so the storage cleanup knows it is generated
                # work and reads the job's own state before it may go. Taken after the job's record names it.
                output_id = str(imported["artifact"]["artifact_id"])
                artifact_store.ensure_reference(
                    ProductArtifactReference(
                        reference_id="tts-output:" + hashlib.sha256(
                            f"{operation_id}\0{output_id}".encode("utf-8")
                        ).hexdigest()[:48],
                        artifact_id=output_id,
                        owner_kind="operation",
                        owner_id=operation_id,
                        purpose="tts-output",
                        created_at_ns=snapshot.created_at_ns,
                        retain_until_ns=None,
                    )
                )
                if artifact_kind == "audio":
                    # Only acknowledge after both CAS publication and the durable
                    # operation link. A failed acknowledgment preserves private
                    # recovery data and must not hide an already imported artifact.
                    try:
                        retention = call_json(context, "POST", f"/api/jobs/{job_segment}/output/acknowledge",
                                              {"artifact_id": imported["artifact"]["artifact_id"]})
                        imported = {**imported, "private_retention": _safe_result(retention)}
                    except TtsPrivateApiError as error:
                        note_failure("tts.private_output_release_failed",
                                     "The audio was saved, but the speech worker was not told to release its private copy.",
                                     component="tts_application_services", error=error,
                                     code="tts.private_output_release_failed", log=operation_log,
                                     correlation={"operation_id": operation_id})
                        imported = {**imported, "private_retention": {
                            "acknowledged": False,
                            "message": "Audio is saved. Private cleanup is pending; import again to retry acknowledgment.",
                        }}
                if reference_artifact_ids:
                    source_resource_released = False
                    if resource_authority is not None:
                        source_resource = resource_authority.get(operation_id)
                        if (
                            source_resource is not None
                            and source_resource.status != "released"
                        ):
                            resource_authority.release(
                                operation_id,
                                now_ns=max(time.time_ns(), 1),
                                reason="tts_vibevoice_output_imported",
                            )
                            source_resource_released = True
                    imported = {
                        **imported,
                        "source_resource_released": source_resource_released,
                        "reference_pins_released": release_vibevoice_references(
                            operation_id, reference_artifact_ids
                        ),
                    }
                return imported
            raise ApplicationServiceError(
                "tts.action_unsupported", "TTS synthesis action is unsupported. Supported actions: " + ", ".join(sorted(TTS_SYNTHESIZE_ACTIONS))
            )
        except ApplicationServiceError:
            raise
        except BaseException as exc:
            raise _translate(exc) from None

    def transcription_lifetime(context: ApplicationServiceContext) -> TtsPrivateUploadLifetime:
        signal = context.effective_cancellation
        try:
            parent_deadline = cancellation_deadline_unix_ns(signal)
        except ValueError as exc:
            raise TtsPrivateApiError("TTS transcription parent deadline is invalid", status=400) from exc
        now = time.monotonic_ns()
        # Match the browser's 900s effect budget with room to return/persist.
        # Original caller and cancellation deadlines still take precedence.
        cutoff = now + 870 * 1_000_000_000
        if context.deadline_monotonic_ns is not None:
            cutoff = min(cutoff, context.deadline_monotonic_ns)
        if parent_deadline is not None:
            # Project explicitly declared Unix time once. Never compare clock domains.
            cutoff = min(cutoff, now + parent_deadline - time.time_ns())
        lifetime = TtsPrivateUploadLifetime(cutoff, signal)
        lifetime.remaining_seconds(submitted=False)
        return lifetime

    transcriptions = TranscriptionOperations(authority, artifact_store, client, transcription_lifetime, _sanitize_private)

    def transcription(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            if not isinstance((_text(payload, "action")), str) or (_text(payload, "action")) not in TTS_TRANSCRIBE_ACTIONS:
                raise ApplicationServiceError(
                    "tts.action_unsupported", "TTS transcription action is unsupported. Supported actions: " + ", ".join(sorted(TTS_TRANSCRIBE_ACTIONS))
                )
            if _text(payload, "action") == "recover_result":
                _fields(payload, {"action", "operation_id", "idempotency_key", "target_operation_id"})
                _text(payload, "operation_id", maximum=160)
                _text(payload, "target_operation_id", maximum=160)
                return transcriptions.recover(context, payload)
            _fields(
                payload,
                {
                    "action",
                    "input_artifact_id",
                    "operation_id",
                    "idempotency_key",
                    "whisper_size",
                    "word_timestamps",
                    "language",
                    "task",
                },
            )
            if _text(payload, "action") != "transcribe":
                raise ApplicationServiceError(
                    "tts.action_unsupported", "TTS transcription action is unsupported. Supported actions: " + ", ".join(sorted(TTS_TRANSCRIBE_ACTIONS))
                )
            artifact_id = _text(payload, "input_artifact_id", maximum=80)
            manifest = artifact_store.verify(artifact_id)
            if manifest.media_type.startswith("video/"):
                raise ApplicationServiceError(
                    "tts.audio_input_required",
                    "Transcription requires audio, not a video artifact. "
                    "Use media.finish mode extract_audio to save the rendered mix "
                    "as a WAV, then transcribe that output. See API example "
                    "media-extract-audio-for-transcription. The video stays unchanged.",
                )
            if manifest.size_bytes > MAX_TTS_REFERENCE_ARTIFACT_BYTES:
                raise ApplicationServiceError(
                    "tts.input_too_large",
                    "Transcription input exceeds 50 MiB",
                    status=413,
                )
            filename = tts_audio_filename(manifest.media_type, manifest.artifact_id)
            task = _optional_text(payload, "task", maximum=32) or "transcribe"
            if task not in TTS_TRANSCRIPTION_TASKS:
                raise ApplicationServiceError(
                    "tts.invalid_request", "task must be transcribe or translate"
                )
            whisper_size = (
                _optional_text(payload, "whisper_size", maximum=32) or "base"
            )
            if whisper_size not in TTS_WHISPER_SIZES:
                raise ApplicationServiceError(
                    "tts.invalid_request", "whisper_size is unsupported"
                )

            settings = {'size': whisper_size, 'task': task,
                        'word_timestamps': _boolean(payload, 'word_timestamps', False),
                        'language': _optional_text(payload, 'language', maximum=32) or ''}
            transcription_identity = {'schema_version': 1, 'input_artifact_id': manifest.artifact_id,
                'input_sha256': manifest.sha256, 'size_bytes': manifest.size_bytes,
                'media_type': manifest.media_type, 'settings': settings}
            transcription_identity['semantic_sha256'] = _canonical_hash(transcription_identity)

            _text(payload, "operation_id", maximum=160)
            return transcriptions.transcribe(context, payload, transcription_identity, filename)
        except ApplicationServiceError:
            raise
        except BaseException as exc:
            raise _translate(exc) from None

    def stream_synthesis(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: Any,
    ) -> Mapping[str, Any]:
        try:
            _fields(
                payload,
                {"operation_id", "after_cursor", "interval_ms", "max_events"},
            )
            operation_id = _text(payload, "operation_id", maximum=160)
            snapshot = authority.require_owned(
                operation_id, context.principal.principal_id
            )
            donor_job_id = snapshot.document.get("donor_job_id")
            if not isinstance(donor_job_id, str) or not donor_job_id:
                raise ApplicationServiceError(
                    "tts.operation_indeterminate",
                    "TTS operation has no confirmed private job identity",
                    status=409,
                )
            cursor = _integer(payload, "after_cursor", 0, minimum=0, maximum=2**63 - 1)
            interval = _integer(payload, "interval_ms", 500, minimum=100, maximum=5000)
            maximum = _integer(payload, "max_events", 1000, minimum=1, maximum=10_000)
            last_digest = None
            delivered = 0
            terminal = False
            while (
                delivered < maximum
                and not context.cancelled()
                and not context.deadline_expired()
            ):
                status = call_json(context, "GET", f"/api/jobs/{_job_id(donor_job_id)}")
                resource = reconcile_tts_resources(operation_id, donor_job_id, status)
                sanitized, redactions = _sanitize_private(status)
                digest = _canonical_hash(dict(sanitized))
                if digest != last_digest:
                    cursor += 1
                    delivered += 1
                    if not emit(
                        ApplicationServiceStreamEvent(
                            delivered,
                            "tts.synthesis.snapshot",
                            {
                                "operation_id": operation_id,
                                "cursor": cursor,
                                "job": sanitized,
                                "private_fields_redacted": redactions,
                                "resource": resource,
                            },
                        )
                    ):
                        break
                    last_digest = digest
                state = str(status.get("status", "unknown")).casefold()
                terminal = state in _TERMINAL_TTS_STATES
                if terminal:
                    break
                time.sleep(interval / 1000)
            return {
                "operation_id": operation_id,
                "next_cursor": cursor,
                "delivered_events": delivered,
                "terminal": terminal,
                "resource": (
                    None
                    if resource_authority is None
                    else resource_authority.public_summary(operation_id)
                ),
            }
        except ApplicationServiceError:
            raise
        except BaseException as exc:
            raise _translate(exc) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        if capability_id == "tts.manage":
            managed_idle = runtime_starter is not None and managed_runtime_state() == "stopped"
            return ApplicationCapabilityStatus(
                capability_id,
                "degraded",
                "stopped" if runtime is None or managed_idle else "unknown",
                "qualified_with_limits",
                True,
                reason=(
                    "The versioned synthesis contract catalog is locally ready; "
                    "runtime-backed management actions validate the private TTS "
                    "gateway separately when invoked"
                ),
                partial=True,
            )
        if runtime is None:
            if capability_id == "tts.synthesize":
                return ApplicationCapabilityStatus(
                    capability_id,
                    "degraded",
                    "stopped",
                    "qualified_with_limits",
                    True,
                    reason=(
                        "Static synthesis planning is ready; the optional private "
                        "TTS gateway required for execution is disabled"
                    ),
                    partial=True,
                )
            return ApplicationCapabilityStatus(
                capability_id,
                "degraded",
                "stopped",
                "qualified_with_limits",
                False,
                reason="The optional private TTS gateway is disabled",
            )
        try:
            observed = runtime.status()
            running = bool(getattr(observed, "running", False))
            ready = bool(getattr(observed, "ready", False))
        except Exception:
            running = False
            ready = False
        if ready:
            return ApplicationCapabilityStatus(
                capability_id,
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "The full typed TTS gateway contract is reachable; individual "
                    "model packs retain their own qualification state"
                ),
            )
        if capability_id == "tts.synthesize":
            return ApplicationCapabilityStatus(
                capability_id,
                "degraded",
                "process_live" if running else "stopped",
                "qualified_with_limits",
                True,
                reason=(
                    "Static synthesis planning is ready; the private TTS gateway "
                    "required for execution is not ready"
                ),
                partial=True,
            )
        if runtime_starter is not None:
            return ApplicationCapabilityStatus(
                capability_id,
                "degraded",
                "process_live" if running else "stopped",
                "qualified_with_limits",
                True,
                reason=(
                    "The speech gateway is not ready; a call answers with the tts.manage "
                    "connect step that starts it"
                ),
                partial=True,
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "degraded",
            "process_live" if running else "stopped",
            "qualified_with_limits",
            False,
            reason="The private TTS gateway is not ready",
        )

    return (
        ApplicationServiceBinding("tts.manage", manage, lambda: status("tts.manage"), actions=TTS_MANAGE_ACTIONS),
        ApplicationServiceBinding(
            "tts.synthesize",
            synthesis,
            lambda: status("tts.synthesize"),
            stream_synthesis,
            actions=TTS_SYNTHESIZE_ACTIONS,
        ),
        ApplicationServiceBinding(
            "tts.transcribe", transcription, lambda: status("tts.transcribe"),
            actions=TTS_TRANSCRIBE_ACTIONS,
        ),
    )


def _translate(error: BaseException) -> ApplicationServiceError:
    if isinstance(error, CreativeResourceAdmissionRejected):
        return ApplicationServiceError(
            "tts.resource_backpressure", str(error), status=409
        )
    if isinstance(error, CreativeResourceLeaseError):
        return ApplicationServiceError(
            "tts.resource_lifecycle_failed", str(error), status=503
        )
    if isinstance(error, TtsPrivateApiError):
        status = (
            502
            if error.ambiguous
            or error.status is None
            or error.status < 400
            or error.status >= 500
            else error.status
        )
        message, redactions = _sanitize_private(str(error))
        if not isinstance(message, str) or not message:
            message = "The private TTS operation failed"
        elif redactions:
            message = "The private TTS operation failed: " + message
        return ApplicationServiceError("tts.private_failed", message, status=status)
    if isinstance(error, KeyError):
        return ApplicationServiceError(
            "tts.operation_not_found",
            "TTS operation or artifact was not found",
            status=404,
        )
    if isinstance(error, (JobDocumentConflict,)):
        return ApplicationServiceError("tts.conflict", str(error), status=409)
    if isinstance(error, (ProductArtifactError, JobDocumentError, OSError)):
        return ApplicationServiceError("tts.runtime_failed", str(error), status=503)
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError("tts.invalid_request", str(error), status=400)
    return ApplicationServiceError(
        "tts.internal_failure", "TTS application service failed", status=500
    )


__all__ = [
    "MAX_TTS_SYNTHESIS_TEXT_CHARS",
    "TTS_APPLICATION_OPERATION_PROFILE",
    "TTS_APPLICATION_OPERATION_SCHEMA",
    "TTS_APPLICATION_OPERATION_SCHEMA_VERSION",
    "TtsApplicationOperationAuthority",
    "build_tts_application_service_bindings",
]
