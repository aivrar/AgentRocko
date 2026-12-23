"""Strict CAS-backed audio editing transferred from the tested TTS distro."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .job_document_store import (
    DurableJobDocumentStore,
    JobDocumentConflict,
    JobDocumentSnapshot,
)
from .job_document_operation_projection import (
    JobDocumentOperationProfile,
    JobDocumentOperationSource,
    restore_job_document_operation_sources,
)
from .operation_debug_log import OperationDebugLog
from .shared_media import SHARED_MEDIA_INSTALL_MESSAGE
from .product_artifacts import (
    ProductArtifactConflict,
    ProductArtifactError,
    ProductArtifactReference,
    ProductArtifactStore,
)
from .product_operation_contracts import (
    ProductOperationProjectionDirectory,
    normalize_product_idempotency_key,
)
from .product_operation_identity import ProductOperationIdentityConflict


MEDIA_AUDIO_OPERATION_SCHEMA = "creator.media.audio-operation"
MEDIA_AUDIO_OPERATION_SCHEMA_VERSION = 1
MEDIA_AUDIO_DONOR_SHA256 = (
    "0926518054647af122e095e19ba82f232949a353559b36af0e9e0adffb6638ca"
)
MAX_MEDIA_AUDIO_SOURCE_BYTES = 512 * 1024 * 1024
MAX_MEDIA_AUDIO_WORKING_BYTES = 2 * 1024 * 1024 * 1024
MAX_MEDIA_AUDIO_DURATION_SECONDS = 4 * 60 * 60
MAX_MEDIA_AUDIO_EDITS = 128
# Waveform peaks of immutable CAS artifacts, keyed by (artifact_id, buckets); a bounded LRU.
MAX_MEDIA_AUDIO_PEAKS_CACHE = 64
MAX_MEDIA_AUDIO_CONCURRENT_PEAK_SCANS = 4

_MEDIA_AUDIO_OPERATION_PROFILE = JobDocumentOperationProfile(
    document_schema=MEDIA_AUDIO_OPERATION_SCHEMA,
    document_schema_version=MEDIA_AUDIO_OPERATION_SCHEMA_VERSION,
    document_id_prefix="media-audio:",
    source_authority="media.audio_operation",
    mode="immediate",
)

_OUTPUT_FORMATS = {
    "wav": "audio/wav",
    "flac": "audio/flac",
    "ogg": "audio/ogg",
    "mp3": "audio/mpeg",
}
_RANGE_EFFECTS = frozenset({"cut", "trim", "silence", "fade_in", "fade_out"})
_PARAMETERS: Mapping[str, Mapping[str, tuple[float, float]]] = {
    "cut": {
        "start_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
        "end_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
    },
    "trim": {
        "start_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
        "end_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
    },
    "silence": {
        "start_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
        "end_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
    },
    "fade_in": {
        "start_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
        "end_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
    },
    "fade_out": {
        "start_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
        "end_sec": (0.0, MAX_MEDIA_AUDIO_DURATION_SECONDS),
    },
    "gain": {"db": (-60.0, 30.0)},
    "pad": {"front_sec": (0.0, 60.0), "end_sec": (0.0, 60.0)},
    "tempo": {"factor": (0.25, 4.0)},
    "pitch": {"semitones": (-24.0, 24.0)},
    "eq_highpass": {"cutoff_hz": (20.0, 192_000.0)},
    "eq_lowpass": {"cutoff_hz": (100.0, 192_000.0)},
    "eq_shelf_low": {"cutoff_hz": (20.0, 192_000.0), "gain_db": (-24.0, 24.0)},
    "eq_shelf_high": {"cutoff_hz": (100.0, 192_000.0), "gain_db": (-24.0, 24.0)},
    "reverb": {"room_size": (0.0, 1.0), "damping": (0.0, 1.0), "wet": (0.0, 1.0)},
    "echo": {"delay_sec": (0.01, 2.0), "feedback": (0.0, 0.95), "wet": (0.0, 1.0)},
    "compressor": {
        "threshold_db": (-60.0, 0.0),
        "ratio": (1.0, 30.0),
        "attack_ms": (0.1, 500.0),
        "release_ms": (1.0, 2000.0),
        "makeup_db": (0.0, 30.0),
    },
    "de_reverb": {"strength": (0.0, 1.0)},
    "de_ess": {"strength": (0.0, 1.0)},
    "noise_gate": {
        "threshold_db": (-90.0, 0.0),
        "attack_ms": (0.1, 100.0),
        "release_ms": (1.0, 1000.0),
    },
    "normalize_lufs": {"target_lufs": (-36.0, -6.0)},
    "normalize_peak": {"target": (0.1, 1.0)},
}


def _idempotency_key(value: Any) -> str:
    try:
        return normalize_product_idempotency_key(value)
    except ValueError as exc:
        raise ApplicationServiceError(
            "media.audio.invalid_request",
            "idempotency_key must be bounded control-free text",
        ) from exc


def _core() -> Any:
    try:
        import tts_audio_core
    except ImportError as exc:
        raise ApplicationServiceError(
            "media.audio.runtime_unavailable",
            SHARED_MEDIA_INSTALL_MESSAGE,
            status=503,
        ) from exc
    return tts_audio_core


def _fields(value: Mapping[str, Any], allowed: set[str], label: str) -> None:
    unexpected = sorted(set(value) - allowed)
    if unexpected:
        raise ApplicationServiceError(
            "media.audio.invalid_request",
            f"{label} contains unsupported fields: " + ", ".join(unexpected),
        )


def _text(value: Any, field: str, *, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > maximum:
        raise ApplicationServiceError(
            "media.audio.invalid_request", f"{field} must be bounded nonempty text"
        )
    return value


def _number(value: Any, field: str, minimum: float, maximum: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not minimum <= float(value) <= maximum
    ):
        raise ApplicationServiceError(
            "media.audio.invalid_request",
            f"{field} must be between {minimum:g} and {maximum:g}",
        )
    return float(value)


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
            "media.audio.invalid_request", "Audio request must be finite JSON"
        ) from exc
    if not encoded or len(encoded) > 1024 * 1024:
        raise ApplicationServiceError(
            "media.audio.invalid_request", "Audio request exceeds its byte limit"
        )
    return hashlib.sha256(encoded).hexdigest()


def _validate_edits(value: Any, *, sample_rate: int) -> list[dict[str, Any]]:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes, bytearray))
        or len(value) > MAX_MEDIA_AUDIO_EDITS
    ):
        raise ApplicationServiceError(
            "media.audio.invalid_request", "edits must be an array of at most 128 items"
        )
    capabilities = _core().effect_capabilities()
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise ApplicationServiceError(
                "media.audio.invalid_request", f"edits[{index}] must be an object"
            )
        _fields(item, {"type", "params"}, f"edits[{index}]")
        effect = _text(item.get("type"), f"edits[{index}].type", maximum=64)
        allowed = _PARAMETERS.get(effect)
        if allowed is None:
            raise ApplicationServiceError(
                "media.audio.effect_unsupported",
                f"Audio effect {effect!r} is unsupported",
            )
        readiness = capabilities[effect]
        if not readiness["available"]:
            raise ApplicationServiceError(
                "media.audio.effect_unavailable",
                f"Audio effect {effect!r} is not installed: "
                + ", ".join(readiness["missing"]),
                status=409,
            )
        params = item.get("params", {})
        if not isinstance(params, Mapping):
            raise ApplicationServiceError(
                "media.audio.invalid_request",
                f"edits[{index}].params must be an object",
            )
        _fields(params, set(allowed), f"edits[{index}].params")
        defaults = capabilities[effect]["defaults"]
        merged = dict(defaults)
        merged.update(params)
        checked: dict[str, float] = {}
        for name, bounds in allowed.items():
            if name not in merged:
                raise ApplicationServiceError(
                    "media.audio.invalid_request",
                    f"edits[{index}].params.{name} is required",
                )
            checked[name] = _number(
                merged[name], f"edits[{index}].params.{name}", *bounds
            )
        if effect in _RANGE_EFFECTS and checked["end_sec"] <= checked["start_sec"]:
            raise ApplicationServiceError(
                "media.audio.invalid_request",
                f"edits[{index}] end_sec must be greater than start_sec",
            )
        if "cutoff_hz" in checked and checked["cutoff_hz"] >= sample_rate / 2:
            raise ApplicationServiceError(
                "media.audio.invalid_request",
                f"edits[{index}].params.cutoff_hz must be below Nyquist",
            )
        normalized.append({"type": effect, "params": checked})
    return normalized


def _copy_waveform(waveform: Mapping[str, Any]) -> dict[str, Any]:
    """A copy a caller can change without touching the cached peaks."""
    copied = dict(waveform)
    copied["peaks"] = [list(pair) for pair in waveform.get("peaks", ())]
    copied["rms"] = list(waveform.get("rms", ()))
    return copied


def _availability() -> dict[str, Any]:
    missing = [
        "python:" + name
        for name in ("numpy", "soundfile")
        if importlib.util.find_spec(name) is None
    ]
    core_ready = importlib.util.find_spec("tts_audio_core") is not None
    if not core_ready:
        missing.append("python:tts_audio_core")
    formats = {"wav": True, "flac": True, "ogg": True, "mp3": False}
    effects: Mapping[str, Any] = {}
    if not missing:
        effects = _core().effect_capabilities()
        formats["mp3"] = (
            importlib.util.find_spec("pydub") is not None
            and shutil.which("ffmpeg") is not None
        )
    return {
        "available": not missing,
        "missing": missing,
        "effects": effects,
        "output_formats": formats,
        "max_source_bytes": MAX_MEDIA_AUDIO_SOURCE_BYTES,
        "max_working_bytes": MAX_MEDIA_AUDIO_WORKING_BYTES,
        "max_duration_s": MAX_MEDIA_AUDIO_DURATION_SECONDS,
        "max_edits": MAX_MEDIA_AUDIO_EDITS,
        "one_python": True,
        "venv": False,
        "downloads_implicitly": False,
        "loads_models": False,
        "donor_sha256": MEDIA_AUDIO_DONOR_SHA256,
    }


class MediaAudioOperationAuthority:
    """Durable exactly-once fence for destructive-cost audio renders."""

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
            raise TypeError(
                "operation_directory must be ProductOperationProjectionDirectory or null"
            )
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be OperationDebugLog or null")
        self.store = store
        self.operation_directory = operation_directory
        self.operation_log = operation_log
        self._lock = threading.RLock()
        self._projection_lock = threading.RLock()
        self._projected_operation_ids: set[str] = set()
        if self.operation_directory is not None:
            restored = restore_job_document_operation_sources(
                self.operation_directory,
                self.store,
                _MEDIA_AUDIO_OPERATION_PROFILE,
                component="media_audio_application_services",
                operation_log=self.operation_log,
            )
            with self._projection_lock:
                self._projected_operation_ids.update(restored)

    @staticmethod
    def _document_id(operation_id: str) -> str:
        return "media-audio:" + operation_id

    def _log(
        self,
        operation_id: str,
        state: str,
        details: Mapping[str, Any],
        *,
        durable: bool,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="ERROR" if state in {"failed", "indeterminate"} else "INFO",
            event_type="media.audio.operation",
            component="media.audio",
            message="Shared audio operation state changed",
            correlation={
                "operation_id": operation_id,
                "capability_id": "media.audio",
            },
            details=dict(details),
            outcome=state,
            durable=durable,
        )

    def _register_projection(
        self,
        snapshot: JobDocumentSnapshot,
        *,
        delete_on_identity_conflict: bool,
    ) -> None:
        if self.operation_directory is None:
            return
        source = JobDocumentOperationSource.from_snapshot(
            self.store,
            _MEDIA_AUDIO_OPERATION_PROFILE,
            snapshot,
        )
        with self._projection_lock:
            if source.operation_id in self._projected_operation_ids:
                return
            try:
                self.operation_directory.register(source)
            except ProductOperationIdentityConflict as exc:
                if delete_on_identity_conflict:
                    self.store.delete(
                        snapshot.document_id,
                        expected_revision=snapshot.revision,
                        command_id=(
                            f"{source.operation_id}:projection-identity-conflict:"
                            f"{snapshot.revision}"
                        ),
                        confirmation=(
                            f"delete:{snapshot.document_id}:{snapshot.revision}"
                        ),
                    )
                raise ApplicationServiceError(
                    "media.audio.operation_identity_conflict",
                    "Audio operation identity is already in use",
                    status=409,
                ) from exc
            self._projected_operation_ids.add(source.operation_id)

    def reserve(
        self,
        *,
        operation_id: str,
        owner_id: str,
        idempotency_key: str,
        request: Mapping[str, Any],
        plan: Mapping[str, Any],
    ) -> tuple[JobDocumentSnapshot, bool]:
        idempotency_key = _idempotency_key(idempotency_key)
        request_sha256 = _canonical_hash(request)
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
                                "schema_version": MEDIA_AUDIO_OPERATION_SCHEMA_VERSION,
                                "operation_id": operation_id,
                                "owner_id": owner_id,
                                "idempotency_key": idempotency_key,
                                "capability_id": "media.audio",
                                "action": "render",
                                "request_sha256": request_sha256,
                                "plan": dict(plan),
                                "state": "reserved",
                                "attempt": 1,
                                "artifact_ids": [],
                                "result": None,
                                "failure_code": None,
                            },
                            document_schema=MEDIA_AUDIO_OPERATION_SCHEMA,
                            document_schema_version=MEDIA_AUDIO_OPERATION_SCHEMA_VERSION,
                            command_id=f"{operation_id}:reserve",
                        )
                    except JobDocumentConflict as exc:
                        try:
                            current = self.store.load(document_id)
                        except KeyError:
                            raise ApplicationServiceError(
                                "media.audio.operation_identity_conflict",
                                "Audio operation identity is already in use",
                                status=409,
                            ) from exc
                    else:
                        self._register_projection(
                            created,
                            delete_on_identity_conflict=True,
                        )
                        self._log(
                            operation_id,
                            "reserved",
                            {
                                "request_sha256": request_sha256,
                                "source_artifact_id": plan["source_artifact_id"],
                                "edit_count": len(plan["edits"]),
                                "estimated_working_bytes": plan[
                                    "estimated_working_bytes"
                                ],
                            },
                            durable=True,
                        )
                        return created, True
                else:
                    if current.deleted:
                        raise ApplicationServiceError(
                            "media.audio.operation_identity_conflict",
                            "Audio operation identity is already in use",
                            status=409,
                        )
            document = current.document
            observed = (
                document.get("owner_id"),
                document.get("idempotency_key"),
                document.get("request_sha256"),
                dict(document.get("plan") or {}),
            )
            expected = (owner_id, idempotency_key, request_sha256, dict(plan))
            if observed != expected:
                raise ApplicationServiceError(
                    "media.audio.idempotency_conflict",
                    "Audio operation identity was reused with different inputs",
                    status=409,
                )
            self._register_projection(
                current,
                delete_on_identity_conflict=False,
            )
            return current, False

    def require_owned(self, operation_id: str, owner_id: str) -> JobDocumentSnapshot:
        try:
            snapshot = self.store.load(self._document_id(operation_id))
        except KeyError:
            raise ApplicationServiceError(
                "media.audio.operation_not_found",
                "Audio operation was not found",
                status=404,
            ) from None
        if snapshot.document.get("owner_id") != owner_id:
            raise ApplicationServiceError(
                "media.audio.operation_not_found",
                "Audio operation was not found",
                status=404,
            )
        # Acting on a saved record needs its registration: one another owner holds is left alone.
        self._register_projection(snapshot, delete_on_identity_conflict=False)
        return snapshot

    def transition(
        self,
        snapshot: JobDocumentSnapshot,
        state: str,
        *,
        result: Mapping[str, Any] | None = None,
        failure_code: str | None = None,
        artifact_id: str | None = None,
    ) -> JobDocumentSnapshot:
        if state not in {"completed", "failed", "indeterminate"}:
            raise ValueError("audio operation transition state is unsupported")
        document = dict(snapshot.document)
        artifact_ids = list(document.get("artifact_ids") or [])
        if artifact_id is not None and artifact_id not in artifact_ids:
            artifact_ids.append(artifact_id)
        document.update(
            state=state,
            result=None if result is None else dict(result),
            failure_code=failure_code,
            artifact_ids=artifact_ids,
        )
        updated = self.store.save(
            snapshot.document_id,
            document,
            expected_revision=snapshot.revision,
            command_id=f"{document['operation_id']}:{state}:{snapshot.revision + 1}",
        )
        self._log(
            str(document["operation_id"]),
            state,
            {
                "revision": updated.revision,
                "failure_code": failure_code,
                "artifact_id": artifact_id,
            },
            durable=True,
        )
        return updated

    @staticmethod
    def project(snapshot: JobDocumentSnapshot) -> dict[str, Any]:
        document = snapshot.document
        return {
            "schema_version": MEDIA_AUDIO_OPERATION_SCHEMA_VERSION,
            "operation_id": document["operation_id"],
            "capability_id": document["capability_id"],
            "action": document["action"],
            "plan": document["plan"],
            "state": document["state"],
            "attempt": document["attempt"],
            "artifact_ids": list(document.get("artifact_ids") or []),
            "result": document.get("result"),
            "failure_code": document.get("failure_code"),
            "revision": snapshot.revision,
            "created_at_ns": snapshot.created_at_ns,
            "updated_at_ns": snapshot.updated_at_ns,
        }


class MediaAudioRuntime:
    """Single-flight direct-Python editor over private verified CAS paths."""

    def __init__(
        self,
        artifact_store: ProductArtifactStore,
        operation_store: DurableJobDocumentStore,
        *,
        operation_directory: ProductOperationProjectionDirectory | None = None,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
        self.artifacts = artifact_store
        self.operations = MediaAudioOperationAuthority(
            operation_store,
            operation_directory=operation_directory,
            operation_log=operation_log,
        )
        self._work_lock = threading.Lock()
        self._peaks_lock = threading.Lock()
        self._peaks_cache: OrderedDict[tuple[str, int], dict[str, Any]] = OrderedDict()
        self._peaks_inflight: dict[tuple[str, int], dict[str, Any]] = {}
        self._peaks_slots = threading.BoundedSemaphore(MAX_MEDIA_AUDIO_CONCURRENT_PEAK_SCANS)

    @staticmethod
    def availability() -> dict[str, Any]:
        return _availability()

    def _validate_source_manifest(self, manifest: Any) -> tuple[Any, Path]:
        if not manifest.media_type.startswith("audio/"):
            raise ApplicationServiceError(
                "media.audio.source_invalid", "Source artifact is not audio", status=409
            )
        if manifest.size_bytes > MAX_MEDIA_AUDIO_SOURCE_BYTES:
            raise ApplicationServiceError(
                "media.audio.resource_limit",
                "Source artifact exceeds 512 MiB",
                status=409,
            )
        return manifest, self.artifacts.root / manifest.relative_path

    def _source_path(self, artifact_id: str) -> tuple[Any, Path]:
        try:
            manifest = self.artifacts.verify(artifact_id)
        except KeyError:
            raise ApplicationServiceError(
                "media.audio.source_not_found",
                "Source artifact was not found",
                status=404,
            ) from None
        return self._validate_source_manifest(manifest)

    def _require_source_metadata(self, artifact_id: str) -> None:
        """Lightweight metadata-only validation on cached peaks hits (avoids re-hashing up to 512 MiB)."""
        artifacts = getattr(self, "artifacts", None)
        if artifacts is None:
            return
        try:
            manifest = artifacts.require(artifact_id)
        except KeyError:
            raise ApplicationServiceError(
                "media.audio.source_not_found",
                "Source artifact was not found",
                status=404,
            ) from None
        self._validate_source_manifest(manifest)

    @staticmethod
    def _source_hold_id(operation_id: str) -> str:
        return f"media-audio:{operation_id}:source"

    def _hold_source(self, snapshot: JobDocumentSnapshot, artifact_id: str) -> None:
        """storage-engine piece 4: the job's reference on its source (owner the operation), so no cleanup removes the
        source while the render reads it. KeyError: the source is gone."""
        self.artifacts.ensure_reference(
            ProductArtifactReference(
                reference_id=self._source_hold_id(str(snapshot.document["operation_id"])),
                artifact_id=artifact_id,
                owner_kind="operation",
                owner_id=str(snapshot.document["operation_id"]),
                purpose="media-audio-source",
                created_at_ns=snapshot.created_at_ns,
                retain_until_ns=None,
            )
        )

    def _release_source(self, operation_id: str, artifact_id: str) -> None:
        """The source hold goes. A failure leaves it in place (the item is only kept longer) and is noted."""
        try:
            self.artifacts.remove_reference(
                self._source_hold_id(operation_id), expected_artifact_id=artifact_id
            )
        except Exception as error:  # noqa: BLE001 - the render's own outcome stands
            log = self.operations.operation_log
            if log is not None:
                log.emit(
                    level="WARNING",
                    event_type="media.audio.source_hold_not_released",
                    component="media.audio",
                    message="The audio edit's hold on its source could not be released; the source is kept.",
                    correlation={"operation_id": operation_id},
                    details={"error_type": type(error).__name__},
                    outcome="cleanup_failed",
                    durable=True,
                )

    def plan(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        availability = self.availability()
        if not availability["available"]:
            raise ApplicationServiceError(
                "media.audio.runtime_unavailable",
                SHARED_MEDIA_INSTALL_MESSAGE,
                status=503,
            )
        source_artifact_id = _text(
            payload.get("source_artifact_id"), "source_artifact_id", maximum=80
        )
        manifest, source = self._source_path(source_artifact_id)
        try:
            import soundfile as sf

            info = sf.info(str(source))
        except (OSError, RuntimeError) as exc:
            raise ApplicationServiceError(
                "media.audio.source_invalid",
                "Source audio could not be inspected",
                status=409,
            ) from exc
        if info.samplerate < 1 or info.frames < 1 or info.channels < 1:
            raise ApplicationServiceError(
                "media.audio.source_invalid",
                "Source audio metadata is invalid",
                status=409,
            )
        duration = float(info.frames / info.samplerate)
        if duration > MAX_MEDIA_AUDIO_DURATION_SECONDS:
            raise ApplicationServiceError(
                "media.audio.resource_limit",
                "Source audio exceeds four hours",
                status=409,
            )
        estimated = int(info.frames * max(info.channels, 1) * 8 * 4)
        if estimated > MAX_MEDIA_AUDIO_WORKING_BYTES:
            raise ApplicationServiceError(
                "media.audio.resource_limit",
                "Source audio exceeds the bounded working-memory estimate",
                status=409,
            )
        output_format = str(payload.get("output_format", "wav")).lower().lstrip(".")
        if output_format not in _OUTPUT_FORMATS:
            raise ApplicationServiceError(
                "media.audio.invalid_request", "output_format is unsupported"
            )
        if not availability["output_formats"][output_format]:
            raise ApplicationServiceError(
                "media.audio.format_unavailable",
                f"The {output_format} encoder is not installed",
                status=409,
            )
        edits = _validate_edits(payload.get("edits", []), sample_rate=info.samplerate)
        return {
            "source_artifact_id": manifest.artifact_id,
            "source_media_type": manifest.media_type,
            "source_size_bytes": manifest.size_bytes,
            "source_duration_s": duration,
            "sample_rate": int(info.samplerate),
            "channels": int(info.channels),
            "edits": edits,
            "output_format": output_format,
            "output_media_type": _OUTPUT_FORMATS[output_format],
            "estimated_working_bytes": estimated,
            "loads_models": False,
            "downloads_implicitly": False,
        }

    def peaks(self, artifact_id: str, buckets: int) -> Mapping[str, Any]:
        if (
            isinstance(buckets, bool)
            or not isinstance(buckets, int)
            or not 64 <= buckets <= 4096
        ):
            raise ApplicationServiceError(
                "media.audio.invalid_request", "buckets must be between 64 and 4096"
            )
        core = _core()
        # Read-only bounded streaming scan of an immutable artifact: it never takes the render's _work_lock.
        # W19.5 review2 P2-10: share in-flight computations (INCLUDING full artifact verification via _source_path)
        # per (artifact_id, buckets) key and bound parallel distinct-key scans independently of _work_lock so
        # concurrent cold misses never duplicate 512 MiB verification hashing or waveform decodes.
        key = (artifact_id, buckets)
        flight: dict[str, Any] | None = None
        owner = False
        with self._peaks_lock:
            inflight = self.__dict__.setdefault("_peaks_inflight", {})
            slots = self.__dict__.setdefault(
                "_peaks_slots",
                threading.BoundedSemaphore(MAX_MEDIA_AUDIO_CONCURRENT_PEAK_SCANS),
            )
            cached = self._peaks_cache.get(key)
            if cached is not None:
                self._peaks_cache.move_to_end(key)
            else:
                flight = inflight.get(key)
                if flight is None:
                    flight = {"event": threading.Event(), "result": None, "error": None}
                    inflight[key] = flight
                    owner = True
        if cached is not None:
            self._require_source_metadata(artifact_id)
            return {"source_artifact_id": artifact_id, "waveform": _copy_waveform(cached)}
        if not owner:
            assert flight is not None
            flight["event"].wait()
            if flight["error"] is not None:
                raise flight["error"]
            return {"source_artifact_id": artifact_id, "waveform": _copy_waveform(flight["result"])}
        assert flight is not None
        try:
            with slots:
                _manifest, source = self._source_path(artifact_id)
                computed = _copy_waveform(core.extract_peaks(source, buckets=buckets))
            with self._peaks_lock:
                self._peaks_cache[key] = computed
                self._peaks_cache.move_to_end(key)
                while len(self._peaks_cache) > MAX_MEDIA_AUDIO_PEAKS_CACHE:
                    self._peaks_cache.popitem(last=False)
            flight["result"] = computed
        except BaseException as exc:
            flight["error"] = exc
            raise
        finally:
            with self._peaks_lock:
                if inflight.get(key) is flight:
                    del inflight[key]
            flight["event"].set()
        return {"source_artifact_id": artifact_id, "waveform": _copy_waveform(computed)}

    def _temporary_path(self, operation_id: str, output_format: str) -> Path:
        digest = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
        return self.artifacts.temporary_root / f"media-audio-{digest}.{output_format}"

    @staticmethod
    def _staging_paths(output: Path) -> tuple[Path, Path]:
        """The exact files the editor stages before renaming onto ``output``.

        The editor writes ``staged`` (passed as its ``temporary_path``) and, for MP3,
        an intermediate ``<staged>.wav``.
        """
        staged = output.with_name(".tmp." + output.name)
        return staged, staged.with_name(staged.name + ".wav")

    def _remove_staging(self, output: Path) -> None:
        for path in self._staging_paths(output):
            path.unlink(missing_ok=True)

    def _cleanup_completed_output(self, output: Path) -> None:
        # The result is durable. A later replay or recovery can retry these unlinks.
        for path in (output, *self._staging_paths(output)):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _import_output(
        self,
        snapshot: JobDocumentSnapshot,
        output: Path,
        metrics: Mapping[str, Any] | None,
    ) -> Mapping[str, Any]:
        plan = dict(snapshot.document["plan"])
        operation_id = str(snapshot.document["operation_id"])
        artifact = self.artifacts.put_file(
            output,
            media_type=str(plan["output_media_type"]),
            producer="agent-rocko.tts.audio-editor",
            operation_id=operation_id,
            job_id="media-audio:" + operation_id,
            parent_artifact_ids=(str(plan["source_artifact_id"]),),
            provenance={
                "donor_sha256": MEDIA_AUDIO_DONOR_SHA256,
                "request_sha256": snapshot.document["request_sha256"],
            },
            metadata={
                "artifact_kind": "edited_audio",
                "edit_types": [item["type"] for item in plan["edits"]],
                "technical_validation": "soundfile_render_passed",
            },
        )
        reference = self.artifacts.add_reference(
            ProductArtifactReference(
                reference_id=f"media-audio:{operation_id}:output",
                artifact_id=artifact.artifact_id,
                owner_kind="operation",
                owner_id=operation_id,
                purpose="media-audio-output",
                created_at_ns=snapshot.created_at_ns,
                retain_until_ns=None,
            )
        )
        public_artifact = artifact.as_dict()
        public_artifact.pop("relative_path", None)
        return {
            "operation_id": operation_id,
            "artifact": public_artifact,
            "artifact_reference": reference.as_dict(),
            "plan": plan,
            "render": {} if metrics is None else dict(metrics),
            "technical_validation": {
                "valid": True,
                "sha256": artifact.sha256,
                "size_bytes": artifact.size_bytes,
                "strict_effect_application": True,
            },
            "perceptual_review": {"status": "not_run"},
            "private_fields_redacted": True,
        }

    @staticmethod
    def _completed(snapshot: JobDocumentSnapshot) -> Mapping[str, Any]:
        result = snapshot.document.get("result")
        if not isinstance(result, Mapping):
            raise ApplicationServiceError(
                "media.audio.operation_corrupt",
                "Stored audio result is invalid",
                status=500,
            )
        return dict(result)

    def render(
        self, context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        plan = self.plan(payload)
        operation_id = _text(payload.get("operation_id"), "operation_id", maximum=160)
        idempotency_key = _idempotency_key(payload.get("idempotency_key"))
        if not self._work_lock.acquire(blocking=False):
            raise ApplicationServiceError(
                "media.audio.busy",
                "Another shared audio operation is active",
                status=409,
            )
        held_source = False
        try:
            snapshot, fresh = self.operations.reserve(
                operation_id=operation_id,
                owner_id=context.principal.principal_id,
                idempotency_key=idempotency_key,
                request=payload,
                plan=plan,
            )
            output = self._temporary_path(operation_id, str(plan["output_format"]))
            if not fresh:
                state = str(snapshot.document.get("state"))
                if state == "completed":
                    self._cleanup_completed_output(output)
                    return self._completed(snapshot)
                if state == "failed":
                    raise ApplicationServiceError(
                        "media.audio.prior_request_failed",
                        "The exact prior render failed and was not repeated",
                        status=409,
                    )
                raise ApplicationServiceError(
                    "media.audio.indeterminate_prior_attempt",
                    "The prior render will not be repeated; use recover",
                    status=409,
                )
            if context.cancelled() or context.deadline_expired():
                self.operations.transition(
                    snapshot,
                    "failed",
                    failure_code="media.audio.cancelled_before_render",
                )
                raise ApplicationServiceError(
                    "media.audio.cancelled",
                    "Audio render ended before execution",
                    status=409,
                )
            if output.exists() or any(path.exists() for path in self._staging_paths(output)):
                self.operations.transition(
                    snapshot,
                    "indeterminate",
                    failure_code="media.audio.preexisting_temporary_output",
                )
                raise ApplicationServiceError(
                    "media.audio.recovery_required",
                    "A prior temporary output exists; rendering was not repeated",
                    status=409,
                )
            # storage-engine piece 4: the job holds its source from here until it ends (released in the finally below,
            # or by recover when an interrupted render is settled), so a cleanup can never take it mid-render. The
            # hold is taken first and the source verified after it (ensure_reference refuses a missing artifact).
            try:
                self._hold_source(snapshot, str(plan["source_artifact_id"]))
            except KeyError:
                self.operations.transition(
                    snapshot, "failed", failure_code="media.audio.source_not_found"
                )
                raise ApplicationServiceError(
                    "media.audio.source_not_found",
                    "Source artifact was not found",
                    status=404,
                ) from None
            held_source = True
            _manifest, source = self._source_path(str(plan["source_artifact_id"]))
            try:
                metrics = _core().render_to_file(
                    source,
                    output,
                    list(plan["edits"]),
                    str(plan["output_format"]),
                    strict=True,
                    temporary_path=self._staging_paths(output)[0],
                )
                result = self._import_output(snapshot, output, metrics)
                completed = self.operations.transition(
                    snapshot,
                    "completed",
                    result=result,
                    artifact_id=str(result["artifact"]["artifact_id"]),
                )
            except ApplicationServiceError:
                raise
            except Exception as exc:
                state = "indeterminate" if output.exists() else "failed"
                if state == "failed":
                    self._remove_staging(output)
                self.operations.transition(
                    snapshot,
                    state,
                    failure_code="media.audio.render_failed",
                )
                raise ApplicationServiceError(
                    "media.audio.render_failed",
                    f"Strict audio rendering failed ({type(exc).__name__})",
                    status=503,
                ) from None
            self._cleanup_completed_output(output)
            return self._completed(completed)
        finally:
            try:
                if held_source:
                    # Recover only imports a finished output and never reads the source again, so the hold goes
                    # at every end of the render, an indeterminate one included.
                    self._release_source(operation_id, str(plan["source_artifact_id"]))
            finally:
                self._work_lock.release()

    def recover(
        self, context: ApplicationServiceContext, operation_id: str
    ) -> Mapping[str, Any]:
        if not self._work_lock.acquire(blocking=False):
            raise ApplicationServiceError(
                "media.audio.busy",
                "Another shared audio operation is active",
                status=409,
            )
        plan: dict[str, Any] = {}
        try:
            snapshot = self.operations.require_owned(
                operation_id, context.principal.principal_id
            )
            state = str(snapshot.document.get("state"))
            plan = dict(snapshot.document.get("plan") or {})
            output = self._temporary_path(operation_id, str(plan.get("output_format")))
            if state == "completed":
                self._cleanup_completed_output(output)
                return self._completed(snapshot)
            if state == "failed":
                raise ApplicationServiceError(
                    "media.audio.prior_request_failed",
                    "The failed audio render cannot be retried under the same identity",
                    status=409,
                )
            if not output.exists():
                self._remove_staging(output)
                self.operations.transition(
                    snapshot,
                    "failed",
                    failure_code="media.audio.recovery_output_missing",
                )
                raise ApplicationServiceError(
                    "media.audio.recovery_output_missing",
                    "No completed output was available; rendering was not repeated",
                    status=409,
                )
            result = self._import_output(snapshot, output, None)
            completed = self.operations.transition(
                snapshot,
                "completed",
                result=result,
                artifact_id=str(result["artifact"]["artifact_id"]),
            )
            self._cleanup_completed_output(output)
            return self._completed(completed)
        finally:
            try:
                if isinstance(plan.get("source_artifact_id"), str):
                    # A render whose process ended under it left its source hold; recover never reads the source,
                    # and no render of this operation runs while the work lock is held, so the hold goes here.
                    self._release_source(operation_id, plan["source_artifact_id"])
            finally:
                self._work_lock.release()


# The actions handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
MEDIA_AUDIO_ACTIONS = frozenset({
    "capabilities",
    "dry_run",
    "operation",
    "peaks",
    "recover",
    "render",
    "stem_cancel",
    "stem_capabilities",
    "stem_dry_run",
    "stem_recover",
    "stem_status",
    "stem_submit",
})


def build_media_audio_application_service_binding(
    runtime: MediaAudioRuntime,
    *,
    stem_runtime: Any | None = None,
) -> ApplicationServiceBinding:
    """Expose direct and remote audio editing (and optional stem separation) through one shared AR service."""

    if not isinstance(runtime, MediaAudioRuntime):
        raise TypeError("runtime must be MediaAudioRuntime")
    if stem_runtime is None:
        from .media_audio_stem_separation import StemSeparationRuntime
        db_path = (
            getattr(runtime.operations, "database_path", None)
            or getattr(getattr(runtime.operations, "store", None), "database_path", None)
            or getattr(getattr(runtime.operations, "_store", None), "database_path", None)
        )
        db_parent = Path(db_path).parent if db_path is not None else Path(runtime.artifacts.root)
        state_root_guess = Path(os.environ.get("AR_STATE_ROOT", "")) if os.environ.get("AR_STATE_ROOT") else None
        stem_runtime = StemSeparationRuntime(
            artifact_store=runtime.artifacts,
            work_root=db_parent,
            state_root=state_root_guess,
        )

    def handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action"), "action", maximum=32)
            if not isinstance(action, str) or action not in MEDIA_AUDIO_ACTIONS:
                raise ApplicationServiceError(
                    "media.audio.action_unsupported", "Audio action is unsupported"
                )
            common = {"action", "source_artifact_id", "edits", "output_format"}
            if action == "capabilities":
                _fields(payload, {"action"}, "Audio request")
                return runtime.availability()
            if action == "peaks":
                _fields(
                    payload,
                    {"action", "source_artifact_id", "buckets"},
                    "Audio request",
                )
                buckets = payload.get("buckets", 1024)
                return runtime.peaks(
                    _text(
                        payload.get("source_artifact_id"),
                        "source_artifact_id",
                        maximum=80,
                    ),
                    buckets,
                )
            if action == "dry_run":
                _fields(payload, common, "Audio request")
                return {"plan": runtime.plan(payload), "executes": False}
            if action == "render":
                _fields(
                    payload,
                    common | {"operation_id", "idempotency_key"},
                    "Audio request",
                )
                return runtime.render(context, payload)
            if action == "operation":
                _fields(payload, {"action", "operation_id"}, "Audio request")
                snapshot = runtime.operations.require_owned(
                    _text(payload.get("operation_id"), "operation_id", maximum=160),
                    context.principal.principal_id,
                )
                return {"operation": runtime.operations.project(snapshot)}
            if action == "recover":
                _fields(payload, {"action", "operation_id"}, "Audio request")
                return runtime.recover(
                    context,
                    _text(payload.get("operation_id"), "operation_id", maximum=160),
                )
            if action == "stem_capabilities":
                _fields(payload, {"action"}, "Audio stem request")
                return stem_runtime.availability()
            if action == "stem_dry_run":
                _fields(
                    payload,
                    {"action", "source_artifact_id", "model_id", "stems", "output_format", "device"},
                    "Audio stem request",
                )
                return {"plan": stem_runtime.plan(payload), "executes": False}
            if action == "stem_submit":
                _fields(
                    payload,
                    {
                        "action",
                        "source_artifact_id",
                        "model_id",
                        "stems",
                        "output_format",
                        "device",
                        "operation_id",
                        "idempotency_key",
                    },
                    "Audio stem request",
                )
                return stem_runtime.separate(context, payload)
            if action == "stem_status":
                _fields(payload, {"action", "operation_id"}, "Audio stem request")
                return stem_runtime.status(
                    context,
                    _text(payload.get("operation_id"), "operation_id", maximum=160),
                )
            if action == "stem_cancel":
                _fields(payload, {"action", "operation_id"}, "Audio stem request")
                return stem_runtime.cancel(
                    context,
                    _text(payload.get("operation_id"), "operation_id", maximum=160),
                )
            if action == "stem_recover":
                _fields(payload, {"action", "operation_id"}, "Audio stem request")
                return stem_runtime.recover(
                    context,
                    _text(payload.get("operation_id"), "operation_id", maximum=160),
                )
            raise ApplicationServiceError(
                "media.audio.action_unsupported", "Audio action is unsupported"
            )
        except ApplicationServiceError:
            raise
        except (ProductArtifactConflict, ProductArtifactError) as exc:
            raise ApplicationServiceError(
                "media.audio.artifact_failed",
                "Audio artifact verification failed",
                status=409,
            ) from exc
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError(
                "media.audio.invalid_request", str(exc), status=400
            ) from None
        except OSError as exc:
            raise ApplicationServiceError(
                "media.audio.runtime_failed", type(exc).__name__, status=503
            ) from None

    def status() -> ApplicationCapabilityStatus:
        availability = runtime.availability()
        if availability["available"]:
            return ApplicationCapabilityStatus(
                "media.audio",
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "Strict TTS-derived audio editing is available over verified AR artifacts; "
                    "individual optional effects report exact dependency readiness"
                ),
            )
        return ApplicationCapabilityStatus(
            "media.audio",
            "degraded",
            "blocked",
            "qualified_with_limits",
            True,
            reason=SHARED_MEDIA_INSTALL_MESSAGE,
        )

    return ApplicationServiceBinding("media.audio", handle, status, actions=MEDIA_AUDIO_ACTIONS)


__all__ = [
    "MAX_MEDIA_AUDIO_DURATION_SECONDS",
    "MAX_MEDIA_AUDIO_EDITS",
    "MAX_MEDIA_AUDIO_SOURCE_BYTES",
    "MAX_MEDIA_AUDIO_WORKING_BYTES",
    "MEDIA_AUDIO_DONOR_SHA256",
    "MEDIA_AUDIO_OPERATION_SCHEMA",
    "MEDIA_AUDIO_OPERATION_SCHEMA_VERSION",
    "MediaAudioOperationAuthority",
    "MediaAudioRuntime",
    "build_media_audio_application_service_binding",
]
