"""AR-owned application service for the transferred VME composer core."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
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
from .job_document_store import (
    DurableJobDocumentStore,
    JobDocumentConflict,
    JobDocumentError,
    JobDocumentSnapshot,
)
from .job_document_operation_projection import (
    JobDocumentOperationProfile,
    JobDocumentOperationSource,
    restore_job_document_operation_sources,
)
from .log_failure_note import note_failure
from .operation_debug_log import OperationDebugLog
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
from .resource_contracts import ResourceVector
from .shared_media import SHARED_MEDIA_INSTALL_MESSAGE
from .vme_fluidsynth import VmeFluidSynthOutcomeUnknown, VmeFluidSynthRenderer


VME_AUDIO_OPERATION_SCHEMA = "creator.vme.audio-operation"
VME_AUDIO_OPERATION_SCHEMA_VERSION = 1
VME_AUDIO_SAMPLE_RATE = 44_100
VME_AUDIO_MAX_DURATION_SECONDS = 600.0
VME_AUDIO_MAX_WORKING_BYTES = 2 * 1024 * 1024 * 1024

_VME_AUDIO_OPERATION_PROFILE = JobDocumentOperationProfile(
    document_schema=VME_AUDIO_OPERATION_SCHEMA,
    document_schema_version=VME_AUDIO_OPERATION_SCHEMA_VERSION,
    document_id_prefix="vme-audio:",
    source_authority="vme.audio_operation",
    mode="immediate",
)

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")
_MUSICAL_KEY = re.compile(r"^[A-G](?:#|b)?m?$")


def _text(value: Any, field: str, *, maximum: int = 160) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
    ):
        raise ApplicationServiceError(
            "vme.audio.invalid_request", f"{field} must be bounded nonempty text"
        )
    return value


def _identifier(value: Any, field: str) -> str:
    text = _text(value, field)
    if _IDENTIFIER.fullmatch(text) is None:
        raise ApplicationServiceError(
            "vme.audio.invalid_request", f"{field} must be an opaque identifier"
        )
    return text


def _idempotency_key(value: Any) -> str:
    try:
        return normalize_product_idempotency_key(value)
    except ValueError as exc:
        raise ApplicationServiceError(
            "vme.audio.invalid_request",
            "idempotency_key must be bounded control-free text",
        ) from exc


def _fields(value: Mapping[str, Any], allowed: set[str]) -> None:
    unexpected = sorted(set(value) - allowed)
    if unexpected:
        raise ApplicationServiceError(
            "vme.audio.invalid_request",
            "VME audio request contains unsupported fields: " + ", ".join(unexpected),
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
            "vme.audio.invalid_request", "VME audio request must be finite JSON"
        ) from exc
    if not encoded or len(encoded) > 1024 * 1024:
        raise ApplicationServiceError(
            "vme.audio.invalid_request", "VME audio request exceeds its byte limit"
        )
    return hashlib.sha256(encoded).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _wav_signature(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            prefix = stream.read(12)
    except OSError:
        return False
    return prefix.startswith(b"RIFF") and prefix[8:12] == b"WAVE"


def _audio_core() -> Any:
    try:
        import audiogen
    except ImportError as exc:
        raise ApplicationServiceError(
            "vme.audio.runtime_unavailable",
            "The AR-owned VME composer core is not installed",
            status=503,
        ) from exc
    return audiogen


def _recipe_projection(recipe: Any) -> dict[str, Any]:
    tempo_range = getattr(recipe, "tempo_range", (90.0, 120.0))
    key_bias = list(getattr(recipe, "key_bias", ["C"]))
    role_families = sorted(
        {str(role).split(".", 1)[0] for role in getattr(recipe, "voices", {})}
    )
    return {
        "style_id": str(recipe.id),
        "name": str(recipe.name),
        "description": str(recipe.description),
        "backend": str(recipe.backend),
        "kind": str(recipe.kind),
        "tempo_range": [float(tempo_range[0]), float(tempo_range[1])],
        "key_bias": key_bias,
        "has_drums": bool(getattr(recipe, "has_drums", False)),
        "role_families": role_families,
        "execution_status": (
            "ready_when_shared_media_graph_installed"
            if recipe.backend == "numpy"
            else "blocked_pending_fluidsynth_and_soundfont_qualification"
        ),
    }


def _normalized_plan(payload: Mapping[str, Any], *, allow_fluidsynth: bool = False) -> tuple[dict[str, Any], Any]:
    request = payload.get("request")
    if not isinstance(request, Mapping):
        raise ApplicationServiceError(
            "vme.audio.invalid_request", "request must be an object"
        )
    _fields(request, {"style_id", "duration_s", "key", "tempo", "seed", "finish", "random"})
    core = _audio_core()
    style_id = _text(request.get("style_id"), "request.style_id", maximum=128)
    seed = request.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**32 - 1:
        raise ApplicationServiceError(
            "vme.audio.invalid_request", "request.seed must be between 0 and 2^32-1"
        )
    selection = None
    if "random" in request:
        if style_id != "__random__":
            raise ApplicationServiceError("vme.audio.invalid_request", "Random selection requires style_id __random__")
        from .vme_recipe_selection import select_recipe
        try:
            style_id, seed, selection = select_recipe(request["random"], seed, core.RECIPES, allow_fluidsynth=allow_fluidsynth)
        except ValueError as exc:
            raise ApplicationServiceError("vme.audio.invalid_request", str(exc)) from exc
    recipe = core.RECIPES.get(style_id)
    if recipe is None:
        raise ApplicationServiceError(
            "vme.audio.style_not_found", "VME audio style was not found", status=404
        )
    if recipe.backend != "numpy" and not (allow_fluidsynth and recipe.backend == "fluidsynth"):
        raise ApplicationServiceError(
            "vme.audio.backend_not_qualified",
            "FluidSynth generation awaits the qualified shared binary and SoundFont",
            status=409,
        )
    duration = request.get("duration_s")
    if (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or not 1.0 <= float(duration) <= VME_AUDIO_MAX_DURATION_SECONDS
    ):
        raise ApplicationServiceError(
            "vme.audio.invalid_request", "request.duration_s must be between 1 and 600"
        )
    style = core.STYLES.get(style_id, {})
    key = request.get("key")
    if key is None:
        key = str(style.get("default_key") or next(iter(recipe.key_bias), "C"))
    key = _text(key, "request.key", maximum=16)
    if _MUSICAL_KEY.fullmatch(key) is None:
        raise ApplicationServiceError(
            "vme.audio.invalid_request", "request.key must be a note such as C, F#, or Bbm"
        )
    try:
        key_pc, mode = core.parse_key(key, key)
    except (TypeError, ValueError) as exc:
        raise ApplicationServiceError("vme.audio.invalid_request", str(exc)) from exc
    tempo = request.get("tempo")
    if tempo is None:
        tempo = float(style.get("default_tempo") or recipe.tempo_range[0] or 60.0)
    if (
        isinstance(tempo, bool)
        or not isinstance(tempo, (int, float))
        or not 20.0 <= float(tempo) <= 320.0
    ):
        raise ApplicationServiceError(
            "vme.audio.invalid_request", "request.tempo must be between 20 and 320"
        )
    try:
        finish = core.normalize_finish(request.get("finish"))
    except (TypeError, ValueError) as exc:
        raise ApplicationServiceError("vme.audio.invalid_request", str(exc)) from exc
    role_count = max(1, len(_recipe_projection(recipe)["role_families"]))
    estimated_working_bytes = int(
        float(duration) * VME_AUDIO_SAMPLE_RATE * 2 * 4 * (role_count + 4)
    )
    if recipe.backend == "fluidsynth":
        estimated_working_bytes = max(estimated_working_bytes, 256 * 1024 * 1024)
    if estimated_working_bytes > VME_AUDIO_MAX_WORKING_BYTES:
        raise ApplicationServiceError(
            "vme.audio.resource_limit",
            "The requested recipe duration exceeds the bounded working-memory estimate",
            status=409,
        )
    return (
        {
            "style_id": style_id,
            **({"selection": selection} if selection is not None else {}),
            "duration_s": float(duration),
            "key": key,
            "key_pc": int(key_pc),
            "mode": str(mode),
            "tempo": float(tempo),
            "seed": seed,
            "finish": dict(finish),
            "kind": str(recipe.kind),
            "backend": str(recipe.backend),
            "sample_rate": VME_AUDIO_SAMPLE_RATE,
            "estimated_working_bytes": estimated_working_bytes,
        },
        recipe,
    )


class VmeAudioOperationAuthority:
    """Durable one-attempt operation authority for composer renders."""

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
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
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
                _VME_AUDIO_OPERATION_PROFILE,
                component="vme_audio_generation",
                operation_log=self.operation_log,
            )
            with self._projection_lock:
                self._projected_operation_ids.update(restored)

    @staticmethod
    def _document_id(operation_id: str) -> str:
        return "vme-audio:" + operation_id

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
            event_type="vme.audio.operation",
            component="vme.audio_generation",
            message="VME audio operation state changed",
            correlation={
                "operation_id": operation_id,
                "capability_id": "vme.audio",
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
            _VME_AUDIO_OPERATION_PROFILE,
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
                    "vme.audio.operation_identity_conflict",
                    "VME audio operation identity is already in use",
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
                                "schema_version": VME_AUDIO_OPERATION_SCHEMA_VERSION,
                                "operation_id": operation_id,
                                "owner_id": owner_id,
                                "idempotency_key": idempotency_key,
                                "capability_id": "vme.audio",
                                "action": "generate",
                                "request_sha256": request_sha256,
                                "plan": dict(plan),
                                "state": "reserved",
                                "attempt": 1,
                                "artifact_ids": [],
                                "result": None,
                                "failure_code": None,
                            },
                            document_schema=VME_AUDIO_OPERATION_SCHEMA,
                            document_schema_version=VME_AUDIO_OPERATION_SCHEMA_VERSION,
                            command_id=f"{operation_id}:reserve",
                        )
                    except JobDocumentConflict as exc:
                        try:
                            current = self.store.load(document_id)
                        except KeyError:
                            raise ApplicationServiceError(
                                "vme.audio.operation_identity_conflict",
                                "VME audio operation identity is already in use",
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
                                "style_id": plan["style_id"],
                    **({"recipe_selection": plan["selection"], "render_seed": plan["seed"]} if "selection" in plan else {}),
                                "duration_s": plan["duration_s"],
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
                            "vme.audio.operation_identity_conflict",
                            "VME audio operation identity is already in use",
                            status=409,
                        )
            document = current.document
            expected = (owner_id, idempotency_key, request_sha256, dict(plan))
            observed = (
                document.get("owner_id"),
                document.get("idempotency_key"),
                document.get("request_sha256"),
                dict(document.get("plan") or {}),
            )
            if observed != expected:
                raise ApplicationServiceError(
                    "vme.audio.idempotency_conflict",
                    "VME audio operation identity was reused with different inputs",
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
                "vme.audio.operation_not_found", "VME audio operation was not found", status=404
            ) from None
        if snapshot.document.get("owner_id") != owner_id:
            raise ApplicationServiceError(
                "vme.audio.operation_not_found", "VME audio operation was not found", status=404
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
            raise ValueError("VME audio transition state is unsupported")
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
            "schema_version": VME_AUDIO_OPERATION_SCHEMA_VERSION,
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


class VmeAudioGenerationRuntime:
    """Single-flight in-process renderer with durable CAS publication."""

    def __init__(
        self,
        artifact_store: ProductArtifactStore,
        operation_store: DurableJobDocumentStore,
        *,
        operation_directory: ProductOperationProjectionDirectory | None = None,
        operation_log: OperationDebugLog | None = None,
        resource_authority: CreativeResourceLeaseAuthority | None = None,
        resource_vector: ResourceVector | None = None,
        fluidsynth_renderer: VmeFluidSynthRenderer | None = None,
    ) -> None:
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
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
            raise TypeError("resource_vector must be a ResourceVector or null")
        if fluidsynth_renderer is not None:
            if not isinstance(fluidsynth_renderer, VmeFluidSynthRenderer):
                raise TypeError("fluidsynth_renderer must be VmeFluidSynthRenderer")
            if resource_authority is None or fluidsynth_renderer.process_runner.broker is not resource_authority.broker:
                raise ValueError("FluidSynth must share the audio operation's H2 resource authority")
        self.artifacts = artifact_store
        self.operations = VmeAudioOperationAuthority(
            operation_store,
            operation_directory=operation_directory,
            operation_log=operation_log,
        )
        self.operation_log = operation_log
        self.resource_authority = resource_authority
        self.resource_vector = resource_vector
        self.fluidsynth_renderer = fluidsynth_renderer
        self._render_lock = threading.Lock()
        self.reconcile_abandoned_resource_activities()

    @staticmethod
    def _resource_operation_id(
        operation_id: str, phase: str, revision: int | None = None
    ) -> str:
        suffix = phase if revision is None else f"{phase}:{revision}"
        return f"{operation_id}:vme-resource:{suffix}"

    def _activity_vector(self, plan: Mapping[str, Any]) -> ResourceVector:
        if self.resource_vector is None:
            raise RuntimeError("VME resource vector is unavailable")
        value = self.resource_vector.as_dict()
        value.update(
            ram_bytes=max(
                value["ram_bytes"], int(plan["estimated_working_bytes"])
            ),
            process_slots=1 if plan.get("backend") == "fluidsynth" else 0,
            vram_bytes_by_device={},
            network_receive_bytes_per_second=0,
            network_send_bytes_per_second=0,
            provider_slots_by_provider={},
        )
        return ResourceVector.from_dict(value)

    def reconcile_abandoned_resource_activities(self) -> Mapping[str, Any]:
        """Release in-process activity leases that cannot survive a restart."""

        if self.resource_authority is None:
            return {"enabled": False, "released": 0}
        released = 0
        process_leases = {item.lease_id for item in self.resource_authority.broker.process_bindings(active_only=True)}
        # Rows are read one by one, so one damaged stored row is noted and left
        # as it is while every healthy lease is still released.
        checked_page = getattr(self.resource_authority, "active_record_page_checked", None)
        after_rowid: int | None = None
        after_operation_id: str | None = None
        while True:
            if checked_page is not None:
                page = tuple(checked_page(capability_id="vme.audio", after_rowid=after_rowid, limit=128))
            else:
                page = tuple(
                    CreativeResourceRecordCheck(record.operation_id, record)
                    for record in self.resource_authority.active_record_page(
                        capability_id="vme.audio",
                        after_operation_id=after_operation_id,
                        limit=128,
                    )
                )
            for checked in page:
                record = checked.record
                if record is None:
                    note_failure(
                        "vme.audio.restart_activity_unreadable",
                        "A VME audio activity from before the restart could not be read at start; "
                        "its stored row was left as it is.",
                        component="vme_audio_generation",
                        error=checked.error,
                        code="vme.audio.restart_activity_unreadable",
                        correlation={"resource_operation_id": checked.operation_id},
                        log=self.operation_log,
                    )
                    continue
                if record.receipt is not None and record.receipt.lease_id in process_leases:
                    # A contained MIDI process can outlive ingress. Its process
                    # authority must confirm stop before this activity is released.
                    continue
                try:
                    self.resource_authority.release(
                        record.operation_id,
                        now_ns=max(time.time_ns(), 1),
                        reason="vme_in_process_activity_cannot_survive_runtime_restart",
                    )
                # The errors CreativeResourceLeaseAuthority.shutdown() expects from one release.
                except (CreativeResourceLeaseError, GlobalResourceBrokerConflict, GlobalResourceLeaseRejected,
                        KeyError, OSError, sqlite3.Error, TypeError, ValueError) as exc:
                    # Refused or failed: the lease is left as it is and the start goes on; AR's
                    # clean stop or a later start retries.
                    note_failure(
                        "vme.audio.restart_activity_not_released",
                        "A VME audio activity from before the restart could not be released at start; "
                        "its resource lease was left as it is.",
                        component="vme_audio_generation",
                        error=exc,
                        code="vme.audio.restart_activity_not_released",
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
        phase: str,
        revision: int | None,
        plan: Mapping[str, Any],
    ) -> str | None:
        if self.resource_authority is None:
            return None
        resource_operation_id = self._resource_operation_id(
            operation_id, phase, revision
        )
        now_ns = max(time.time_ns(), 1)
        existing = self.resource_authority.get(resource_operation_id)
        request = (
            existing.request
            if existing is not None
            else creative_resource_request(
                capability_id="vme.audio",
                operation_id=resource_operation_id,
                workload_kind="vme",
                owner_instance_id=self.resource_authority.owner_instance_id,
                requested=self._activity_vector(plan),
                submitted_at_ns=now_ns,
            )
        )
        record = self.resource_authority.admit(
            request,
            capability_id="vme.audio",
            activity_kind="media_job",
            activity_id=creative_activity_id("vme.audio", resource_operation_id),
            now_ns=now_ns,
        )
        if record.status != "active":
            raise CreativeResourceLeaseError(
                "VME resource activity attempt is already terminal"
            )
        try:
            self.resource_authority.attach_external_job(
                resource_operation_id, operation_id, now_ns=max(time.time_ns(), 1)
            )
        except BaseException:
            self.resource_authority.release(
                resource_operation_id,
                now_ns=max(time.time_ns(), 1),
                reason="vme_product_operation_attachment_failed",
            )
            raise
        return resource_operation_id

    def _release_resource_activity(
        self, resource_operation_id: str | None, reason: str
    ) -> None:
        if self.resource_authority is None or resource_operation_id is None:
            return
        record = self.resource_authority.get(resource_operation_id)
        if record is not None and record.receipt is not None and any(
            item.lease_id == record.receipt.lease_id
            for item in self.resource_authority.broker.process_bindings(active_only=True)
        ):
            return
        self.resource_authority.release(
            resource_operation_id,
            now_ns=max(time.time_ns(), 1),
            reason=reason,
        )

    def _release_resource_activity_if_present(
        self, resource_operation_id: str, reason: str
    ) -> None:
        if self.resource_authority is None:
            return
        record = self.resource_authority.get(resource_operation_id)
        if record is not None and record.status != "released":
            self._release_resource_activity(resource_operation_id, reason)

    def _release_generation_activity_if_present(self, operation_id: str) -> None:
        if self.resource_authority is None:
            return
        resource_operation_id = self._resource_operation_id(
            operation_id, "generation"
        )
        self._release_resource_activity_if_present(
            resource_operation_id,
            "vme_generation_no_longer_executing",
        )

    @staticmethod
    def availability() -> dict[str, Any]:
        missing = [
            name for name in ("numpy", "scipy") if importlib.util.find_spec(name) is None
        ]
        return {
            "available": not missing,
            "missing_python_modules": missing,
            "one_python": True,
            "venv": False,
            "downloads_implicitly": False,
            "max_duration_s": VME_AUDIO_MAX_DURATION_SECONDS,
            "max_estimated_working_bytes": VME_AUDIO_MAX_WORKING_BYTES,
        }

    def styles(self) -> list[dict[str, Any]]:
        core = _audio_core()
        styles = [
            _recipe_projection(recipe)
            for recipe in sorted(core.RECIPES.values(), key=lambda item: item.id)
        ]
        if self.fluidsynth_renderer is not None:
            try:
                self.fluidsynth_renderer.verify_inputs()
            except (OSError, RuntimeError, ValueError):
                pass
            else:
                for style in styles:
                    if style["backend"] == "fluidsynth":
                        style["execution_status"] = "ready_managed_fluidsynth"
        return styles

    def plan(self, payload: Mapping[str, Any]) -> tuple[dict[str, Any], Any]:
        request = payload.get("request")
        random_recipe = isinstance(request, Mapping) and "random" in request
        if random_recipe and importlib.util.find_spec("numpy") is None:
            raise ApplicationServiceError("vme.audio.runtime_unavailable", SHARED_MEDIA_INSTALL_MESSAGE, status=503)
        allow_fluidsynth = self.fluidsynth_renderer is not None
        if allow_fluidsynth and random_recipe:
            try:
                self.fluidsynth_renderer.verify_inputs()
            except (OSError, RuntimeError, ValueError):
                allow_fluidsynth = False
        plan, recipe = _normalized_plan(payload, allow_fluidsynth=allow_fluidsynth)
        if recipe.backend == "fluidsynth":
            self.fluidsynth_renderer.verify_inputs()
        return plan, recipe

    def _temporary_path(self, operation_id: str) -> Path:
        digest = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
        return self.artifacts.temporary_root / f"vme-audio-{digest}.wav"

    def _import_output(
        self, snapshot: JobDocumentSnapshot, output: Path
    ) -> Mapping[str, Any]:
        if not _wav_signature(output):
            raise ApplicationServiceError(
                "vme.audio.output_invalid", "Composer output is not RIFF/WAVE", status=502
            )
        digest = _file_sha256(output)
        artifact = self.artifacts.get("sha256:" + digest)
        plan = dict(snapshot.document["plan"])
        operation_id = str(snapshot.document["operation_id"])
        if artifact is None:
            artifact = self.artifacts.put_file(
                output,
                media_type="audio/wav",
                producer="agent-rocko.vme.audiogen",
                operation_id=operation_id,
                job_id="vme-audio:" + operation_id,
                provenance={
                    "donor_commit": "189789d69f07392d7876077d41658c2a35747a5d",
                    "request_sha256": snapshot.document["request_sha256"],
                    "style_id": plan["style_id"],
                    **({"recipe_selection": plan["selection"], "render_seed": plan["seed"]} if "selection" in plan else {}),
                },
                metadata={
                    "artifact_kind": "generated_audio",
                    "duration_s": plan["duration_s"],
                    "sample_rate": plan["sample_rate"],
                    "technical_validation": "riff_wave_signature_passed",
                },
            )
        else:
            artifact = self.artifacts.verify(artifact.artifact_id)
            if artifact.media_type != "audio/wav" or artifact.size_bytes != output.stat().st_size:
                raise ProductArtifactConflict(
                    "existing audio content has incompatible artifact metadata"
                )
        reference = self.artifacts.add_reference(
            ProductArtifactReference(
                reference_id=f"vme-audio:{operation_id}:output",
                artifact_id=artifact.artifact_id,
                owner_kind="operation",
                owner_id=operation_id,
                purpose="vme-audio-output",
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
            "technical_validation": {
                "valid": True,
                "media_signature": "riff_wave_passed",
                "sha256": artifact.sha256,
                "size_bytes": artifact.size_bytes,
            },
            "perceptual_review": {"status": "not_run"},
        }

    @staticmethod
    def _completed(snapshot: JobDocumentSnapshot) -> Mapping[str, Any]:
        result = snapshot.document.get("result")
        if not isinstance(result, Mapping):
            raise ApplicationServiceError(
                "vme.audio.operation_corrupt", "Stored VME audio result is invalid", status=500
            )
        return dict(result)

    def generate(
        self,
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if not self.availability()["available"]:
            raise ApplicationServiceError(
                "vme.audio.runtime_unavailable",
                SHARED_MEDIA_INSTALL_MESSAGE,
                status=503,
            )
        plan, recipe = self.plan(payload)
        operation_id = _identifier(payload.get("operation_id"), "operation_id")
        idempotency_key = _idempotency_key(payload.get("idempotency_key"))
        if not self._render_lock.acquire(blocking=False):
            raise ApplicationServiceError(
                "vme.audio.busy", "Another VME audio render is active", status=409
            )
        try:
            reservation, fresh = self.operations.reserve(
                operation_id=operation_id,
                owner_id=context.principal.principal_id,
                idempotency_key=idempotency_key,
                request=payload,
                plan=plan,
            )
            if not fresh:
                self._release_generation_activity_if_present(operation_id)
                state = str(reservation.document.get("state"))
                if state == "completed":
                    self._temporary_path(operation_id).unlink(missing_ok=True)
                    return self._completed(reservation)
                if state == "failed":
                    raise ApplicationServiceError(
                        "vme.audio.prior_request_failed",
                        "The exact prior render failed and was not repeated",
                        status=409,
                    )
                raise ApplicationServiceError(
                    "vme.audio.indeterminate_prior_attempt",
                    "The prior render will not be repeated; use recover",
                    status=409,
                )
            if context.cancelled() or context.deadline_expired():
                self.operations.transition(
                    reservation,
                    "failed",
                    failure_code="vme.audio.cancelled_before_render",
                )
                raise ApplicationServiceError(
                    "vme.audio.cancelled", "VME audio render ended before execution", status=409
                )
            output = self._temporary_path(operation_id)
            partial = output.with_suffix(".part")
            if output.exists() or partial.exists():
                self.operations.transition(
                    reservation,
                    "indeterminate",
                    failure_code="vme.audio.preexisting_temporary_output",
                )
                raise ApplicationServiceError(
                    "vme.audio.recovery_required",
                    "A prior temporary output exists; generation was not repeated",
                    status=409,
                )
            try:
                resource_operation_id = self._admit_resource_activity(
                    operation_id,
                    phase="generation",
                    revision=None,
                    plan=plan,
                )
            except CreativeResourceAdmissionRejected as exc:
                self._release_resource_activity_if_present(
                    self._resource_operation_id(operation_id, "generation"),
                    "vme_generation_admission_rejected",
                )
                self.operations.transition(
                    reservation,
                    "failed",
                    failure_code="vme.audio.resource_admission_rejected",
                )
                raise ApplicationServiceError(
                    "vme.audio.resource_unavailable",
                    "VME audio generation was not admitted by the resource broker",
                    status=409,
                ) from exc
            except CreativeResourceLeaseError as exc:
                self._release_resource_activity_if_present(
                    self._resource_operation_id(operation_id, "generation"),
                    "vme_generation_ownership_not_established",
                )
                self.operations.transition(
                    reservation,
                    "failed",
                    failure_code="vme.audio.resource_lifecycle_failed",
                )
                raise ApplicationServiceError(
                    "vme.audio.resource_lifecycle_failed",
                    "VME audio resource ownership could not be established",
                    status=503,
                ) from exc
            release_reason = "vme_generation_stopped"
            try:
                core = _audio_core()
                try:
                    if recipe.backend == "fluidsynth":
                        record = self.resource_authority.get(resource_operation_id)
                        if record is None or record.receipt is None:
                            raise RuntimeError("FluidSynth resource ownership is unavailable")
                        self.fluidsynth_renderer.render(context=context, operation_id=operation_id,
                            plan=plan, recipe=recipe, output=partial, receipt=record.receipt)
                    elif recipe.kind == "sfx":
                        samples = core.render_recipe_sfx(
                            recipe,
                            plan["duration_s"],
                            plan["key_pc"],
                            plan["mode"],
                            plan["tempo"],
                            plan["seed"],
                            finish=plan["finish"],
                        )
                    else:
                        samples = core.render_recipe_numpy(
                            recipe,
                            plan["duration_s"],
                            plan["key_pc"],
                            plan["mode"],
                            plan["tempo"],
                            plan["seed"],
                            finish=plan["finish"],
                        )
                    if context.cancelled() or context.deadline_expired():
                        release_reason = "vme_generation_cancelled"
                        partial.unlink(missing_ok=True)
                        self.operations.transition(
                            reservation,
                            "failed",
                            failure_code="vme.audio.cancelled_during_render",
                        )
                        raise ApplicationServiceError(
                            "vme.audio.cancelled",
                            "VME audio render was cancelled before completion",
                            status=409,
                        )
                    if recipe.backend != "fluidsynth":
                        core.write_wav(partial, samples, VME_AUDIO_SAMPLE_RATE)
                    with partial.open("rb+") as stream:
                        os.fsync(stream.fileno())
                    os.replace(partial, output)
                except ApplicationServiceError:
                    raise
                except VmeFluidSynthOutcomeUnknown:
                    release_reason = "vme_midi_process_outcome_unknown"
                    self.operations.transition(reservation, "indeterminate",
                        failure_code="vme.audio.native_process_outcome_unknown")
                    raise
                except Exception:
                    release_reason = "vme_generation_failed_confirmed"
                    partial.unlink(missing_ok=True)
                    self.operations.transition(
                        reservation,
                        "failed",
                        failure_code="vme.audio.render_failed",
                    )
                    raise
                try:
                    result = self._import_output(reservation, output)
                except Exception:
                    release_reason = "vme_generation_waiting_for_recovery"
                    self.operations.transition(
                        reservation,
                        "indeterminate",
                        failure_code="vme.audio.output_persistence_failed",
                    )
                    raise
                completed = self.operations.transition(
                    reservation,
                    "completed",
                    result=result,
                    artifact_id=str(result["artifact"]["artifact_id"]),
                )
                output.unlink(missing_ok=True)
                release_reason = "vme_generation_completed"
                return self._completed(completed)
            finally:
                self._release_resource_activity(
                    resource_operation_id,
                    release_reason,
                )
        finally:
            self._render_lock.release()

    def recover(
        self, context: ApplicationServiceContext, operation_id: str
    ) -> Mapping[str, Any]:
        if not self._render_lock.acquire(blocking=False):
            raise ApplicationServiceError(
                "vme.audio.busy", "Another VME audio render is active", status=409
            )
        try:
            snapshot = self.operations.require_owned(
                operation_id, context.principal.principal_id
            )
            state = str(snapshot.document.get("state"))
            self._release_generation_activity_if_present(operation_id)
            if state == "completed":
                self._temporary_path(operation_id).unlink(missing_ok=True)
                return self._completed(snapshot)
            if state == "failed":
                raise ApplicationServiceError(
                    "vme.audio.prior_request_failed",
                    "The render failed without a recoverable output",
                    status=409,
                )
            output = self._temporary_path(operation_id)
            if not output.is_file():
                if state == "reserved":
                    self.operations.transition(
                        snapshot,
                        "indeterminate",
                        failure_code="vme.audio.output_not_recoverable",
                    )
                raise ApplicationServiceError(
                    "vme.audio.output_not_recoverable",
                    "No completed temporary output exists; rendering was not repeated",
                    status=409,
                )
            try:
                resource_operation_id = self._admit_resource_activity(
                    operation_id,
                    phase="recovery",
                    revision=snapshot.revision,
                    plan=snapshot.document["plan"],
                )
            except CreativeResourceAdmissionRejected as exc:
                self._release_resource_activity_if_present(
                    self._resource_operation_id(
                        operation_id, "recovery", snapshot.revision
                    ),
                    "vme_recovery_admission_rejected",
                )
                raise ApplicationServiceError(
                    "vme.audio.resource_unavailable",
                    "VME audio recovery was not admitted by the resource broker",
                    status=409,
                ) from exc
            except CreativeResourceLeaseError as exc:
                self._release_resource_activity_if_present(
                    self._resource_operation_id(
                        operation_id, "recovery", snapshot.revision
                    ),
                    "vme_recovery_ownership_not_established",
                )
                raise ApplicationServiceError(
                    "vme.audio.resource_lifecycle_failed",
                    "VME audio recovery resource ownership could not be established",
                    status=503,
                ) from exc
            release_reason = "vme_recovery_stopped"
            try:
                try:
                    result = self._import_output(snapshot, output)
                except Exception:
                    self.operations.transition(
                        snapshot,
                        "indeterminate",
                        failure_code="vme.audio.recovery_persistence_failed",
                    )
                    release_reason = "vme_recovery_failed_retryable"
                    raise
                completed = self.operations.transition(
                    snapshot,
                    "completed",
                    result=result,
                    artifact_id=str(result["artifact"]["artifact_id"]),
                )
                output.unlink(missing_ok=True)
                release_reason = "vme_recovery_completed"
                return self._completed(completed)
            finally:
                self._release_resource_activity(
                    resource_operation_id,
                    release_reason,
                )
        finally:
            self._render_lock.release()


# The actions handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
VME_AUDIO_ACTIONS = frozenset({"capabilities", "dry_run", "generate", "operation", "recover", "styles"})


def build_vme_audio_application_service_binding(
    runtime: VmeAudioGenerationRuntime,
) -> ApplicationServiceBinding:
    if not isinstance(runtime, VmeAudioGenerationRuntime):
        raise TypeError("runtime must be VmeAudioGenerationRuntime")

    def handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action"), "action", maximum=32)
            if not isinstance(action, str) or action not in VME_AUDIO_ACTIONS:
                raise ApplicationServiceError(
                    "vme.audio.action_unsupported", "VME audio action is unsupported"
                )
            if action == "capabilities":
                _fields(payload, {"action"})
                styles = runtime.styles()
                return {
                    "schema_version": 1,
                    "actions": ["capabilities", "styles", "dry_run", "generate", "operation", "recover"],
                    "recipe_counts": {
                        "total": len(styles),
                        "numpy_music": sum(
                            item["backend"] == "numpy" and item["kind"] == "music"
                            for item in styles
                        ),
                        "numpy_sfx": sum(item["kind"] == "sfx" for item in styles),
                        "fluidsynth_music": sum(
                            item["backend"] == "fluidsynth" for item in styles
                        ),
                    },
                    "runtime": runtime.availability(),
                    "donor_runtime_used": False,
                    "private_port_used": False,
                }
            if action == "styles":
                _fields(payload, {"action"})
                return {"styles": runtime.styles(), "runtime": runtime.availability()}
            if action == "dry_run":
                _fields(payload, {"action", "request"})
                plan, _recipe = runtime.plan(payload)
                return {
                    "status": "planned",
                    "plan": plan,
                    "runtime": runtime.availability(),
                    "renders_audio": False,
                    "downloads_dependencies": False,
                }
            if action == "generate":
                _fields(payload, {"action", "request", "operation_id", "idempotency_key"})
                return runtime.generate(context, payload)
            if action == "operation":
                _fields(payload, {"action", "operation_id"})
                snapshot = runtime.operations.require_owned(
                    _identifier(payload.get("operation_id"), "operation_id"),
                    context.principal.principal_id,
                )
                return runtime.operations.project(snapshot)
            if action == "recover":
                _fields(payload, {"action", "operation_id"})
                return runtime.recover(
                    context, _identifier(payload.get("operation_id"), "operation_id")
                )
            raise ApplicationServiceError(
                "vme.audio.action_unsupported", "VME audio action is unsupported"
            )
        except ApplicationServiceError:
            raise
        except KeyError:
            raise ApplicationServiceError(
                "vme.audio.operation_not_found", "VME audio operation was not found", status=404
            ) from None
        except (JobDocumentConflict, ProductArtifactConflict) as exc:
            raise ApplicationServiceError(
                "vme.audio.conflict", str(exc), status=409
            ) from None
        except (JobDocumentError, ProductArtifactError, OSError, RuntimeError) as exc:
            raise ApplicationServiceError(
                "vme.audio.runtime_failed", str(exc), status=503
            ) from None
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError(
                "vme.audio.invalid_request", str(exc), status=400
            ) from None
        except Exception as error:
            note_failure(
                "vme.audio_request_failed_internally",
                "A VME audio request failed with an error AR does not translate; the caller got only the generic failure answer.",
                component="vme_audio_generation",
                error=error,
                code="vme.audio.internal_failure",
                log=getattr(runtime, "operation_log", None),
            )
            raise ApplicationServiceError(
                "vme.audio.internal_failure", "VME audio generation failed", status=500
            ) from None

    def status() -> ApplicationCapabilityStatus:
        availability = runtime.availability()
        if availability["available"]:
            return ApplicationCapabilityStatus(
                "vme.audio",
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "The 36 NumPy/SFX VME recipes are AR-owned and available; "
                    "managed FluidSynth readiness is reported per recipe"
                ),
            )
        return ApplicationCapabilityStatus(
            "vme.audio",
            "degraded",
            "not_installed",
            "qualified_with_limits",
            True,
            reason=SHARED_MEDIA_INSTALL_MESSAGE,
        )

    return ApplicationServiceBinding("vme.audio", handle, status, actions=VME_AUDIO_ACTIONS)


__all__ = [
    "VME_AUDIO_MAX_DURATION_SECONDS",
    "VME_AUDIO_MAX_WORKING_BYTES",
    "VME_AUDIO_OPERATION_SCHEMA",
    "VME_AUDIO_OPERATION_SCHEMA_VERSION",
    "VME_AUDIO_SAMPLE_RATE",
    "VmeAudioGenerationRuntime",
    "VmeAudioOperationAuthority",
    "build_vme_audio_application_service_binding",
]
