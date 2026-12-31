"""Headless Omni discovery, placement, and generation application services."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .gpu_inventory import observe_nvidia_devices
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
from .omni_engine_catalog import OmniEngineCatalog, load_omni_engine_catalog, omni_quantized_runtime_blockers
from .omni_generic_generation import (
    MAX_GENERIC_OMNI_OUTPUT_ARTIFACTS,
    MAX_GENERIC_OMNI_OUTPUT_ARTIFACT_BYTES,
    _wav_shape_metadata,
    audio_lab_ranked_public_schema,
    generic_omni_public_schema,
    import_generic_omni_result,
    prepare_audio_lab_ranked_request,
    prepare_generic_omni_invocation,
    validate_generic_omni_schema_coverage,
)
from .omni_placement import analyze_omni_placement
from .omni_model_assets import OmniModelAssets
from .omni_result_spool import IDENTITY_FIELDS, OmniResultSpool
from .omni_private_worker import (
    OMNI_GENERIC_PORT_MAX,
    OMNI_GENERIC_PORT_MIN,
    OmniPrivateWorkerCancelledBeforeEffect,
    OmniPrivateWorkerConflict,
    OmniPrivateWorkerError,
    OmniPrivateWorkerManager,
    OmniPrivateWorkerPrerequisiteRejected,
    OmniPrivateWorkerResourceDeferred,
    OmniPrivateWorkerProtocolError,
    OmniPrivateWorkerUnavailable,
    OmniPrivateWorkerUnsupported,
    OmniWorkerLaunchConfiguration,
)
from .operation_debug_log import OperationDebugLog
from .optional_components import OptionalComponentStateAuthority
from .private_worker_lifecycle import PrivateWorkerLifecycleAuthority
from .media_type_compatibility import same_verified_media_type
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


OmniDeviceProvider = Callable[[], list[dict[str, Any]]]
OmniMemoryProvider = Callable[[], int]

OMNI_APPLICATION_OPERATION_SCHEMA = "creator.omni.operation"
OMNI_APPLICATION_OPERATION_SCHEMA_VERSION = 1
OMNI_APPLICATION_OPERATION_PROFILE = JobDocumentOperationProfile(
    document_schema=OMNI_APPLICATION_OPERATION_SCHEMA,
    document_schema_version=OMNI_APPLICATION_OPERATION_SCHEMA_VERSION,
    document_id_prefix="omni:",
    source_authority="omni.application_operation",
    mode="job",
)
MINIMAX_MUSIC3_ENGINE_ID = "minimax_music3"
MAX_OMNI_TEXT_CHARS = 32_000

_OMNI_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")


def _generic_request_schema(engine_id, mode, manager, worker_id=None):
    """Describe static controls, optionally narrowed by one owned loaded worker."""
    schema = (audio_lab_ranked_public_schema(engine_id) if mode == "generate_ranked"
              else generic_omni_public_schema(engine_id, mode))
    properties = schema["properties"]
    if engine_id != "audio_lab" or "sampler" not in properties:
        if worker_id is not None:
            raise ValueError("worker_id schema selection requires Audio Lab generation")
        return schema
    if worker_id is None:
        return schema
    if not isinstance(worker_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,191}", worker_id):
        raise ValueError("worker_id is invalid")
    if manager is None:
        raise ApplicationServiceError("omni.runtime_unavailable", "Audio Lab runtime is unavailable", status=503)
    try:
        state = manager.audio_lab_state(worker_id, timeout_seconds=5.0)
    except KeyError:
        raise ApplicationServiceError("omni.worker_not_found", "Audio Lab worker was not found", status=404) from None
    if state.get("worker_id") != worker_id or state.get("engine_id") != engine_id:
        raise ApplicationServiceError("omni.worker_identity_conflict", "Audio Lab state identity differs", status=409)
    sa = state.get("sa")
    if not isinstance(sa, Mapping):
        raise ApplicationServiceError("omni.runtime_not_loaded", "Load Stable Audio to inspect its generation controls", status=409)
    if sa.get("format") == "diffusers":
        for field in ("sampler", "sigma_min", "sigma_max", "init_noise_level"):
            properties.pop(field, None)
    elif sa.get("format") == "native":
        samplers = sa.get("valid_samplers")
        if not isinstance(samplers, list) or not samplers or any(s not in properties["sampler"]["enum"] for s in samplers):
            raise OmniPrivateWorkerProtocolError("Loaded Audio Lab returned unsupported samplers")
        properties["sampler"].update(enum=samplers, description="Samplers supported by the selected loaded model. Blank keeps its default.")
    if "duration_s" in properties:
        maximum = sa.get("max_duration_s")
        if isinstance(maximum, (int, float)) and not isinstance(maximum, bool) and math.isfinite(maximum) and maximum >= 1:
            properties["duration_s"]["maximum"] = min(properties["duration_s"]["maximum"], maximum)
    return schema


def minimax_music3_public_schema() -> dict[str, Any]:
    """Return the effect-free public request contract enforced by AR."""

    return {
        "schema_version": 1,
        "engine_id": MINIMAX_MUSIC3_ENGINE_ID,
        "mode": "generate",
        "streaming_supported": False,
        "type": "object",
        "additionalProperties": False,
        "required": ["lyrics", "prompt"],
        "properties": {
            "prompt": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_OMNI_TEXT_CHARS,
                "title": "Music direction",
                "description": (
                    "Describe the music, arrangement, and vocal character. Prompt "
                    "and lyrics together may contain at most 32000 characters."
                ),
            },
            "lyrics": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_OMNI_TEXT_CHARS,
                "title": "Lyrics",
                "description": (
                    "Required lyric or instrumental structure text. Prompt and "
                    "lyrics together may contain at most 32000 characters."
                ),
            },
            "duration_s": {
                "type": "number",
                "minimum": 1.0,
                "maximum": 360.0,
                "default": 60.0,
                "title": "Duration (seconds)",
            },
            "seed": {
                "type": "integer",
                "minimum": 0,
                "maximum": 2**63 - 1,
                "default": 0,
                "title": "Seed",
            },
        },
        "private_base64_accepted": False,
        "private_paths_accepted": False,
    }


class OmniRuntimeProtocol(Protocol):
    """Narrow AR-owned runtime surface used by the Omni application service."""

    def minimax_status(self) -> Mapping[str, object]: ...

    def minimax_load(self, payload: Mapping[str, object]) -> Mapping[str, object]: ...

    def minimax_generate(
        self, payload: Mapping[str, object]
    ) -> Mapping[str, object]: ...

    def minimax_unload(self) -> Mapping[str, object]: ...

    def minimax_cancel(self, job_id: str) -> Mapping[str, object]: ...

    def minimax_output_path(self, job_id: str, filename: str) -> Path: ...

    # Optional minimax_discard_output(job_id) -> bool; a runtime without it
    # keeps its private outputs.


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
            "omni.invalid_request", "Omni request must be finite JSON"
        ) from exc
    if not encoded or len(encoded) > 32 * 1024 * 1024:
        raise ApplicationServiceError(
            "omni.invalid_request", "Omni request exceeds its byte limit"
        )
    return hashlib.sha256(encoded).hexdigest()


def _operation_id(payload: Mapping[str, Any]) -> str:
    value = _text(payload, "operation_id")
    if _OMNI_OPERATION_ID.fullmatch(value) is None:
        raise ApplicationServiceError(
            "omni.invalid_request", "operation_id must be a bounded opaque identifier"
        )
    return value


def _idempotency_key(payload: Mapping[str, Any]) -> str:
    try:
        return normalize_product_idempotency_key(payload.get("idempotency_key"))
    except ValueError as exc:
        raise ApplicationServiceError(
            "omni.invalid_request",
            "idempotency_key must be bounded control-free text",
        ) from exc


def _minimax_job_id(*, operation_id: str, owner_id: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(
        f"{owner_id}\0{operation_id}\0{idempotency_key}".encode("utf-8")
    ).hexdigest()
    return "aromni_" + digest[:32]


def _wav_signature(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            prefix = stream.read(12)
    except OSError as error:
        note_failure("omni.minimax_output_unreadable",
                     "The finished MiniMax music file could not be read, so it was reported as not valid audio.",
                     component="omni_application_services", error=error, code="omni.minimax_output_unreadable")
        return False
    return prefix.startswith(b"RIFF") and prefix[8:12] == b"WAVE"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _proc_meminfo_available_mb() -> int | None:
    try:
        text = Path("/proc/meminfo").read_text(encoding="ascii", errors="ignore")
    except OSError:
        return None
    values: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":") and parts[1].isdigit():
            values[parts[0][:-1]] = int(parts[1])
    if "MemAvailable" in values:
        return values["MemAvailable"] // 1024
    if "MemFree" in values:
        return (values["MemFree"] + values.get("Buffers", 0) + values.get("Cached", 0)) // 1024
    return None


def _available_worker_memory_mb() -> int:
    try:
        import psutil
    except ImportError as exc:
        available_mb = _proc_meminfo_available_mb()
        if available_mb is None:
            raise RuntimeError("psutil is required for Omni host-memory analysis") from exc
        return max(0, available_mb - 4096)
    return max(0, int(psutil.virtual_memory().available / 1024**2) - 4096)


def _text(payload: Mapping[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value:
        raise ApplicationServiceError("omni.invalid_request", f"{field} is required")
    return value


def _optional_text(payload: Mapping[str, Any], field: str) -> str | None:
    value = payload.get(field)
    if value is not None and (not isinstance(value, str) or not value):
        raise ApplicationServiceError(
            "omni.invalid_request", f"{field} must be non-empty text or null"
        )
    return value


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    if set(payload) - allowed:
        raise ApplicationServiceError(
            "omni.invalid_request", "Omni request contains unsupported fields"
        )


def _audio_lab_ranked_private_result(
    invoked: Any,
    *,
    worker_id: str,
    invocation_id: str,
    mode: str,
) -> Mapping[str, Any]:
    if not isinstance(invoked, Mapping):
        raise OmniPrivateWorkerProtocolError(
            "Audio Lab private invocation result must be an object"
        )
    if (
        invoked.get("worker_id") != worker_id
        or invoked.get("invocation_id") != invocation_id
        or invoked.get("mode") != mode
        or invoked.get("streaming") is not False
        or not isinstance(invoked.get("result"), Mapping)
    ):
        raise OmniPrivateWorkerProtocolError(
            "Audio Lab private invocation identity differs"
        )
    return invoked["result"]


def _audio_lab_single_private_candidate(
    private_result: Mapping[str, Any],
) -> Mapping[str, Any]:
    direct = private_result.get("audio_base64")
    batch = private_result.get("audios")
    if direct is not None and batch is not None:
        raise OmniPrivateWorkerProtocolError(
            "Audio Lab candidate response has conflicting audio fields"
        )
    if direct is not None:
        return private_result
    if (
        isinstance(batch, (str, bytes, bytearray))
        or not isinstance(batch, Sequence)
        or len(batch) != 1
        or not isinstance(batch[0], Mapping)
        or batch[0].get("audio_base64") in (None, "")
    ):
        raise OmniPrivateWorkerProtocolError(
            "Audio Lab ranked generation must return exactly one audio candidate"
        )
    return batch[0]


def _audio_lab_candidate_from_import(
    imported: Mapping[str, Any],
    *,
    candidate_index: int,
    seed: int | None,
) -> dict[str, Any]:
    artifacts = imported.get("artifacts")
    references = imported.get("artifact_references")
    if (
        not isinstance(artifacts, Sequence)
        or isinstance(artifacts, (str, bytes, bytearray))
        or len(artifacts) != 1
        or not isinstance(artifacts[0], Mapping)
        or not isinstance(references, Sequence)
        or isinstance(references, (str, bytes, bytearray))
        or len(references) != 1
        or not isinstance(references[0], Mapping)
    ):
        raise OmniPrivateWorkerProtocolError(
            "Audio Lab candidate import did not create one artifact reference"
        )
    artifact = dict(artifacts[0])
    facts = imported.get("artifact_technical_facts")
    metadata = (facts.get(artifact.get("artifact_id")) if isinstance(facts, Mapping)
                else artifact.get("metadata"))
    if not isinstance(metadata, Mapping):
        raise OmniPrivateWorkerProtocolError(
            "Audio Lab candidate lacks verified technical facts"
        )
    technical: dict[str, Any] = {}
    for field in (
        "duration_seconds",
        "channels",
        "sample_rate_hz",
        "sample_width_bytes",
    ):
        value = metadata.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            technical[field] = value
    if set(technical) != {
        "duration_seconds",
        "channels",
        "sample_rate_hz",
        "sample_width_bytes",
    }:
        raise OmniPrivateWorkerProtocolError(
            "Audio Lab candidate technical facts are incomplete"
        )
    return {
        "candidate_index": candidate_index,
        "rank": None,
        "score": None,
        "score_failed": False,
        "seed": seed,
        "technical": technical,
        "artifact": artifact,
        "artifact_reference": dict(references[0]),
        "best": False,
    }


def _rank_audio_lab_candidates(
    candidates: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    ordered = sorted(
        (dict(item) for item in candidates),
        key=lambda item: (
            item.get("score") is None,
            -(float(item["score"])) if item.get("score") is not None else 0.0,
            int(item["candidate_index"]),
        ),
    )
    for rank, candidate in enumerate(ordered, start=1):
        candidate["rank"] = rank
        candidate["best"] = rank == 1 and candidate.get("score") is not None
    return ordered


def _audio_lab_ranked_result(
    *,
    operation_id: str,
    worker_id: str,
    job_id: str,
    n_requested: int,
    requested_seed: int | None,
    candidates: Sequence[Mapping[str, Any]],
    stage: str,
    cancelled: bool,
    generation_failures: int = 0,
    engine_id: str = "audio_lab",
    score_worker_id: str | None = None,
) -> dict[str, Any]:
    ranked = _rank_audio_lab_candidates(candidates)
    return {
        "schema_version": 1,
        "operation_id": operation_id,
        "engine_id": engine_id,
        **({"score_worker_id": score_worker_id} if score_worker_id else {}),
        "worker_id": worker_id,
        "mode": "generate_ranked",
        "job_id": job_id,
        "stage": stage,
        "n_requested": n_requested,
        "n_completed": len(ranked),
        "requested_seed": requested_seed,
        "seed_strategy": (
            "sequential_incrementing_seed"
            if requested_seed is not None
            else "sequential_worker_random_seeds"
        ),
        "cancelled": cancelled,
        "scoring_failed": bool(ranked)
        and all(candidate.get("score") is None for candidate in ranked),
        "generation_failure_count": generation_failures,
        "candidates": ranked,
        "private_fields_redacted": True,
        "weighted_runtime_qualified": False,
    }


def _minimax_load_request(payload: Mapping[str, Any]) -> dict[str, object]:
    request = payload.get("request", {})
    if not isinstance(request, Mapping):
        raise ApplicationServiceError(
            "omni.invalid_request", "request must be an object"
        )
    allowed = {"device", "bf16", "cpu_offload", "cpu_memory_mb", "reserve_mb"}
    unexpected = sorted(set(request) - allowed)
    if unexpected:
        raise ApplicationServiceError(
            "omni.invalid_request",
            "MiniMax load request contains unsupported fields: "
            + ", ".join(unexpected),
        )
    result: dict[str, object] = {}
    device = request.get("device")
    if device is not None:
        if not isinstance(device, str) or not device or len(device) > 256:
            raise ApplicationServiceError(
                "omni.invalid_request", "request.device must be bounded text or null"
            )
        result["device"] = device
    for name, default in (("bf16", True), ("cpu_offload", True)):
        value = request.get(name, default)
        if not isinstance(value, bool):
            raise ApplicationServiceError(
                "omni.invalid_request", f"request.{name} must be boolean"
            )
        result[name] = value
    for name, default, maximum in (
        ("cpu_memory_mb", None, 1024 * 1024),
        ("reserve_mb", 256, 64 * 1024),
    ):
        if name == "cpu_memory_mb" and name not in request:
            continue  # The runtime estimates installed content at the selected dtype.
        value = request.get(name, default)
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= maximum
        ):
            raise ApplicationServiceError(
                "omni.invalid_request", f"request.{name} is outside its supported range"
            )
        result[name] = value
    return result


def _component_statuses(
    authority: OptionalComponentStateAuthority | None,
) -> Mapping[str, str] | None:
    if authority is None:
        return None
    state = authority.observe()
    return {
        str(component_id): str(record["status"])
        for component_id, record in state["components"].items()
    }


def _component_status(statuses: Mapping[str, str] | None, component_id: str) -> str:
    if statuses is None:
        return "unknown"
    return statuses.get(component_id, "absent")


def _worker_records(
    lifecycle: PrivateWorkerLifecycleAuthority | None,
) -> tuple[Mapping[str, Any], ...]:
    if lifecycle is None:
        return ()
    return tuple(
        worker.as_dict()
        for worker in lifecycle.list(include_terminal=False)
        if worker.definition.capability_id.startswith("omni.")
    )


# The actions handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
OMNI_MANAGE_ACTIONS = frozenset({
    "analyze", "asset_list", "asset_register", "asset_remove", "catalog", "engine", "load", "placement_families",
    "runtime_status", "schema", "unload", "worker_abort", "worker_list", "worker_load", "worker_lora_attach",
    "worker_lora_detach", "worker_lora_list", "worker_start", "worker_status", "worker_stop", "worker_unload",
    "workers",
})


def build_omni_management_application_service_binding(
    *,
    catalog: OmniEngineCatalog | None = None,
    lifecycle: PrivateWorkerLifecycleAuthority | None = None,
    component_state: OptionalComponentStateAuthority | None = None,
    runtime: OmniRuntimeProtocol | None = None,
    generic_manager: OmniPrivateWorkerManager | None = None,
    model_hub=None,
    device_provider: OmniDeviceProvider = observe_nvidia_devices,
    memory_provider: OmniMemoryProvider = _available_worker_memory_mb,
) -> ApplicationServiceBinding:
    """Expose catalog, placement, and closed private-worker controls."""

    catalog = load_omni_engine_catalog() if catalog is None else catalog
    if not isinstance(catalog, OmniEngineCatalog):
        raise TypeError("catalog must be OmniEngineCatalog")
    if lifecycle is not None and not isinstance(
        lifecycle, PrivateWorkerLifecycleAuthority
    ):
        raise TypeError("lifecycle must be PrivateWorkerLifecycleAuthority or null")
    if component_state is not None and not isinstance(
        component_state, OptionalComponentStateAuthority
    ):
        raise TypeError(
            "component_state must be OptionalComponentStateAuthority or null"
        )
    if generic_manager is not None:
        for method_name in (
            "start",
            "list",
            "status",
            "load",
            "unload",
            "ace_step_loras",
            "ace_step_lora_attach",
            "ace_step_lora_detach",
            "abort",
            "stop",
        ):
            if not callable(getattr(generic_manager, method_name, None)):
                raise TypeError(
                    "generic_manager must expose the closed Omni manager surface"
                )
    if not callable(device_provider) or not callable(memory_provider):
        raise TypeError("Omni resource providers must be callable")

    assets = None
    if generic_manager is not None and model_hub is not None:
        assets = OmniModelAssets(generic_manager.state_root, model_hub)
        generic_manager.model_assets = assets

    def require_assets():
        if assets is None:
            raise ApplicationServiceError("omni.assets_unavailable", "Managed asset registration is unavailable", status=503)
        return assets

    def selected_variant(engine, variant_id):
        if isinstance(variant_id, str) and variant_id.startswith("custom:"):
            asset = require_assets().require(engine.engine_id, "model", variant_id)
            return {"variant_id": variant_id, "display_name": f"Custom: {asset['name']}",
                    "estimated_vram_mb": asset["estimated_vram_mb"], "confidence": "qualified_with_limits", "default": False}
        return engine.variant(variant_id).as_dict()

    def require_generic_manager() -> OmniPrivateWorkerManager:
        if generic_manager is None:
            raise ApplicationServiceError(
                "omni.runtime_unavailable",
                "Generic Omni private-worker supervision is disabled",
                status=503,
            )
        return generic_manager

    def generic_workers() -> tuple[Mapping[str, Any], ...]:
        manager = require_generic_manager()
        observed = manager.list()
        if isinstance(observed, (str, bytes)) or not isinstance(observed, tuple):
            try:
                observed = tuple(observed)
            except TypeError as exc:
                raise TypeError("Generic Omni worker list must be a sequence") from exc
        if len(observed) > 32:
            raise RuntimeError("Generic Omni worker list exceeds its manager bound")
        if any(not isinstance(item, Mapping) for item in observed):
            raise TypeError("Generic Omni worker status must be an object")
        return tuple(observed)

    def managed_process_ids() -> set[int]:
        result: set[int] = set()
        for item in _worker_records(lifecycle):
            process = item.get("process")
            if not isinstance(process, Mapping):
                continue
            pid = process.get("pid")
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
                result.add(pid)
        return result

    def analyze(
        engine_id: str,
        variant_id: str | None,
        placement: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        engine = catalog.require(engine_id)
        variant = selected_variant(engine, variant_id)
        devices = device_provider()
        if not isinstance(devices, list):
            raise TypeError("Omni device provider must return a list")
        plan = analyze_omni_placement(
            model=engine.engine_id,
            variant=variant["variant_id"],
            placement_family=engine.placement_family,
            estimated_vram_mb=variant["estimated_vram_mb"],
            legacy_device=None,
            placement=placement,
            devices=devices,
            managed_pids=managed_process_ids(),
            available_worker_memory_mb=memory_provider(),
        )
        selected_component_id = (
            f"omni.minicpm-o-{variant['variant_id']}"
            if engine.engine_id == "minicpm_o" and str(variant["variant_id"]).startswith("5_5")
            else engine.optional_component_id
        )
        component_status = _component_status(
            _component_statuses(component_state),
            selected_component_id,
        )
        worker_start_blockers: list[str] = []
        if engine.engine_id == MINIMAX_MUSIC3_ENGINE_ID:
            generic_start_supported = False
        elif engine.transfer_state == "source_transferred":
            generic_start_supported = generic_manager is not None
            if generic_manager is None:
                worker_start_blockers.append("omni.runtime_supervisor_not_qualified")
        else:
            generic_start_supported = False
            worker_start_blockers.append("omni.adapter_not_transferred")
        if component_status != "installed":
            worker_start_blockers.append("omni.optional_component_not_installed")
        content_reader = getattr(generic_manager, "variant_content", None)
        if callable(content_reader):
            content = content_reader(engine_id, variant["variant_id"])
            if content is not None and not content["content_present"]:
                worker_start_blockers.append("omni.variant_content_missing:" + variant["variant_id"])
        worker_start_blockers.extend(omni_quantized_runtime_blockers(engine_id, variant["variant_id"]))
        worker_start_blockers.extend(
            f"omni.placement:{item}" for item in plan["blockers"]
        )
        execution_blockers = list(worker_start_blockers)
        weighted_runtime_qualified = engine.transfer_state == "verified"
        if (
            engine.engine_id != MINIMAX_MUSIC3_ENGINE_ID
            and not weighted_runtime_qualified
        ):
            execution_blockers.append("omni.weighted_runtime_not_qualified")
        return {
            "engine": engine.as_dict(),
            "variant": variant,
            "component_status": component_status,
            "placement_plan": plan,
            "generic_worker_start_supported": generic_start_supported,
            "worker_start_blockers": worker_start_blockers,
            "worker_start_ready": generic_start_supported and not worker_start_blockers,
            "weighted_runtime_qualified": weighted_runtime_qualified,
            "execution_blockers": execution_blockers,
            "execution_ready": not execution_blockers,
            "observed_at_ns": max(time.time_ns(), 1),
            "loads_weights": False,
        }

    def private_port(value: Any) -> int:
        if value is not None:
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not OMNI_GENERIC_PORT_MIN <= value <= OMNI_GENERIC_PORT_MAX
            ):
                raise ApplicationServiceError(
                    "omni.invalid_request",
                    "port is outside the managed generic Omni private pool",
                )
            return value
        occupied = {
            int(item["port"])
            for item in generic_workers()
            if isinstance(item.get("port"), int)
            and not isinstance(item.get("port"), bool)
        }
        try:
            return next(
                port
                for port in range(OMNI_GENERIC_PORT_MIN, OMNI_GENERIC_PORT_MAX + 1)
                if port not in occupied
            )
        except StopIteration:
            raise ApplicationServiceError(
                "omni.worker_limit_reached",
                "No generic Omni private port is available",
                status=409,
            ) from None

    def worker_result(value: Any, action: str) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise TypeError(f"Generic Omni {action} result must be an object")
        return dict(value)

    def runtime_status() -> Mapping[str, object]:
        if runtime is None:
            raise ApplicationServiceError(
                "omni.runtime_unavailable",
                "The private Omni runtime is disabled",
                status=503,
            )
        observed = runtime.minimax_status()
        if not isinstance(observed, Mapping):
            raise TypeError("Omni runtime status must be an object")
        return observed

    def engine_record(
        engine_id: str,
        *,
        component_statuses: Mapping[str, str] | None = None,
        worker_records: tuple[Mapping[str, Any], ...] | None = None,
    ) -> dict[str, Any]:
        engine = catalog.require(engine_id)
        if component_statuses is None:
            component_statuses = _component_statuses(component_state)
        if worker_records is None:
            worker_records = _worker_records(lifecycle)
        workers = [
            item
            for item in worker_records
            if item["definition"]["capability_id"] == engine.runtime_capability_id
        ]
        definition = engine.as_dict()
        if assets is not None and engine_id in {"ace_step", "audio_lab"}:
            definition["variants"].extend(selected_variant(engine, item["identity"])
                for item in assets.inventory(engine_id, include_available=False)["assets"] if item["kind"] == "model" and item["present"])
        content_reader = getattr(generic_manager, "variant_content", None)
        content = []
        content_errors = []
        if callable(content_reader):
            for variant in engine.variants:
                try:
                    value = content_reader(engine_id, variant.variant_id)
                    if value is not None:
                        content.append(dict(value))
                except (OmniPrivateWorkerError, OSError, ValueError, TypeError):
                    # Optional discovery must not hide unrelated engines. Never
                    # label an unknown check as present/missing or expose paths.
                    content_errors.append({"variant_id": variant.variant_id,
                                           "code": "omni.variant_content_unavailable"})
        return {
            **({"variant_content": content} if content else {}),
            **({"variant_content_errors": content_errors} if content_errors else {}),
            "definition": definition,
            "component_status": _component_status(
                component_statuses, engine.optional_component_id
            ),
            "workers": workers,
            "runtime_ready": any(
                item["state"] in {"ready", "loaded", "busy"} for item in workers
            ),
            "generic_worker_supervision_available": (
                generic_manager is not None
                and engine.engine_id != MINIMAX_MUSIC3_ENGINE_ID
                and engine.transfer_state == "source_transferred"
            ),
            "weighted_runtime_qualified": engine.transfer_state == "verified",
        }

    def handle(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload, "action")
            if not isinstance(action, str) or action not in OMNI_MANAGE_ACTIONS:
                raise ApplicationServiceError(
                    "omni.action_unsupported", "Omni management action is unsupported. Supported actions: " + ", ".join(sorted(OMNI_MANAGE_ACTIONS))
                )
            if action == "schema":
                _fields(payload, {"action", "engine_id", "mode", "worker_id"})
                engine_id = _text(payload, "engine_id")
                mode = _text(payload, "mode")
                if engine_id == MINIMAX_MUSIC3_ENGINE_ID:
                    if payload.get("worker_id") is not None:
                        raise ValueError("MiniMax schema does not accept worker_id")
                    if mode != "generate":
                        raise ApplicationServiceError(
                            "omni.mode_unsupported",
                            "MiniMax Music 3 supports only generate mode",
                            status=409,
                        )
                    return minimax_music3_public_schema()
                try:
                    return _generic_request_schema(engine_id, mode, generic_manager, payload.get("worker_id"))
                except OmniPrivateWorkerUnsupported as exc:
                    raise ApplicationServiceError(
                        "omni.mode_unsupported", str(exc), status=409
                    ) from None
            if action == "runtime_status":
                _fields(payload, {"action", "engine_id"})
                engine_id = _text(payload, "engine_id")
                if engine_id == MINIMAX_MUSIC3_ENGINE_ID:
                    return {"schema_version": 1, **dict(runtime_status())}
                engine = catalog.require(engine_id)
                workers = [dict(item) for item in generic_workers()
                           if item.get("engine_id") == engine_id] if generic_manager is not None else []
                live_workers = [item for item in workers
                                if isinstance(item.get("process"), Mapping)
                                and item["process"].get("live") is True
                                and item.get("process_integrity_error") is None]
                running = any(item.get("state") in {"ready", "loaded", "busy"} for item in live_workers)
                loaded = any(item.get("loaded") is True
                             and item.get("state") in {"loaded", "busy"} for item in live_workers)
                return {
                    "schema_version": 1,
                    "engine_id": engine_id,
                    "component_status": _component_status(
                        _component_statuses(component_state), engine.optional_component_id),
                    "workers": workers,
                    "running": running,
                    "model_loaded": loaded,
                    "generic_worker_supervision_available": (
                        generic_manager is not None and engine.transfer_state == "source_transferred"),
                    "weighted_runtime_qualified": engine.transfer_state == "verified",
                    "read_only": True,
                    "guidance": (
                        "No active worker means not started, not absent model files. "
                        "For an installed component, use analyze to check placement and worker_start_ready, "
                        "then authorized worker_start and worker_load. Inspect the exact worker with "
                        "worker_status. asset_list reports registered supplemental assets, not all pack weights. "
                        "Running or loaded does not certify model quality or authorize generation."
                    ),
                }
            if action == "load":
                _fields(payload, {"action", "engine_id", "request"})
                if _text(payload, "engine_id") != MINIMAX_MUSIC3_ENGINE_ID:
                    raise ApplicationServiceError(
                        "omni.engine_not_qualified",
                        "The requested Omni engine has no qualified runtime control",
                        status=409,
                    )
                if runtime is None:
                    runtime_status()
                    raise AssertionError("unreachable")
                result = runtime.minimax_load(_minimax_load_request(payload))
                if not isinstance(result, Mapping):
                    raise TypeError("Omni load result must be an object")
                return {
                    "schema_version": 1,
                    "engine_id": MINIMAX_MUSIC3_ENGINE_ID,
                    "action": "load",
                    "runtime": dict(result),
                    "status": dict(runtime_status()),
                }
            if action == "unload":
                _fields(payload, {"action", "engine_id", "confirmation"})
                if _text(payload, "engine_id") != MINIMAX_MUSIC3_ENGINE_ID:
                    raise ApplicationServiceError(
                        "omni.engine_not_qualified",
                        "The requested Omni engine has no qualified runtime control",
                        status=409,
                    )
                if payload.get("confirmation") != "unload:minimax_music3":
                    raise ApplicationServiceError(
                        "omni.confirmation_required",
                        "Unload requires confirmation unload:minimax_music3",
                        status=409,
                    )
                if runtime is None:
                    runtime_status()
                    raise AssertionError("unreachable")
                result = runtime.minimax_unload()
                if not isinstance(result, Mapping):
                    raise TypeError("Omni unload result must be an object")
                return {
                    "schema_version": 1,
                    "engine_id": MINIMAX_MUSIC3_ENGINE_ID,
                    "action": "unload",
                    "runtime": dict(result),
                    "status": dict(runtime_status()),
                }
            if action == "catalog":
                _fields(payload, {"action"})
                statuses = _component_statuses(component_state)
                workers = _worker_records(lifecycle)
                return {
                    "schema_version": 1,
                    "engines": [
                        engine_record(
                            item.engine_id,
                            component_statuses=statuses,
                            worker_records=workers,
                        )
                        for item in catalog.list()
                    ],
                }
            if action == "engine":
                _fields(payload, {"action", "engine_id"})
                return engine_record(_text(payload, "engine_id"))
            if action == "workers":
                _fields(payload, {"action"})
                return {"workers": list(_worker_records(lifecycle))}
            if action == "worker_list":
                _fields(payload, {"action"})
                return {
                    "schema_version": 1,
                    "workers": [dict(item) for item in generic_workers()],
                    "maximum_workers": 32,
                    "private_port_range": [
                        OMNI_GENERIC_PORT_MIN,
                        OMNI_GENERIC_PORT_MAX,
                    ],
                }
            if action == "worker_status":
                _fields(payload, {"action", "worker_id"})
                return worker_result(
                    require_generic_manager().status(_text(payload, "worker_id")),
                    "status",
                )
            if action == "asset_list":
                _fields(payload, {"action", "engine_id"})
                return require_assets().inventory(_text(payload, "engine_id"))
            if action in {"asset_register", "asset_remove"}:
                _fields(payload, {"action", "engine_id", "kind", "name", "files", "subfolder", "estimated_vram_mb", "dry_run", "confirmation"})
                registry = require_assets()
                engine, kind, name = (_text(payload, field) for field in ("engine_id", "kind", "name"))
                dry_run = payload.get("dry_run", True)
                if not isinstance(dry_run, bool):
                    raise ValueError("dry_run must be boolean")
                def check_active():
                    if _context.cancelled() or _context.deadline_expired():
                        raise ApplicationServiceError("omni.cancelled", "Asset operation cancelled or expired", status=408)
                if action == "asset_remove":
                    if payload.get("confirmation") != f"remove-asset:{engine}:{kind}:{name}":
                        raise ValueError("Exact asset removal confirmation is required")
                    with require_generic_manager().asset_mutation(engine):
                        return registry.remove(engine, kind, name, check_active=check_active)
                if not dry_run and payload.get("confirmation") != f"register-asset:{engine}:{kind}:{name}":
                    raise ValueError("Exact asset registration confirmation is required")
                options = {"subfolder": payload.get("subfolder", ""), "estimated_vram_mb": payload.get("estimated_vram_mb"),
                           "dry_run": dry_run, "check_active": check_active}
                if dry_run:
                    return registry.register(engine, kind, name, payload.get("files"), **options)
                with require_generic_manager().asset_mutation(engine):
                    return registry.register(engine, kind, name, payload.get("files"), **options)
            if action == "worker_start":
                _fields(
                    payload,
                    {
                        "action",
                        "engine_id",
                        "variant_id",
                        "instance_id",
                        "port",
                        "placement",
                        "precision",
                        "trust_remote_code",
                        "lora_asset",
                        "confirmation",
                    },
                )
                manager = require_generic_manager()
                engine_id = _text(payload, "engine_id")
                if engine_id == MINIMAX_MUSIC3_ENGINE_ID:
                    raise ApplicationServiceError(
                        "omni.engine_not_generic",
                        "MiniMax Music 3 uses its separately qualified supervisor",
                        status=409,
                    )
                placement = payload.get("placement")
                if placement is not None and not isinstance(placement, Mapping):
                    raise ApplicationServiceError(
                        "omni.invalid_request", "placement must be an object or null"
                    )
                analysis = analyze(
                    engine_id,
                    _optional_text(payload, "variant_id"),
                    placement,
                )
                if analysis["worker_start_blockers"]:
                    raise ApplicationServiceError(
                        "omni.worker_start_blocked",
                        "Generic Omni worker start is blocked: "
                        + ", ".join(analysis["worker_start_blockers"]),
                        status=409,
                    )
                precision = payload.get("precision", "auto")
                if not isinstance(precision, str) or not precision:
                    raise ApplicationServiceError(
                        "omni.invalid_request", "precision must be non-empty text"
                    )
                trust_remote_code = payload.get("trust_remote_code", False)
                if not isinstance(trust_remote_code, bool):
                    raise ApplicationServiceError(
                        "omni.invalid_request", "trust_remote_code must be boolean"
                    )
                instance_id = _text(payload, "instance_id")
                if trust_remote_code and payload.get("confirmation") != (
                    f"trust-remote-code:{engine_id}:{instance_id}"
                ):
                    raise ApplicationServiceError(
                        "omni.confirmation_required",
                        "Enabling remote model code requires the exact engine and "
                        "instance confirmation",
                        status=409,
                    )
                configuration = OmniWorkerLaunchConfiguration(
                    instance_id=instance_id,
                    engine_id=engine_id,
                    variant_id=str(analysis["variant"]["variant_id"]),
                    port=private_port(payload.get("port")),
                    placement_plan=analysis["placement_plan"],
                    precision=precision,
                    trust_remote_code=trust_remote_code,
                    lora_asset=payload.get("lora_asset"),
                )
                result = worker_result(manager.start(configuration), "start")
                return {
                    "schema_version": 1,
                    "action": "worker_start",
                    "worker": result,
                    "worker_start_analysis": analysis,
                }
            if action == "worker_load":
                _fields(payload, {"action", "worker_id", "request", "confirmation"})
                worker_id = _text(payload, "worker_id")
                if payload.get("confirmation") != f"load:{worker_id}":
                    raise ApplicationServiceError(
                        "omni.confirmation_required",
                        f"Load requires confirmation load:{worker_id}",
                        status=409,
                    )
                request = payload.get("request", {})
                if not isinstance(request, Mapping):
                    raise ApplicationServiceError(
                        "omni.invalid_request", "request must be an object"
                    )
                return worker_result(
                    require_generic_manager().load(worker_id, request, cancelled=_context.cancelled,
                                                   deadline_monotonic_ns=_context.deadline_monotonic_ns), "load"
                )
            if action == "worker_unload":
                _fields(payload, {"action", "worker_id", "confirmation"})
                worker_id = _text(payload, "worker_id")
                if payload.get("confirmation") != f"unload:{worker_id}":
                    raise ApplicationServiceError(
                        "omni.confirmation_required",
                        f"Unload requires confirmation unload:{worker_id}",
                        status=409,
                    )
                manager = require_generic_manager()
                unloaded = worker_result(manager.unload(worker_id), "unload")
                if unloaded.get("unloaded") is not True:
                    raise ApplicationServiceError(
                        "omni.unload_unverified",
                        f"Unload for {worker_id} did not return a verified unloaded receipt",
                        status=503,
                    )
                try:
                    post_status = worker_result(manager.status(worker_id), "status")
                except (
                    KeyError,
                    IndexError,
                    OmniPrivateWorkerError,
                    ApplicationServiceError,
                    TypeError,
                    ValueError,
                ) as error:
                    raise ApplicationServiceError(
                        "omni.unload_unverified",
                        f"Post-unload status verification failed for {worker_id}: {error}",
                        status=503,
                    ) from None
                if (
                    not isinstance(post_status, Mapping)
                    or post_status.get("state") != "ready"
                    or ("loaded" in post_status and post_status.get("loaded") is not False)
                ):
                    raise ApplicationServiceError(
                        "omni.unload_unverified",
                        f"Post-unload status for {worker_id} did not confirm an unloaded ready worker",
                        status=503,
                    )
                receipt_worker_id = unloaded.get("worker_id")
                if not isinstance(receipt_worker_id, str) or not receipt_worker_id:
                    receipt_worker_id = worker_id
                return {
                    **unloaded,
                    "schema_version": 1,
                    "action": "worker_unload",
                    "worker_id": receipt_worker_id,
                    "unloaded": True,
                    "replayed": bool(unloaded.get("replayed", False)),
                    "status": post_status,
                }
            if action == "worker_lora_list":
                _fields(payload, {"action", "worker_id"})
                return worker_result(
                    require_generic_manager().ace_step_loras(
                        _text(payload, "worker_id")
                    ),
                    "ACE-Step LoRA list",
                )
            if action == "worker_lora_attach":
                _fields(
                    payload,
                    {
                        "action",
                        "worker_id",
                        "name",
                        "multiplier",
                        "adapter_file",
                        "confirmation",
                    },
                )
                worker_id = _text(payload, "worker_id")
                name = _text(payload, "name")
                if len(name) > 128:
                    raise ApplicationServiceError(
                        "omni.invalid_request", "name exceeds its character bound"
                    )
                if payload.get("confirmation") != (
                    f"attach-lora:{worker_id}:{name}"
                ):
                    raise ApplicationServiceError(
                        "omni.confirmation_required",
                        "LoRA attachment requires the exact worker and name confirmation",
                        status=409,
                    )
                multiplier = payload.get("multiplier", 1.0)
                if isinstance(multiplier, bool) or not isinstance(
                    multiplier, (int, float)
                ):
                    raise ApplicationServiceError(
                        "omni.invalid_request", "multiplier must be a number"
                    )
                selected_multiplier = float(multiplier)
                if not -2.0 <= selected_multiplier <= 2.0:
                    raise ApplicationServiceError(
                        "omni.invalid_request", "multiplier is outside [-2, 2]"
                    )
                adapter_file = _optional_text(payload, "adapter_file")
                if adapter_file is not None and (
                    len(adapter_file) > 200
                    or "/" in adapter_file
                    or "\\" in adapter_file
                    or not adapter_file.endswith(".safetensors")
                ):
                    raise ApplicationServiceError(
                        "omni.invalid_request",
                        "adapter_file must be a bounded safetensors basename",
                    )
                return worker_result(
                    require_generic_manager().ace_step_lora_attach(
                        worker_id,
                        name,
                        multiplier=selected_multiplier,
                        adapter_file=adapter_file,
                    ),
                    "ACE-Step LoRA attach",
                )
            if action == "worker_lora_detach":
                _fields(payload, {"action", "worker_id", "name", "confirmation"})
                worker_id = _text(payload, "worker_id")
                name = _text(payload, "name")
                if len(name) > 128:
                    raise ApplicationServiceError(
                        "omni.invalid_request", "name exceeds its character bound"
                    )
                if payload.get("confirmation") != (
                    f"detach-lora:{worker_id}:{name}"
                ):
                    raise ApplicationServiceError(
                        "omni.confirmation_required",
                        "LoRA detachment requires the exact worker and name confirmation",
                        status=409,
                    )
                return worker_result(
                    require_generic_manager().ace_step_lora_detach(worker_id, name),
                    "ACE-Step LoRA detach",
                )
            if action == "worker_abort":
                _fields(payload, {"action", "worker_id", "invocation_id"})
                return worker_result(
                    require_generic_manager().abort(
                        _text(payload, "worker_id"),
                        _text(payload, "invocation_id"),
                    ),
                    "abort",
                )
            if action == "worker_stop":
                _fields(payload, {"action", "worker_id", "confirmation"})
                worker_id = _text(payload, "worker_id")
                if payload.get("confirmation") != f"stop:{worker_id}":
                    raise ApplicationServiceError(
                        "omni.confirmation_required",
                        f"Stop requires confirmation stop:{worker_id}",
                        status=409,
                    )
                return worker_result(require_generic_manager().stop(worker_id), "stop")
            if action == "placement_families":
                _fields(payload, {"action"})
                return {
                    "families": {
                        "dedicated_single_device": (
                            "One complete engine per selected device; replicas are "
                            "separate workers, not sharding."
                        ),
                        "standalone_sharding": (
                            "One compatible model may distribute modules across its "
                            "visible devices using an engine-specific device map."
                        ),
                        "component_split": (
                            "Independent components may use different devices; this "
                            "is not tensor or layer sharding."
                        ),
                        "staged_execution": (
                            "Separate operations with persisted intermediates and "
                            "verified unload boundaries; not a placement alias."
                        ),
                        "independent_replicas": (
                            "Separate workers scheduled concurrently for throughput."
                        ),
                        "explicit_cpu_offload": (
                            "Bounded host RAM is reserved explicitly and never treated "
                            "as invisible spare VRAM."
                        ),
                    }
                }
            if action == "analyze":
                _fields(
                    payload,
                    {"action", "engine_id", "variant_id", "placement"},
                )
                placement = payload.get("placement")
                if placement is not None and not isinstance(placement, Mapping):
                    raise ApplicationServiceError(
                        "omni.invalid_request", "placement must be an object or null"
                    )
                return analyze(
                    _text(payload, "engine_id"),
                    _optional_text(payload, "variant_id"),
                    placement,
                )
            raise ApplicationServiceError(
                "omni.action_unsupported", "Omni management action is unsupported. Supported actions: " + ", ".join(sorted(OMNI_MANAGE_ACTIONS))
            )
        except ApplicationServiceError:
            raise
        except OmniPrivateWorkerUnsupported as exc:
            raise ApplicationServiceError(
                "omni.operation_unsupported", str(exc), status=409
            ) from None
        except OmniPrivateWorkerConflict as exc:
            raise ApplicationServiceError(
                "omni.worker_conflict", str(exc), status=409
            ) from None
        except OmniPrivateWorkerUnavailable as exc:
            raise ApplicationServiceError(
                "omni.runtime_unavailable", str(exc), status=503
            ) from None
        except OmniPrivateWorkerProtocolError as exc:
            raise ApplicationServiceError(
                "omni.private_protocol_failed", str(exc), status=502
            ) from None
        except OmniPrivateWorkerError as exc:
            raise ApplicationServiceError(
                "omni.runtime_failed", str(exc), status=503
            ) from None
        except KeyError as exc:
            raise ApplicationServiceError(
                "omni.not_found", str(exc), status=404
            ) from None
        except (OSError, RuntimeError) as exc:
            raise ApplicationServiceError(
                "omni.observation_failed", str(exc), status=503
            ) from None
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError(
                "omni.invalid_request", str(exc), status=400
            ) from None

    def status() -> ApplicationCapabilityStatus:
        return ApplicationCapabilityStatus(
            "omni.manage",
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=(
                "Omni engine discovery, no-weight placement analysis, qualified "
                "MiniMax controls, and closed generic private-worker lifecycle "
                "controls are ready where H2 is composed; installation and "
                "weighted qualification remain separate facts"
            ),
        )

    return ApplicationServiceBinding("omni.manage", handle, status, actions=OMNI_MANAGE_ACTIONS)


class OmniApplicationOperationAuthority:
    """Durable single-attempt fence for AR-owned Omni effects."""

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
                OMNI_APPLICATION_OPERATION_PROFILE,
                component="omni_application_services",
                operation_log=self.operation_log,
            )
            with self._source_lock:
                self._registered_sources.update(restored)

    def _register_source(
        self, snapshot: JobDocumentSnapshot
    ) -> JobDocumentOperationSource:
        source = JobDocumentOperationSource.from_snapshot(
            self.store,
            OMNI_APPLICATION_OPERATION_PROFILE,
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
                "omni.operation_identity_conflict",
                "The operation identifier belongs to another product operation",
                status=409,
            ) from exc

    def _tombstone_identity_conflict(self, snapshot: JobDocumentSnapshot) -> None:
        self.store.delete(
            snapshot.document_id,
            expected_revision=snapshot.revision,
            command_id=(
                f"{snapshot.document['operation_id']}:identity-conflict-delete:"
                f"{snapshot.revision}"
            ),
            confirmation=f"delete:{snapshot.document_id}:{snapshot.revision}",
        )

    @staticmethod
    def _document_id(operation_id: str) -> str:
        return "omni:" + operation_id

    def _log(
        self,
        event_type: str,
        operation_id: str,
        state: str,
        details: Mapping[str, Any],
        *,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="ERROR" if state in {"indeterminate", "rejected"} else "INFO",
            event_type=event_type,
            component="omni.application_operations",
            message="Omni application operation state changed",
            correlation={
                "operation_id": operation_id,
                "capability_id": "omni.generate",
            },
            details=dict(details),
            outcome=state,
            durable=durable,
        )

    def reserve(
        self,
        *,
        operation_id: str,
        owner_id: str,
        idempotency_key: str,
        engine_id: str,
        request: Mapping[str, Any],
        job_id: str,
        worker_id: str | None = None,
        mode: str | None = None,
        streaming: bool | None = None,
        initial_result: Mapping[str, Any] | None = None,
    ) -> tuple[JobDocumentSnapshot, bool]:
        try:
            idempotency_key = normalize_product_idempotency_key(idempotency_key)
        except ValueError as exc:
            raise ApplicationServiceError(
                "omni.invalid_request",
                "idempotency_key must be bounded control-free text",
            ) from exc
        request_sha256 = _canonical_hash(request)
        normalized_initial_result: dict[str, Any] | None = None
        if initial_result is not None:
            try:
                encoded_initial_result = json.dumps(
                    dict(initial_result),
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            except (RecursionError, TypeError, ValueError) as exc:
                raise ValueError("Omni initial result must be finite JSON") from exc
            if len(encoded_initial_result) > 512 * 1024:
                raise ValueError("Omni initial result exceeds its byte bound")
            normalized_initial_result = json.loads(encoded_initial_result)
        document_id = self._document_id(operation_id)
        with self._lock:
            try:
                current = self.store.load(document_id)
            except KeyError:
                try:
                    current = self.store.load(document_id, include_deleted=True)
                except KeyError:
                    try:
                        document = {
                            "schema_version": OMNI_APPLICATION_OPERATION_SCHEMA_VERSION,
                            "operation_id": operation_id,
                            "owner_id": owner_id,
                            "idempotency_key": idempotency_key,
                            "capability_id": "omni.generate",
                            "action": "generate",
                            "engine_id": engine_id,
                            "request_sha256": request_sha256,
                            "state": "reserved",
                            "job_id": job_id,
                            "result": normalized_initial_result,
                            "failure_code": None,
                            "attempt": 1,
                            "artifact_ids": [],
                        }
                        if worker_id is not None:
                            document.update(
                                worker_id=worker_id,
                                mode=mode,
                                streaming=streaming,
                            )
                        created = self.store.create(
                            document_id,
                            document,
                            document_schema=OMNI_APPLICATION_OPERATION_SCHEMA,
                            document_schema_version=(
                                OMNI_APPLICATION_OPERATION_SCHEMA_VERSION
                            ),
                            command_id=f"{operation_id}:reserve",
                        )
                    except JobDocumentConflict as exc:
                        try:
                            current = self.store.load(document_id, include_deleted=True)
                        except KeyError:
                            raise ApplicationServiceError(
                                "omni.operation_identity_conflict",
                                "The operation identifier belongs to another product operation",
                                status=409,
                            ) from exc
                    else:
                        try:
                            self._register_source(created)
                        except ProductOperationIdentityConflict:
                            self._tombstone_identity_conflict(created)
                            raise ApplicationServiceError(
                                "omni.operation_identity_conflict",
                                "The operation identifier belongs to another product operation",
                                status=409,
                            ) from None
                        self._log(
                            "omni.operation.reserved",
                            operation_id,
                            "reserved",
                            {
                                "engine_id": engine_id,
                                "job_id": job_id,
                                "request_sha256": request_sha256,
                                "request_fields": sorted(str(key) for key in request),
                            },
                            durable=True,
                        )
                        return created, True
                if current.deleted:
                    raise ApplicationServiceError(
                        "omni.operation_identity_conflict",
                        "The operation identifier belongs to another product operation",
                        status=409,
                    )
            document = current.document
            expected = (
                owner_id,
                idempotency_key,
                engine_id,
                request_sha256,
                job_id,
            )
            identity_fields = [
                "owner_id",
                "idempotency_key",
                "engine_id",
                "request_sha256",
                "job_id",
            ]
            if worker_id is not None:
                expected += (worker_id, mode, streaming)
                identity_fields.extend(("worker_id", "mode", "streaming"))
            observed = tuple(document.get(name) for name in identity_fields)
            if observed != expected:
                raise ApplicationServiceError(
                    "omni.idempotency_conflict",
                    "Omni operation identity was reused with different inputs",
                    status=409,
                )
            self._require_registered(current)
            if (worker_id is not None and document.get("state") == "reserved"
                    and document.get("failure_code") == "omni.resource_wait"):
                # Only this durable no-effect outcome can retry. CAS lets one
                # exact caller claim it; ordinary/unknown attempts stay fenced.
                resumed = dict(document)
                resumed.update(failure_code=None, result=None)
                try:
                    claimed = self.store.save(
                        current.document_id, resumed, expected_revision=current.revision,
                        command_id=f"{operation_id}:resource-resume:{uuid.uuid4().hex}",
                    )
                except JobDocumentConflict:
                    return self.store.load(document_id), False
                self._log("omni.operation.resource_resumed", operation_id, "reserved",
                          {"revision": claimed.revision}, durable=True)
                return claimed, True
            self._log(
                "omni.operation.replayed",
                operation_id,
                str(document.get("state") or "unknown"),
                {"revision": current.revision, "request_sha256": request_sha256},
            )
            return current, False

    def defer_resources(self, snapshot: JobDocumentSnapshot, reason: str) -> JobDocumentSnapshot:
        """Record a proven no-effect wait; never reopen cancellation or unknown work."""
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision or current.document.get("state") != "reserved":
                raise JobDocumentConflict("Omni operation changed before resource deferral")
            document = dict(current.document)
            document.update(failure_code="omni.resource_wait", result={
                "stage": "waiting_for_resources", "reason": reason[:1024],
                "retryable": True, "generation_started": False,
            })
            updated = self.store.save(
                current.document_id, document, expected_revision=current.revision,
                command_id=f"{document['operation_id']}:resource-wait:{current.revision + 1}",
            )
        self._log("omni.operation.resource_wait", str(document["operation_id"]), "reserved",
                  {"revision": updated.revision, "reason": reason[:1024]}, durable=True)
        return updated

    def require_owned(self, operation_id: str, owner_id: str) -> JobDocumentSnapshot:
        try:
            snapshot = self.store.load(self._document_id(operation_id))
        except KeyError:
            raise ApplicationServiceError(
                "omni.operation_not_found", "Omni operation was not found", status=404
            ) from None
        if snapshot.document.get("owner_id") != owner_id:
            raise ApplicationServiceError(
                "omni.operation_not_found", "Omni operation was not found", status=404
            )
        self._require_registered(snapshot)
        return snapshot

    def transition(
        self,
        snapshot: JobDocumentSnapshot,
        state: str,
        *,
        result: Mapping[str, Any] | None = None,
        failure_code: str | None = None,
        artifact_id: str | None = None,
        artifact_ids: Sequence[str] = (),
    ) -> JobDocumentSnapshot:
        if state not in {"completed", "rejected", "cancelled", "indeterminate"}:
            raise ValueError("Omni operation transition state is unsupported")
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.revision != snapshot.revision:
                raise JobDocumentConflict("Omni operation changed before transition")
            document = dict(current.document)
            current_state = str(document.get("state"))
            if current_state in {
                "completed",
                "rejected",
                "cancelled",
            } and current_state != state:
                raise JobDocumentConflict(
                    "Omni terminal operation cannot change terminal state"
                )
            output_artifact_ids = list(document.get("artifact_ids") or [])
            additions = (() if artifact_id is None else (artifact_id,)) + tuple(
                artifact_ids
            )
            for addition in additions:
                if addition not in output_artifact_ids:
                    output_artifact_ids.append(addition)
            if len(output_artifact_ids) > 16:
                raise ValueError("Omni operation artifact count exceeds its bound")
            document.update(
                state=state,
                result=None if result is None else dict(result),
                failure_code=failure_code,
                artifact_ids=output_artifact_ids,
            )
            updated = self.store.save(
                current.document_id,
                document,
                expected_revision=current.revision,
                command_id=(
                    f"{document['operation_id']}:{state}:{current.revision + 1}"
                ),
            )
        self._log(
            "omni.operation.transitioned",
            str(document["operation_id"]),
            state,
            {
                "revision": updated.revision,
                "failure_code": failure_code,
                "artifact_ids": list(additions),
            },
            durable=True,
        )
        return updated

    def record_progress(
        self,
        snapshot: JobDocumentSnapshot,
        *,
        result: Mapping[str, Any],
        artifact_ids: Sequence[str] = (),
    ) -> JobDocumentSnapshot:
        """Persist bounded partial truth without changing the current lifecycle state."""

        try:
            encoded = json.dumps(
                dict(result),
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        except (RecursionError, TypeError, ValueError) as exc:
            raise ValueError("Omni operation progress must be finite JSON") from exc
        if len(encoded) > 512 * 1024:
            raise ValueError("Omni operation progress exceeds its byte bound")
        with self._lock:
            current = self.store.load(snapshot.document_id)
            if current.document.get("operation_id") != snapshot.document.get(
                "operation_id"
            ):
                raise JobDocumentConflict("Omni operation identity changed")
            current_state = str(current.document.get("state"))
            if current_state in {"completed", "rejected"}:
                return current
            normalized_result = json.loads(encoded)
            if current_state == "cancelled":
                # A native round may finish just after the cancellation owner
                # commits terminal truth. Retain that newly known partial
                # output, but never let its earlier progress label obscure the
                # durable cancellation.
                normalized_result["stage"] = "cancelled"
                normalized_result["cancelled"] = True
            document = dict(current.document)
            output_artifact_ids = list(document.get("artifact_ids") or [])
            for artifact_id in artifact_ids:
                if artifact_id not in output_artifact_ids:
                    output_artifact_ids.append(artifact_id)
            if len(output_artifact_ids) > MAX_GENERIC_OMNI_OUTPUT_ARTIFACTS:
                raise ValueError("Omni operation artifact count exceeds its bound")
            document.update(
                result=normalized_result,
                artifact_ids=output_artifact_ids,
            )
            updated = self.store.save(
                current.document_id,
                document,
                expected_revision=current.revision,
                command_id=(
                    f"{document['operation_id']}:progress:{current.revision + 1}"
                ),
            )
        self._log(
            "omni.operation.progressed",
            str(document["operation_id"]),
            str(document["state"]),
            {
                "revision": updated.revision,
                "artifact_ids": list(artifact_ids),
            },
            durable=True,
        )
        return updated

    def cancel_ranked_owned(
        self,
        operation_id: str,
        owner_id: str,
        *,
        failure_code: str,
    ) -> JobDocumentSnapshot:
        """Commit ranked cancellation before asking the private worker to abort."""

        with self._lock:
            current = self.require_owned(operation_id, owner_id)
            if current.document.get("mode") != "generate_ranked":
                raise JobDocumentConflict(
                    "Only an Audio Lab ranked operation uses the pre-abort fence"
                )
            if current.document.get("state") in {
                "completed",
                "rejected",
                "cancelled",
            }:
                return current
            stored_result = current.document.get("result")
            result = (
                {**dict(stored_result), "stage": "cancelled", "cancelled": True}
                if isinstance(stored_result, Mapping)
                else None
            )
            return self.transition(
                current,
                "cancelled",
                result=result,
                failure_code=failure_code,
            )

    @staticmethod
    def project(snapshot: JobDocumentSnapshot) -> dict[str, Any]:
        document = snapshot.document
        result = {
            "schema_version": OMNI_APPLICATION_OPERATION_SCHEMA_VERSION,
            "operation_id": document["operation_id"],
            "capability_id": document["capability_id"],
            "action": document["action"],
            "engine_id": document["engine_id"],
            "state": document["state"],
            "job_id": document["job_id"],
            "result": document.get("result"),
            "failure_code": document.get("failure_code"),
            "attempt": document["attempt"],
            "artifact_ids": list(document.get("artifact_ids") or []),
            "revision": snapshot.revision,
            "created_at_ns": snapshot.created_at_ns,
            "updated_at_ns": snapshot.updated_at_ns,
        }
        for field_name in ("worker_id", "mode", "streaming"):
            if field_name in document:
                result[field_name] = document[field_name]
        return result


def _minimax_request(payload: Mapping[str, Any]) -> dict[str, object]:
    request = payload.get("request")
    if not isinstance(request, Mapping):
        raise ApplicationServiceError(
            "omni.invalid_request", "request must be an object"
        )
    unexpected = sorted(set(request) - {"prompt", "lyrics", "duration_s", "seed"})
    if unexpected:
        raise ApplicationServiceError(
            "omni.invalid_request",
            "MiniMax request contains unsupported fields: " + ", ".join(unexpected),
        )
    prompt = request.get("prompt")
    lyrics = request.get("lyrics")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ApplicationServiceError(
            "omni.invalid_request", "request.prompt must be nonempty text"
        )
    if not isinstance(lyrics, str) or not lyrics.strip():
        raise ApplicationServiceError(
            "omni.invalid_request", "request.lyrics must be nonempty text"
        )
    prompt = prompt.strip()
    lyrics = lyrics.strip()
    if len(prompt) + len(lyrics) > MAX_OMNI_TEXT_CHARS:
        raise ApplicationServiceError(
            "omni.invalid_request", "combined prompt and lyrics exceed 32000 characters"
        )
    duration = request.get("duration_s", 60.0)
    if (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or not 1.0 <= float(duration) <= 360.0
    ):
        raise ApplicationServiceError(
            "omni.invalid_request", "request.duration_s must be between 1 and 360"
        )
    seed = request.get("seed", 0)
    if (
        isinstance(seed, bool)
        or not isinstance(seed, int)
        or not 0 <= seed <= 2**63 - 1
    ):
        raise ApplicationServiceError(
            "omni.invalid_request", "request.seed is outside its supported range"
        )
    return {
        "prompt": prompt,
        "lyrics": lyrics,
        "duration_s": float(duration),
        "seed": seed,
    }


# The actions handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
OMNI_GENERATE_ACTIONS = frozenset({"cancel", "dry_run", "generate", "operation", "recover", "schema", "status"})


def build_omni_generation_application_service_binding(
    runtime: OmniRuntimeProtocol | None,
    artifact_store: ProductArtifactStore,
    operation_store: DurableJobDocumentStore,
    *,
    generic_manager: OmniPrivateWorkerManager | None = None,
    operation_directory: ProductOperationProjectionDirectory | None = None,
    operation_log: OperationDebugLog | None = None,
) -> ApplicationServiceBinding:
    """Bind verified Omni generation to durable operations and AR's media CAS."""

    if not isinstance(artifact_store, ProductArtifactStore):
        raise TypeError("artifact_store must be ProductArtifactStore")
    if generic_manager is not None:
        for method_name in ("abort", "invoke", "list", "status"):
            if not callable(getattr(generic_manager, method_name, None)):
                raise TypeError(
                    "generic_manager must expose generic Omni invocation controls"
                )
    validate_generic_omni_schema_coverage()
    authority = OmniApplicationOperationAuthority(
        operation_store,
        operation_directory=operation_directory,
        operation_log=operation_log,
    )
    result_spool = OmniResultSpool(operation_store.database_path.with_suffix(".private-results.sqlite3"))
    manager_state_root = getattr(generic_manager, 'state_root', None)
    managed_result_root = (Path(manager_state_root) / 'private-results' / 'omni'
                           if manager_state_root is not None else None)
    # Generic invocations run in this process; an older reserved one cannot be live.
    service_started_ns = time.time_ns()

    def discard_generic_output(snapshot: JobDocumentSnapshot) -> None:
        document = snapshot.document
        if (document.get("engine_id") == MINIMAX_MUSIC3_ENGINE_ID
                or document.get("mode") == "generate_ranked"
                or not all(key in document for key in IDENTITY_FIELDS)):
            return
        try:
            result_spool.discard(document)
            if document.get('engine_id') in {'yue2', 'groova_music'} and managed_result_root is not None:
                from .yue2_result_files import discard
                discard(managed_result_root, str(document['worker_id']), str(document['job_id']))
        except (OSError, sqlite3.Error) as error:
            note_failure("omni.generic_result_discard_failed",
                         "A finished Omni run's private result copy could not be released; a later read will retry.",
                         component="omni_application_services", error=error,
                         code="omni.private_result_not_discarded", log=operation_log,
                         correlation={"operation_id": document.get("operation_id")})
            # Completion remains durable. A later exact read/recover retries cleanup.
            pass

    def recover_generic_output(snapshot: JobDocumentSnapshot, *, tried_file_recovery=False) -> Mapping[str, Any]:
        document = snapshot.document
        if document.get("state") == "reserved" and document.get("failure_code") == "omni.resource_wait":
            return authority.project(snapshot)
        try:
            private_result, inputs = result_spool.load(document)
        except FileNotFoundError:
            if document.get('engine_id') in {'yue2', 'groova_music'} and managed_result_root is not None and not tried_file_recovery:
                from .yue2_result_files import recover_result
                try:
                    recovered = recover_result(managed_result_root, str(document['worker_id']), str(document['job_id']))
                    inputs = result_spool.reserved_inputs(document)
                    result_spool.save(document, recovered)
                except FileNotFoundError:
                    pass
                else:
                    return recover_generic_output(snapshot, tried_file_recovery=True)
            state = document.get("state")
            if state == "reserved" and snapshot.created_at_ns < service_started_ns:
                if document.get('engine_id') in {'yue2', 'groova_music'} and managed_result_root is not None:
                    from .yue2_result_files import discard_partials
                    discard_partials(managed_result_root, str(document['worker_id']), str(document['job_id']))
                snapshot = authority.transition(
                    snapshot, "indeterminate", failure_code="omni.output_not_recoverable",
                )
                state = "indeterminate"
            if state == "indeterminate" and all(key in document for key in IDENTITY_FIELDS):
                try:
                    # Only an empty slot: no response exists to recover.
                    result_spool.discard_empty(document)
                except (OSError, sqlite3.Error):
                    pass
            raise ApplicationServiceError(
                "omni.output_not_recoverable",
                "No completed private Omni response is retained; generation was not repeated", status=409,
            ) from None
        result = import_generic_omni_result(
            artifact_store=artifact_store, private_result=private_result,
            operation_id=str(document["operation_id"]), job_id=str(document["job_id"]),
            engine_id=str(document["engine_id"]), worker_id=str(document["worker_id"]),
            mode=str(document["mode"]), input_artifact_ids=inputs,
            created_at_ns=snapshot.created_at_ns,
            managed_result_root=managed_result_root,
        )
        completed = authority.transition(snapshot, "completed", result=result,
            artifact_ids=tuple(str(item["artifact_id"]) for item in result["artifacts"]))
        discard_generic_output(completed)
        return completed_result(completed)

    def runtime_status() -> Mapping[str, object]:
        if runtime is None:
            raise ApplicationServiceError(
                "omni.runtime_unavailable",
                "The private Omni runtime is disabled",
                status=503,
            )
        status = runtime.minimax_status()
        if not isinstance(status, Mapping):
            raise TypeError("Omni runtime status must be an object")
        return status

    def require_loaded_runtime() -> OmniRuntimeProtocol:
        status = runtime_status()
        if not bool(status.get("running")) or not bool(status.get("model_loaded")):
            raise ApplicationServiceError(
                "omni.runtime_not_loaded",
                "MiniMax Music 3 is not loaded",
                status=503,
            )
        if runtime is None:
            raise ApplicationServiceError(
                "omni.runtime_unavailable",
                "The private Omni runtime is disabled",
                status=503,
            )
        return runtime

    def import_output(
        snapshot: JobDocumentSnapshot,
        runtime_result: Mapping[str, object] | None,
    ) -> Mapping[str, Any]:
        if runtime is None:
            raise ApplicationServiceError(
                "omni.runtime_unavailable",
                "The private Omni runtime is disabled",
                status=503,
            )
        operation_id = str(snapshot.document["operation_id"])
        job_id = str(snapshot.document["job_id"])
        request_sha256 = str(snapshot.document["request_sha256"])
        output = runtime.minimax_output_path(job_id, "01.wav")
        if not _wav_signature(output):
            raise ApplicationServiceError(
                "omni.output_invalid",
                "MiniMax output is not a valid RIFF/WAVE file",
                status=502,
            )
        digest = _file_sha256(output)
        artifact = artifact_store.get("sha256:" + digest)
        if artifact is None:
            artifact = artifact_store.put_file(
                output,
                media_type="audio/wav",
                producer="agent-rocko.omni.minimax_music3",
                operation_id=operation_id,
                job_id="omni:" + job_id,
                provenance={
                    "engine_id": MINIMAX_MUSIC3_ENGINE_ID,
                    "request_sha256": request_sha256,
                },
                metadata={
                    "artifact_kind": "generated_audio",
                    "technical_validation": "riff_wave_signature_passed",
                },
            )
        else:
            artifact = artifact_store.verify(artifact.artifact_id)
            if (
                not same_verified_media_type(artifact.media_type, "audio/wav")
                or artifact.size_bytes != output.stat().st_size
            ):
                raise ProductArtifactConflict(
                    "existing output content has incompatible artifact metadata"
                )
        reference = artifact_store.add_reference(
            ProductArtifactReference(
                reference_id=f"omni:{operation_id}:output",
                artifact_id=artifact.artifact_id,
                owner_kind="operation",
                owner_id=operation_id,
                purpose="omni-output",
                created_at_ns=snapshot.created_at_ns,
                retain_until_ns=None,
            )
        )
        technical: dict[str, object] = {}
        if runtime_result is not None:
            for field in ("duration_s", "elapsed_s", "sample_rate", "seed"):
                value = runtime_result.get(field)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    technical[field] = value
        public_artifact = artifact.as_dict()
        public_artifact.pop("relative_path", None)
        return {
            "operation_id": operation_id,
            "engine_id": MINIMAX_MUSIC3_ENGINE_ID,
            "job_id": job_id,
            "artifact": public_artifact,
            "artifact_reference": reference.as_dict(),
            "generation": technical,
            "private_fields_redacted": True,
            "technical_validation": {
                "valid": True,
                "media_signature": "riff_wave_passed",
                "sha256": artifact.sha256,
                "size_bytes": artifact.size_bytes,
            },
            "perceptual_review": {"status": "not_run"},
        }

    def discard_private_output(snapshot: JobDocumentSnapshot) -> None:
        # Only after durable completion: the artifact store now owns the bytes,
        # and recover() of a completed operation never reads the private file.
        discard = getattr(runtime, "minimax_discard_output", None)
        if not callable(discard) or snapshot.document.get("state") != "completed":
            return
        try:
            discard(str(snapshot.document["job_id"]))
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            note_failure("omni.minimax_output_discard_failed",
                         "A finished MiniMax run's private output folder could not be removed; the files stay on disk.",
                         component="omni_application_services", error=error,
                         code="omni.minimax_output_not_discarded", log=operation_log,
                         correlation={"operation_id": snapshot.document.get("operation_id")})
            pass

    def completed_result(snapshot: JobDocumentSnapshot) -> Mapping[str, Any]:
        result = snapshot.document.get("result")
        if not isinstance(result, Mapping):
            raise ApplicationServiceError(
                "omni.operation_corrupt", "Stored Omni result is invalid", status=500
            )
        return dict(result)

    def require_generic_manager() -> OmniPrivateWorkerManager:
        if generic_manager is None:
            raise ApplicationServiceError(
                "omni.runtime_unavailable",
                "Generic Omni private-worker invocation is disabled",
                status=503,
            )
        return generic_manager

    def generic_worker_status(engine_id: str, worker_id: str) -> Mapping[str, Any]:
        manager = require_generic_manager()
        try:
            observed = manager.status(worker_id)
        except KeyError:
            raise ApplicationServiceError(
                "omni.worker_not_found",
                "The generic Omni worker was not found",
                status=404,
            ) from None
        if not isinstance(observed, Mapping):
            raise TypeError("generic Omni worker status must be an object")
        if (
            observed.get("worker_id") != worker_id
            or observed.get("engine_id") != engine_id
        ):
            raise ApplicationServiceError(
                "omni.worker_identity_conflict",
                "The generic Omni worker identity differs from the requested engine",
                status=409,
            )
        return observed

    @staticmethod
    def generic_streaming(payload: Mapping[str, Any]) -> bool:
        value = payload.get("streaming", False)
        if not isinstance(value, bool):
            raise ApplicationServiceError(
                "omni.invalid_request", "streaming must be boolean"
            )
        return value

    @staticmethod
    def generic_timeout(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> float:
        value = payload.get("timeout_seconds", 7_200)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not 0 < float(value) <= 7_200
        ):
            raise ApplicationServiceError(
                "omni.invalid_request",
                "timeout_seconds must be within (0, 7200]",
            )
        timeout = float(value)
        if context.deadline_monotonic_ns is not None:
            remaining = (context.deadline_monotonic_ns - time.monotonic_ns()) / 1e9
            if remaining <= 0:
                raise ApplicationServiceError(
                    "omni.cancelled", "Omni request deadline expired", status=408
                )
            timeout = min(timeout, remaining)
        return max(timeout, 0.001)

    def audio_lab_ranked_state(
        worker_id: str, *, timeout_seconds: float, require_stable_audio: bool = True
    ) -> Mapping[str, Any]:
        try:
            state = require_generic_manager().audio_lab_state(
                worker_id, timeout_seconds=timeout_seconds
            )
        except (OmniPrivateWorkerConflict, OmniPrivateWorkerUnsupported) as exc:
            raise ApplicationServiceError(
                "omni.runtime_not_loaded",
                "The selected Audio Lab worker is not ready for ranked generation",
                status=503,
            ) from exc
        except Exception as exc:
            raise ApplicationServiceError(
                "omni.runtime_failed",
                "Audio Lab component state could not be verified",
                status=503,
            ) from exc
        if (
            not isinstance(state, Mapping)
            or state.get("worker_id") != worker_id
            or state.get("engine_id") != "audio_lab"
        ):
            raise ApplicationServiceError(
                "omni.worker_identity_conflict",
                "The Audio Lab component state identity differs",
                status=409,
            )
        sa = state.get("sa")
        clap = state.get("clap")
        if not isinstance(clap, Mapping) or not isinstance(clap.get("variant_id"), str) or not clap.get("variant_id"):
            raise ApplicationServiceError("omni.runtime_not_loaded", "Ranked generation requires a loaded CLAP scorer", status=503)
        if not require_stable_audio:
            return state
        if not isinstance(sa, Mapping) or not isinstance(clap, Mapping):
            raise ApplicationServiceError(
                "omni.runtime_not_loaded",
                "Ranked generation requires loaded Stable Audio and CLAP components",
                status=503,
            )
        max_duration = sa.get("max_duration_s")
        sample_rate = sa.get("sample_rate")
        samplers = sa.get("valid_samplers")
        if (
            isinstance(max_duration, bool)
            or not isinstance(max_duration, (int, float))
            or not math.isfinite(float(max_duration))
            or not 1 <= float(max_duration) <= 120
            or isinstance(sample_rate, bool)
            or not isinstance(sample_rate, int)
            or not 8_000 <= sample_rate <= 192_000
            or isinstance(samplers, (str, bytes, bytearray))
            or not isinstance(samplers, Sequence)
            or not 1 <= len(samplers) <= 32
            or any(not isinstance(item, str) or not item for item in samplers)
            or not isinstance(clap.get("variant_id"), str)
            or not clap.get("variant_id")
        ):
            raise ApplicationServiceError(
                "omni.private_protocol_failed",
                "Audio Lab component state is invalid",
                status=502,
            )
        return state

    @staticmethod
    def ranked_artifact_ids(
        candidates: Sequence[Mapping[str, Any]],
    ) -> tuple[str, ...]:
        values: list[str] = []
        for candidate in candidates:
            artifact = candidate.get("artifact")
            artifact_id = artifact.get("artifact_id") if isinstance(artifact, Mapping) else None
            if not isinstance(artifact_id, str):
                raise OmniPrivateWorkerProtocolError(
                    "Audio Lab candidate artifact identity is invalid"
                )
            if artifact_id not in values:
                values.append(artifact_id)
        return tuple(values)

    def recover_audio_lab_ranked(
        snapshot: JobDocumentSnapshot,
    ) -> JobDocumentSnapshot:
        stored = snapshot.document.get("result")
        if not isinstance(stored, Mapping):
            stored = {}
        raw_n = stored.get("n_requested")
        n_requested = raw_n if isinstance(raw_n, int) and not isinstance(raw_n, bool) and 1 <= raw_n <= 16 else 16
        requested_seed = stored.get("requested_seed")
        if not (
            requested_seed is None
            or (
                isinstance(requested_seed, int)
                and not isinstance(requested_seed, bool)
                and 0 <= requested_seed <= 2**31 - 1
            )
        ):
            requested_seed = None
        prior_by_index: dict[int, Mapping[str, Any]] = {}
        prior = stored.get("candidates")
        if isinstance(prior, Sequence) and not isinstance(
            prior, (str, bytes, bytearray)
        ) and len(prior) <= 16:
            for item in prior:
                if not isinstance(item, Mapping):
                    continue
                index = item.get("candidate_index")
                if (
                    isinstance(index, int)
                    and not isinstance(index, bool)
                    and 1 <= index <= n_requested
                    and index not in prior_by_index
                ):
                    prior_by_index[index] = item
        candidates: list[dict[str, Any]] = []
        operation_id = str(snapshot.document["operation_id"])
        for index in range(1, n_requested + 1):
            reference = artifact_store.get_reference(
                f"omni:{operation_id}:output:{index}"
            )
            if reference is None:
                continue
            if (
                reference.owner_kind != "operation"
                or reference.owner_id != operation_id
                or reference.purpose != "omni-generated_audio"
            ):
                raise ApplicationServiceError(
                    "omni.output_not_recoverable",
                    "A ranked candidate reference has conflicting ownership",
                    status=409,
                )
            manifest = artifact_store.verify(reference.artifact_id)
            if (not same_verified_media_type(manifest.media_type, "audio/wav")
                    or manifest.size_bytes > MAX_GENERIC_OMNI_OUTPUT_ARTIFACT_BYTES):
                raise ApplicationServiceError(
                    "omni.output_not_recoverable",
                    "A ranked candidate artifact has an incompatible media type",
                    status=409,
                )
            public_manifest = manifest.as_dict()
            public_manifest.pop("relative_path", None)
            seed = (
                (requested_seed + index - 1) & 0x7FFFFFFF
                if requested_seed is not None
                else None
            )
            candidate = _audio_lab_candidate_from_import(
                {
                    "artifacts": [public_manifest],
                    "artifact_references": [reference.as_dict()],
                    "artifact_technical_facts": {manifest.artifact_id: _wav_shape_metadata(
                        b"".join(artifact_store.iter_verified_range(manifest)))},
                },
                candidate_index=index,
                seed=seed,
            )
            prior_candidate = prior_by_index.get(index)
            if prior_candidate is not None:
                prior_score = prior_candidate.get("score")
                if (
                    isinstance(prior_score, (int, float))
                    and not isinstance(prior_score, bool)
                    and math.isfinite(float(prior_score))
                ):
                    candidate["score"] = float(prior_score)
                candidate["score_failed"] = bool(
                    prior_candidate.get("score_failed", False)
                )
                if requested_seed is None:
                    prior_seed = prior_candidate.get("seed")
                    if (
                        isinstance(prior_seed, int)
                        and not isinstance(prior_seed, bool)
                        and 0 <= prior_seed <= 2**31 - 1
                    ):
                        candidate["seed"] = prior_seed
            candidates.append(candidate)
        result = _audio_lab_ranked_result(
            operation_id=operation_id,
            worker_id=str(snapshot.document["worker_id"]),
            engine_id=str(snapshot.document["engine_id"]),
            score_worker_id=stored.get("score_worker_id"),
            job_id=str(snapshot.document["job_id"]),
            n_requested=n_requested,
            requested_seed=requested_seed,
            candidates=candidates,
            stage="recovered_indeterminate",
            cancelled=False,
            generation_failures=int(stored.get("generation_failure_count") or 0),
        )
        current = authority.record_progress(
            snapshot,
            result=result,
            artifact_ids=ranked_artifact_ids(candidates),
        )
        if current.document.get("state") == "reserved":
            current = authority.transition(
                current,
                "indeterminate",
                result=result,
                failure_code="omni.ranked_recovered_partial",
            )
        return current

    def handle_audio_lab_ranked(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        *,
        action: str,
        engine_id: str,
        worker_id: str,
        observed: Mapping[str, Any],
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        request = payload.get("request")
        if not isinstance(request, Mapping):
            raise ApplicationServiceError("omni.invalid_request", "request must be an object")
        try:
            ranked_request = prepare_audio_lab_ranked_request(request, engine_id)
            prepared_generation = prepare_generic_omni_invocation(
                engine_id=engine_id, mode="generate", request=ranked_request.generation_payload,
                artifact_store=artifact_store, materialize_artifacts=False,
            )
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError("omni.invalid_request", str(exc)) from None
        streaming = generic_streaming(payload)
        score_worker_id = ranked_request.score_worker_id or worker_id
        if engine_id == "ace_step":
            scorer = generic_worker_status("audio_lab", score_worker_id)
            if action == "generate" and not scorer.get("loaded"):
                raise ApplicationServiceError("omni.runtime_not_loaded", "The selected Audio Lab scorer is not loaded", status=503)
        if streaming:
            raise ApplicationServiceError(
                "omni.mode_unsupported",
                "Audio Lab ranked generation does not stream",
                status=409,
            )
        if action == "dry_run":
            _fields(
                payload,
                {
                    "action",
                    "engine_id",
                    "worker_id",
                    "mode",
                    "request",
                    "streaming",
                    "timeout_seconds",
                },
            )
            return {
                "status": "planned",
                "engine_id": engine_id,
                **({"score_worker_id": score_worker_id, "scorer_loaded": bool(scorer.get("loaded"))} if engine_id == "ace_step" else {}),
                "worker_id": worker_id,
                "mode": "generate_ranked",
                "streaming": False,
                "timeout_seconds": timeout_seconds,
                "n_requested": ranked_request.n_requested,
                "input_artifact_ids": list(prepared_generation.input_artifact_ids),
                "worker_loaded": bool(observed.get("loaded")),
                "loads_weights": False,
                "starts_process": False,
                "executes_generation": False,
                "private_base64_exposed": False,
                "weighted_runtime_qualified": False,
            }
        if action != "generate":
            raise ApplicationServiceError(
                "omni.action_unsupported", "Omni generation action is unsupported. Supported actions: " + ", ".join(sorted(OMNI_GENERATE_ACTIONS))
            )
        _fields(
            payload,
            {
                "action",
                "engine_id",
                "worker_id",
                "mode",
                "operation_id",
                "idempotency_key",
                "request",
                "streaming",
                "timeout_seconds",
            },
        )
        if not bool(observed.get("loaded")) or observed.get("state") not in {
            "loaded",
            "busy",
        }:
            raise ApplicationServiceError(
                "omni.runtime_not_loaded",
                "The selected audio generator is not loaded",
                status=503,
            )
        operation_id = _operation_id(payload)
        idempotency_key = _idempotency_key(payload)
        private_job_id = _minimax_job_id(
            operation_id=operation_id,
            owner_id=context.principal.principal_id,
            idempotency_key=idempotency_key,
        )
        candidates: list[dict[str, Any]] = []
        initial_result = _audio_lab_ranked_result(
            operation_id=operation_id,
            worker_id=worker_id,
            engine_id=engine_id,
            score_worker_id=score_worker_id if engine_id == "ace_step" else None,
            job_id=private_job_id,
            n_requested=ranked_request.n_requested,
            requested_seed=ranked_request.requested_seed,
            candidates=candidates,
            stage="reserved",
            cancelled=False,
        )
        reservation, fresh = authority.reserve(
            operation_id=operation_id,
            owner_id=context.principal.principal_id,
            idempotency_key=idempotency_key,
            engine_id=engine_id,
            request=payload,
            job_id=private_job_id,
            worker_id=worker_id,
            mode="generate_ranked",
            streaming=False,
            initial_result=initial_result,
        )
        if not fresh:
            state = str(reservation.document.get("state"))
            if state == "completed":
                return completed_result(reservation)
            if state == "rejected":
                raise ApplicationServiceError(
                    "omni.prior_request_rejected",
                    "The exact prior Omni ranked request was rejected",
                    status=409,
                )
            if state == "cancelled":
                return authority.project(reservation)
            raise ApplicationServiceError(
                "omni.indeterminate_prior_attempt",
                "The prior Omni ranked attempt will not be repeated; use recover",
                status=409,
            )

        generation_failures = 0
        current = reservation
        overall_deadline_ns = time.monotonic_ns() + max(
            1, int(timeout_seconds * 1_000_000_000)
        )

        def remaining_timeout() -> float:
            remaining = (overall_deadline_ns - time.monotonic_ns()) / 1e9
            if context.deadline_monotonic_ns is not None:
                remaining = min(
                    remaining,
                    (context.deadline_monotonic_ns - time.monotonic_ns()) / 1e9,
                )
            if remaining <= 0:
                raise ApplicationServiceError(
                    "omni.cancelled", "Omni ranked request deadline expired", status=408
                )
            return max(0.001, remaining)

        def request_ended() -> bool:
            return (
                context.cancelled()
                or context.deadline_expired()
                or time.monotonic_ns() >= overall_deadline_ns
            )

        def durable_cancelled() -> bool:
            nonlocal current
            current = authority.require_owned(
                operation_id, context.principal.principal_id
            )
            return current.document.get("state") == "cancelled"

        def persist(stage: str, *, cancelled: bool = False) -> Mapping[str, Any]:
            nonlocal current
            result = _audio_lab_ranked_result(
                operation_id=operation_id,
                worker_id=worker_id,
                engine_id=engine_id,
                score_worker_id=score_worker_id if engine_id == "ace_step" else None,
                job_id=private_job_id,
                n_requested=ranked_request.n_requested,
                requested_seed=ranked_request.requested_seed,
                candidates=candidates,
                stage=stage,
                cancelled=cancelled,
                generation_failures=generation_failures,
            )
            current = authority.record_progress(
                current,
                result=result,
                artifact_ids=ranked_artifact_ids(candidates),
            )
            return result

        def stop_indeterminate(code: str) -> None:
            nonlocal current
            result = persist("indeterminate")
            current_state = str(current.document.get("state"))
            if current_state == "cancelled":
                raise ApplicationServiceError(
                    "omni.cancelled",
                    "Audio Lab ranked request was cancelled",
                    status=409,
                )
            if current_state == "indeterminate":
                raise ApplicationServiceError(
                    "omni.runtime_failed",
                    "Audio Lab ranked private outcome is indeterminate",
                    status=503,
                )
            if current_state != "reserved":
                raise ApplicationServiceError(
                    "omni.conflict",
                    "Audio Lab ranked operation already reached terminal truth",
                    status=409,
                )
            try:
                current = authority.transition(
                    current,
                    "indeterminate",
                    result=result,
                    failure_code=code,
                )
            except JobDocumentConflict:
                current = authority.require_owned(
                    operation_id, context.principal.principal_id
                )
                raced_state = str(current.document.get("state"))
                if raced_state == "cancelled":
                    raise ApplicationServiceError(
                        "omni.cancelled",
                        "Audio Lab ranked request was cancelled",
                        status=409,
                    ) from None
                if raced_state == "indeterminate":
                    raise ApplicationServiceError(
                        "omni.runtime_failed",
                        "Audio Lab ranked private outcome is indeterminate",
                        status=503,
                    ) from None
                raise ApplicationServiceError(
                    "omni.conflict",
                    "Audio Lab ranked operation already reached terminal truth",
                    status=409,
                ) from None
            raise ApplicationServiceError(
                "omni.runtime_failed",
                "Audio Lab ranked private outcome is indeterminate",
                status=503,
            )

        if request_ended() or durable_cancelled():
            result = persist("cancelled", cancelled=True)
            if current.document.get("state") != "cancelled":
                current = authority.transition(
                    current,
                    "cancelled",
                    result=result,
                    failure_code="omni.cancelled_before_effect",
                )
            return authority.project(current)

        def execute_audio_lab_ranked_session() -> Mapping[str, Any]:
            nonlocal current, generation_failures
            try:
                component_state = audio_lab_ranked_state(
                    score_worker_id, timeout_seconds=remaining_timeout(), require_stable_audio=engine_id == "audio_lab"
                )
                sa_state = component_state["sa"]
                clap_state = component_state["clap"]
                duration = float(ranked_request.generation_payload.get("duration_s", 10.0))
                if engine_id == "audio_lab" and duration > float(sa_state["max_duration_s"]):
                    raise ApplicationServiceError(
                        "omni.invalid_request",
                        "request.duration_s exceeds the loaded Stable Audio limit",
                    )
                sampler = ranked_request.generation_payload.get("sampler")
                if engine_id == "audio_lab" and sampler is not None and sampler not in sa_state["valid_samplers"]:
                    raise ApplicationServiceError(
                        "omni.invalid_request",
                        "request.sampler is not valid for the loaded Stable Audio model",
                    )
                if (
                    ranked_request.clap_variant is not None
                    and ranked_request.clap_variant != clap_state["variant_id"]
                ):
                    raise ApplicationServiceError(
                        "omni.runtime_identity_conflict",
                        "request.clap_variant differs from the loaded scorer",
                        status=409,
                    )
            except ApplicationServiceError as exc:
                current = authority.require_owned(
                    operation_id, context.principal.principal_id
                )
                if current.document.get("state") == "reserved":
                    authority.transition(
                        current,
                        "rejected",
                        result=initial_result,
                        failure_code=exc.code,
                    )
                raise

            try:
                prepared_generation = prepare_generic_omni_invocation(
                    engine_id=engine_id, mode="generate", request=ranked_request.generation_payload,
                    artifact_store=artifact_store, materialize_artifacts=True,
                    cancel_check=lambda: request_ended() or durable_cancelled(),
                )
            except Exception:
                current = authority.require_owned(operation_id, context.principal.principal_id)
                if current.document.get("state") == "reserved":
                    authority.transition(current, "rejected", result=initial_result,
                                         failure_code="omni.input_preparation_failed")
                raise

            for index in range(ranked_request.n_requested):
                if request_ended() or durable_cancelled():
                    break
                generation_payload = dict(prepared_generation.worker_payload)
                candidate_seed = None
                if ranked_request.requested_seed is not None:
                    candidate_seed = (ranked_request.requested_seed + index) & 0x7FFFFFFF
                    generation_payload["seed"] = candidate_seed
                try:
                    round_timeout = remaining_timeout()
                except ApplicationServiceError:
                    break
                try:
                    invoked = require_generic_manager().invoke(
                        worker_id,
                        invocation_id=private_job_id,
                        mode="generate",
                        payload=generation_payload,
                        streaming=False,
                        timeout_seconds=round_timeout,
                        cancel_check=lambda: (
                            request_ended() or durable_cancelled()
                        ),
                    )
                except OmniPrivateWorkerCancelledBeforeEffect:
                    break
                except (TypeError, ValueError, OmniPrivateWorkerUnsupported) as error:
                    note_failure("omni.ranked_generation_round_failed",
                                 "One candidate round of a ranked music request failed, so there are fewer clips.",
                                 component="omni_application_services", error=error,
                                 code="omni.ranked_generation_round_failed", log=operation_log,
                                 correlation={"operation_id": operation_id, "candidate": str(index + 1)})
                    generation_failures += 1
                    persist("generate")
                    continue
                except ApplicationServiceError:
                    stop_indeterminate("omni.ranked_generate_deadline_unknown")
                except Exception:
                    stop_indeterminate("omni.ranked_generate_outcome_unknown")
                try:
                    private_result = _audio_lab_ranked_private_result(
                        invoked,
                        worker_id=worker_id,
                        invocation_id=private_job_id,
                        mode="generate",
                    )
                    private_candidate = _audio_lab_single_private_candidate(private_result)
                    if candidate_seed is None:
                        observed_seed = private_candidate.get("seed")
                        if (
                            isinstance(observed_seed, int)
                            and not isinstance(observed_seed, bool)
                            and 0 <= observed_seed <= 2**31 - 1
                        ):
                            candidate_seed = observed_seed
                    import_candidate = {
                        "audio_base64": private_candidate.get("audio_base64")
                    }
                    imported = import_generic_omni_result(
                        artifact_store=artifact_store,
                        private_result=import_candidate,
                        operation_id=operation_id,
                        job_id=private_job_id,
                        engine_id=engine_id,
                        worker_id=worker_id,
                        mode="generate_ranked",
                        input_artifact_ids=prepared_generation.input_artifact_ids,
                        created_at_ns=reservation.created_at_ns,
                        output_reference_start=index + 1,
                    )
                    candidates.append(
                        _audio_lab_candidate_from_import(
                            imported,
                            candidate_index=index + 1,
                            seed=candidate_seed,
                        )
                    )
                    persist("generate")
                except Exception:
                    stop_indeterminate("omni.ranked_output_persistence_failed")

            for candidate in candidates:
                if request_ended() or durable_cancelled():
                    break
                artifact_id = str(candidate["artifact"]["artifact_id"])
                try:
                    score_request = prepare_generic_omni_invocation(
                        engine_id="audio_lab",
                        mode="clap_score",
                        request={
                            "text": ranked_request.score_prompt,
                            "audio_artifact_id": artifact_id,
                            "sample_rate": int(candidate["technical"]["sample_rate_hz"]),
                        },
                        artifact_store=artifact_store,
                        materialize_artifacts=True,
                        cancel_check=lambda: (
                            request_ended()
                            or durable_cancelled()
                        ),
                    )
                except Exception as error:
                    note_failure("omni.ranked_score_prepare_failed",
                                 "A ranked music clip could not be prepared for scoring and was left unscored.",
                                 component="omni_application_services", error=error,
                                 code="omni.ranked_score_input_failed", log=operation_log,
                                 correlation={"operation_id": operation_id,
                                              "candidate": str(candidate.get("candidate_index"))})
                    candidate["score_failed"] = True
                    persist("score")
                    continue
                try:
                    round_timeout = remaining_timeout()
                except ApplicationServiceError:
                    break
                try:
                    invoked = require_generic_manager().invoke(
                        score_worker_id,
                        invocation_id=private_job_id,
                        mode="clap_score",
                        payload=score_request.worker_payload,
                        streaming=False,
                        timeout_seconds=round_timeout,
                        cancel_check=lambda: (
                            request_ended() or durable_cancelled()
                        ),
                    )
                except OmniPrivateWorkerCancelledBeforeEffect:
                    break
                except (TypeError, ValueError, OmniPrivateWorkerUnsupported) as error:
                    note_failure("omni.ranked_score_rejected",
                                 "The scorer rejected a ranked music clip, so it was left unscored.",
                                 component="omni_application_services", error=error,
                                 code="omni.ranked_score_rejected", log=operation_log,
                                 correlation={"operation_id": operation_id,
                                              "candidate": str(candidate.get("candidate_index"))})
                    candidate["score_failed"] = True
                    persist("score")
                    continue
                except ApplicationServiceError:
                    stop_indeterminate("omni.ranked_score_deadline_unknown")
                except Exception:
                    stop_indeterminate("omni.ranked_score_outcome_unknown")
                try:
                    private_score = _audio_lab_ranked_private_result(
                        invoked,
                        worker_id=score_worker_id,
                        invocation_id=private_job_id,
                        mode="clap_score",
                    ).get("score")
                except Exception:
                    stop_indeterminate("omni.ranked_score_protocol_unknown")
                if (
                    isinstance(private_score, bool)
                    or not isinstance(private_score, (int, float))
                    or not math.isfinite(float(private_score))
                ):
                    stop_indeterminate("omni.ranked_score_protocol_unknown")
                candidate["score"] = float(private_score)
                candidate["score_failed"] = False
                persist("score")

            cancelled = (
                request_ended()
                or durable_cancelled()
            )
            result = persist("cancelled" if cancelled else "completed", cancelled=cancelled)
            if cancelled:
                if current.document.get("state") != "cancelled":
                    current = authority.transition(
                        current,
                        "cancelled",
                        result=result,
                        failure_code="omni.cancelled_by_request",
                    )
                return authority.project(current)
            if not candidates:
                current = authority.transition(
                    current,
                    "rejected",
                    result=result,
                    failure_code="omni.ranked_no_candidates",
                )
                raise ApplicationServiceError(
                    "omni.runtime_failed",
                    "Audio Lab ranked generation produced no candidates",
                    status=503,
                )
            completed = authority.transition(
                current,
                "completed",
                result=result,
                artifact_ids=ranked_artifact_ids(candidates),
            )
            return completed_result(completed)

        manager = require_generic_manager()
        try:
            session_timeout = remaining_timeout()
        except ApplicationServiceError:
            result = persist("cancelled", cancelled=True)
            if current.document.get("state") != "cancelled":
                current = authority.transition(
                    current,
                    "cancelled",
                    result=result,
                    failure_code="omni.cancelled_before_ranked_session",
                )
            return authority.project(current)
        session_entered = False
        try:
            session = (manager.audio_lab_ranked_session(worker_id, timeout_seconds=session_timeout)
                       if engine_id == "audio_lab" else manager.cross_audio_ranked_session(
                           worker_id, score_worker_id, timeout_seconds=session_timeout))
            with session:
                session_entered = True
                if request_ended() or durable_cancelled():
                    result = persist("cancelled", cancelled=True)
                    if current.document.get("state") != "cancelled":
                        current = authority.transition(
                            current,
                            "cancelled",
                            result=result,
                            failure_code="omni.cancelled_before_ranked_effect",
                        )
                    return authority.project(current)
                return execute_audio_lab_ranked_session()
        except ApplicationServiceError:
            raise
        except (
            OmniPrivateWorkerConflict,
            OmniPrivateWorkerUnsupported,
            TypeError,
            ValueError,
        ) as exc:
            if session_entered:
                stop_indeterminate("omni.ranked_session_release_unknown")
            current = authority.require_owned(
                operation_id, context.principal.principal_id
            )
            if current.document.get("state") == "cancelled":
                return authority.project(current)
            if request_ended() and current.document.get("state") == "reserved":
                result = persist("cancelled", cancelled=True)
                if current.document.get("state") != "cancelled":
                    current = authority.transition(
                        current,
                        "cancelled",
                        result=result,
                        failure_code="omni.cancelled_waiting_for_ranked_session",
                    )
                return authority.project(current)
            if current.document.get("state") == "reserved":
                current = authority.transition(
                    current,
                    "rejected",
                    result=initial_result,
                    failure_code="omni.ranked_session_unavailable",
                )
            raise ApplicationServiceError(
                "omni.runtime_busy",
                "The Audio Lab worker could not be exclusively reserved",
                status=409,
            ) from exc

    def handle_generic(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        *,
        action: str,
        engine_id: str,
    ) -> Mapping[str, Any]:
        try:
            engine = load_omni_engine_catalog().require(engine_id)
        except KeyError:
            raise ApplicationServiceError(
                "omni.engine_not_found",
                "The requested Omni engine is unknown",
                status=404,
            ) from None
        if engine.engine_id == MINIMAX_MUSIC3_ENGINE_ID:
            raise ApplicationServiceError(
                "omni.invalid_request", "MiniMax uses its qualified generation adapter"
            )
        if action == "schema":
            _fields(payload, {"action", "engine_id", "mode", "worker_id"})
            try:
                return _generic_request_schema(engine_id, _text(payload, "mode"), generic_manager, payload.get("worker_id"))
            except OmniPrivateWorkerUnsupported as exc:
                raise ApplicationServiceError(
                    "omni.mode_unsupported", str(exc), status=409
                ) from None

        if action == "status":
            _fields(payload, {"action", "engine_id", "worker_id"})
            worker_id = _text(payload, "worker_id")
            return {
                "schema_version": 1,
                "engine_id": engine_id,
                "worker": dict(generic_worker_status(engine_id, worker_id)),
                "weighted_runtime_qualified": False,
            }

        worker_id = _text(payload, "worker_id")
        mode = _text(payload, "mode")
        streaming = generic_streaming(payload)
        timeout_seconds = generic_timeout(context, payload)
        request = payload.get("request")
        if not isinstance(request, Mapping):
            raise ApplicationServiceError(
                "omni.invalid_request", "request must be an object"
            )
        operation = engine.operation_modes
        if mode not in operation:
            raise ApplicationServiceError(
                "omni.mode_unsupported",
                "The requested Omni engine mode is unsupported",
                status=409,
            )
        observed = generic_worker_status(engine_id, worker_id)
        if engine_id in {"audio_lab", "ace_step"} and mode == "generate_ranked":
            return handle_audio_lab_ranked(
                context,
                payload,
                action=action,
                engine_id=engine_id,
                worker_id=worker_id,
                observed=observed,
                timeout_seconds=timeout_seconds,
            )
        try:
            prepared = prepare_generic_omni_invocation(
                engine_id=engine_id,
                mode=mode,
                request=request,
                artifact_store=artifact_store,
                materialize_artifacts=False,
            )
        except OmniPrivateWorkerUnsupported as exc:
            raise ApplicationServiceError(
                "omni.mode_unsupported", str(exc), status=409
            ) from None
        if engine_id == "minicpm_o" and mode == "chat" and streaming and prepared.worker_payload.get("temperature", 0.7) == 0:
            raise ApplicationServiceError(
                "omni.mode_unsupported",
                "MiniCPM streaming requires temperature > 0; disable streaming for temperature 0",
                status=409,
            )
        if action == "dry_run":
            _fields(
                payload,
                {
                    "action",
                    "engine_id",
                    "worker_id",
                    "mode",
                    "request",
                    "streaming",
                    "timeout_seconds",
                },
            )
            if engine_id == "ace_step":
                require_generic_manager().validate_mode_prerequisites(worker_id, mode=mode, timeout_seconds=min(5.0, timeout_seconds))
            return {
                "status": "planned",
                "engine_id": engine_id,
                "worker_id": worker_id,
                "mode": mode,
                "streaming": streaming,
                "timeout_seconds": timeout_seconds,
                "input_artifact_ids": list(prepared.input_artifact_ids),
                "worker_loaded": bool(observed.get("loaded")),
                "loads_weights": False,
                "starts_process": False,
                "executes_generation": False,
                "private_base64_exposed": False,
                "weighted_runtime_qualified": False,
            }
        if action != "generate":
            raise ApplicationServiceError(
                "omni.action_unsupported", "Omni generation action is unsupported. Supported actions: " + ", ".join(sorted(OMNI_GENERATE_ACTIONS))
            )
        _fields(
            payload,
            {
                "action",
                "engine_id",
                "worker_id",
                "mode",
                "operation_id",
                "idempotency_key",
                "request",
                "streaming",
                "timeout_seconds",
            },
        )
        if not bool(observed.get("loaded")) or observed.get("state") not in {
            "loaded",
            "busy",
        }:
            raise ApplicationServiceError(
                "omni.runtime_not_loaded",
                "The selected generic Omni worker is not loaded",
                status=503,
            )
        operation_id = _operation_id(payload)
        idempotency_key = _idempotency_key(payload)
        private_job_id = _minimax_job_id(
            operation_id=operation_id,
            owner_id=context.principal.principal_id,
            idempotency_key=idempotency_key,
        )
        reservation, fresh = authority.reserve(
            operation_id=operation_id,
            owner_id=context.principal.principal_id,
            idempotency_key=idempotency_key,
            engine_id=engine_id,
            request=payload,
            job_id=private_job_id,
            worker_id=worker_id,
            mode=mode,
            streaming=streaming,
        )
        if not fresh:
            state = str(reservation.document.get("state"))
            if state == "completed":
                discard_generic_output(reservation)
                return completed_result(reservation)
            if state == "rejected":
                raise ApplicationServiceError(
                    "omni.prior_request_rejected",
                    "The exact prior Omni request was rejected",
                    status=409,
                )
            if state == "cancelled":
                return authority.project(reservation)
            raise ApplicationServiceError(
                "omni.indeterminate_prior_attempt",
                "The prior Omni attempt will not be repeated",
                status=409,
            )
        if context.cancelled() or context.deadline_expired():
            authority.transition(
                reservation,
                "rejected",
                failure_code="omni.cancelled_before_effect",
            )
            raise ApplicationServiceError(
                "omni.cancelled", "Omni request ended before execution", status=409
            )
        try:
            prepared = prepare_generic_omni_invocation(
                engine_id=engine_id,
                mode=mode,
                request=request,
                artifact_store=artifact_store,
                materialize_artifacts=True,
                cancel_check=lambda: context.cancelled() or context.deadline_expired(),
            )
        except Exception:
            authority.transition(
                reservation,
                "rejected",
                failure_code="omni.input_preparation_failed",
            )
            raise
        try:
            result_spool.reserve(reservation.document, prepared.input_artifact_ids)
        except (OSError, ValueError, sqlite3.Error):
            authority.transition(reservation, "rejected", failure_code="omni.result_retention_unavailable")
            raise ApplicationServiceError("omni.result_retention_unavailable",
                "Private result retention is unavailable or full; recover or cancel unfinished operations before retrying", status=503) from None
        def retain_result(result):
            try:
                result_spool.save(reservation.document, result)
            except (TypeError, ValueError) as exc:
                current = authority.require_owned(operation_id, context.principal.principal_id)
                if current.document.get("state") == "cancelled":
                    return  # Cancel released the slot; the caller reports the cancellation.
                raise OmniPrivateWorkerProtocolError("Completed Omni result could not be retained") from exc

        try:
            invoked = require_generic_manager().invoke(
                worker_id,
                invocation_id=private_job_id,
                mode=mode,
                payload=prepared.worker_payload,
                streaming=streaming,
                timeout_seconds=timeout_seconds,
                cancel_check=lambda: context.cancelled() or context.deadline_expired(),
                result_sink=retain_result,
            )
        except OmniPrivateWorkerCancelledBeforeEffect:
            current = authority.require_owned(operation_id, context.principal.principal_id)
            if current.document.get("state") != "cancelled":
                try:
                    current = authority.transition(
                        current, "cancelled", failure_code="omni.cancelled_before_effect",
                    )
                except JobDocumentConflict:
                    current = authority.require_owned(operation_id, context.principal.principal_id)
                    if current.document.get("state") != "cancelled":
                        raise
            discard_generic_output(current)
            return authority.project(current)
        except OmniPrivateWorkerResourceDeferred as exc:
            # Free the empty spool before publishing a retryable claim. Nothing
            # after publication may delete a concurrent retry's retained output.
            result_spool.discard_empty(reservation.document)
            try:
                authority.defer_resources(reservation, str(exc))
            except JobDocumentConflict:
                current = authority.require_owned(operation_id, context.principal.principal_id)
                if current.document.get("state") == "cancelled":
                    return authority.project(current)
                raise
            raise ApplicationServiceError(
                "omni.resource_wait",
                "Waiting for system resources; no generation started. Retry the exact request when capacity is available.",
                status=503,
            ) from None
        except OmniPrivateWorkerPrerequisiteRejected as exc:
            authority.transition(
                reservation, "rejected", failure_code="omni.prerequisites_unavailable",
            )
            discard_generic_output(reservation)
            raise ApplicationServiceError(
                "omni.prerequisites_unavailable", str(exc), status=503,
            ) from None
        except (TypeError, ValueError, OmniPrivateWorkerUnsupported):
            authority.transition(
                reservation,
                "rejected",
                failure_code="omni.private_request_rejected",
            )
            discard_generic_output(reservation)
            raise
        except Exception as error:
            note_failure("omni.generic_invoke_failed",
                         "The Omni engine call failed and its outcome is unknown; it will not be repeated.",
                         component="omni_application_services", error=error,
                         code="omni.private_outcome_unknown", log=operation_log,
                         correlation={"operation_id": operation_id})
            try:
                result_spool.discard_empty(reservation.document)
            except (OSError, sqlite3.Error) as spool_error:
                note_failure("omni.result_spool_not_freed",
                             "An empty Omni result spool could not be freed, so its slot stays reserved.",
                             component="omni_application_services", error=spool_error,
                             code="omni.result_spool_not_freed", kind="resource", log=operation_log,
                             correlation={"operation_id": operation_id})
            authority.transition(
                reservation,
                "indeterminate",
                failure_code="omni.private_outcome_unknown",
            )
            raise ApplicationServiceError(
                "omni.runtime_failed",
                "Generic Omni private invocation failed",
                status=503,
            ) from None
        current = authority.require_owned(operation_id, context.principal.principal_id)
        if current.document.get("state") == "cancelled":
            discard_generic_output(current)
            return authority.project(current)
        try:
            if not isinstance(invoked, Mapping):
                raise TypeError("generic Omni invocation result must be an object")
            if (
                invoked.get("worker_id") != worker_id
                or invoked.get("invocation_id") != private_job_id
                or invoked.get("mode") != mode
                or invoked.get("streaming") is not streaming
                or not isinstance(invoked.get("result"), Mapping)
            ):
                raise OmniPrivateWorkerProtocolError(
                    "generic Omni invocation identity differs"
                )
            result = import_generic_omni_result(
                artifact_store=artifact_store,
                private_result=invoked["result"],
                managed_result_root=managed_result_root,
                operation_id=operation_id,
                job_id=private_job_id,
                engine_id=engine_id,
                worker_id=worker_id,
                mode=mode,
                input_artifact_ids=prepared.input_artifact_ids,
                created_at_ns=reservation.created_at_ns,
            )
        except Exception as error:
            note_failure("omni.generic_output_commit_failed",
                         "The finished Omni output could not be saved as a product artifact.",
                         component="omni_application_services", error=error,
                         code="omni.output_persistence_failed", log=operation_log,
                         correlation={"operation_id": operation_id})
            authority.transition(
                reservation,
                "indeterminate",
                failure_code="omni.output_persistence_failed",
            )
            raise ApplicationServiceError(
                "omni.output_persistence_failed",
                "Generic Omni output could not be committed to product artifacts",
                status=503,
            ) from None
        completed = authority.transition(
            reservation,
            "completed",
            result=result,
            artifact_ids=tuple(
                str(item["artifact_id"]) for item in result["artifacts"]
            ),
        )
        discard_generic_output(completed)
        return completed_result(completed)

    def handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload, "action")
            if not isinstance(action, str) or action not in OMNI_GENERATE_ACTIONS:
                raise ApplicationServiceError(
                    "omni.action_unsupported", "Omni generation action is unsupported. Supported actions: " + ", ".join(sorted(OMNI_GENERATE_ACTIONS))
                )
            requested_engine = payload.get("engine_id")
            if (
                action in {"schema", "status", "dry_run", "generate"}
                and isinstance(requested_engine, str)
                and requested_engine != MINIMAX_MUSIC3_ENGINE_ID
            ):
                return handle_generic(
                    context,
                    payload,
                    action=action,
                    engine_id=requested_engine,
                )
            if action == "schema":
                _fields(payload, {"action", "engine_id", "mode"})
                engine_id = _text(payload, "engine_id")
                mode = _text(payload, "mode")
                if engine_id != MINIMAX_MUSIC3_ENGINE_ID:
                    raise ApplicationServiceError(
                        "omni.engine_not_qualified",
                        "The requested Omni engine has no qualified generation binding",
                        status=409,
                    )
                if mode != "generate":
                    raise ApplicationServiceError(
                        "omni.mode_unsupported",
                        "MiniMax Music 3 supports only generate mode",
                        status=409,
                    )
                return minimax_music3_public_schema()
            if action == "status":
                _fields(payload, {"action", "engine_id"})
                engine_id = _text(payload, "engine_id")
                if engine_id != MINIMAX_MUSIC3_ENGINE_ID:
                    raise ApplicationServiceError(
                        "omni.engine_not_qualified",
                        "The requested Omni engine has no qualified generation binding",
                        status=409,
                    )
                return {"schema_version": 1, **dict(runtime_status())}
            if action == "dry_run":
                _fields(payload, {"action", "engine_id", "request"})
                engine_id = _text(payload, "engine_id")
                if engine_id != MINIMAX_MUSIC3_ENGINE_ID:
                    raise ApplicationServiceError(
                        "omni.engine_not_qualified",
                        "The requested Omni engine has no qualified generation binding",
                        status=409,
                    )
                request = _minimax_request(payload)
                status = runtime_status()
                return {
                    "status": "planned",
                    "engine_id": engine_id,
                    "request_summary": {
                        "prompt_chars": len(str(request["prompt"])),
                        "lyrics_chars": len(str(request["lyrics"])),
                        "duration_s": request["duration_s"],
                        "seed": request["seed"],
                    },
                    "runtime_ready": bool(status.get("model_loaded")),
                    "loads_weights": False,
                    "starts_process": False,
                    "executes_generation": False,
                }
            if action == "operation":
                _fields(payload, {"action", "operation_id"})
                snapshot = authority.require_owned(
                    _operation_id(payload), context.principal.principal_id
                )
                return authority.project(snapshot)
            if action == "recover":
                _fields(payload, {"action", "operation_id"})
                operation_id = _operation_id(payload)
                snapshot = authority.require_owned(
                    operation_id, context.principal.principal_id
                )
                state = str(snapshot.document.get("state"))
                if state == "completed":
                    discard_generic_output(snapshot)
                    return completed_result(snapshot)
                if state == "rejected":
                    raise ApplicationServiceError(
                        "omni.prior_request_rejected",
                        "The Omni operation was rejected before a recoverable output existed",
                        status=409,
                    )
                if (
                    snapshot.document.get("engine_id") in {"audio_lab", "ace_step"}
                    and snapshot.document.get("mode") == "generate_ranked"
                ):
                    return authority.project(recover_audio_lab_ranked(snapshot))
                if state == "cancelled":
                    discard_generic_output(snapshot)
                    return authority.project(snapshot)
                if snapshot.document.get("engine_id") != MINIMAX_MUSIC3_ENGINE_ID:
                    return recover_generic_output(snapshot)
                try:
                    result = import_output(snapshot, None)
                except FileNotFoundError:
                    if state == "reserved":
                        authority.transition(
                            snapshot,
                            "indeterminate",
                            failure_code="omni.output_not_recoverable",
                        )
                    raise ApplicationServiceError(
                        "omni.output_not_recoverable",
                        "No completed private output exists; generation was not repeated",
                        status=409,
                    ) from None
                completed = authority.transition(
                    snapshot,
                    "completed",
                    result=result,
                    artifact_id=str(result["artifact"]["artifact_id"]),
                )
                discard_private_output(completed)
                return completed_result(completed)
            if action == "cancel":
                _fields(payload, {"action", "operation_id", "engine_id"})
                engine_id = _text(payload, "engine_id")
                operation_id = _operation_id(payload)
                snapshot = authority.require_owned(
                    operation_id, context.principal.principal_id
                )
                if snapshot.document.get("engine_id") != engine_id:
                    raise ApplicationServiceError(
                        "omni.operation_identity_conflict",
                        "The Omni operation belongs to another engine",
                        status=409,
                    )
                state = str(snapshot.document.get("state"))
                if state in {"completed", "rejected", "cancelled"}:
                    discard_generic_output(snapshot)
                    return {"operation": authority.project(snapshot), "runtime": None}
                if engine_id != MINIMAX_MUSIC3_ENGINE_ID:
                    worker_id = snapshot.document.get("worker_id")
                    job_id = snapshot.document.get("job_id")
                    if not isinstance(worker_id, str) or not isinstance(job_id, str):
                        raise ApplicationServiceError(
                            "omni.operation_corrupt",
                            "The generic Omni operation lacks private invocation identity",
                            status=500,
                        )
                    if (state == "reserved"
                            and snapshot.document.get("failure_code") == "omni.resource_wait"):
                        # A durable no-effect wait has no native invocation to
                        # abort. CAS competes with retry; neither can revive it.
                        cancelled = authority.transition(
                            snapshot, "cancelled", failure_code="omni.cancelled_by_request",
                        )
                        discard_generic_output(cancelled)
                        return {"operation": authority.project(cancelled), "runtime": None}
                    ranked_cancel = snapshot.document.get("mode") == "generate_ranked"
                    if ranked_cancel:
                        snapshot = authority.cancel_ranked_owned(
                            operation_id,
                            context.principal.principal_id,
                            failure_code="omni.cancelled_by_request",
                        )
                        if snapshot.document.get("state") in {"completed", "rejected"}:
                            return {
                                "operation": authority.project(snapshot),
                                "runtime": None,
                            }
                    cancel_workers = [worker_id]
                    prior_result = snapshot.document.get("result")
                    if ranked_cancel and engine_id == "ace_step" and isinstance(prior_result, Mapping):
                        score_worker_id = prior_result.get("score_worker_id")
                        if isinstance(score_worker_id, str) and score_worker_id not in cancel_workers:
                            cancel_workers.append(score_worker_id)
                    runtime_results = []
                    cancel_errors = []
                    for selected_worker in cancel_workers:
                        try:
                            runtime_results.append(require_generic_manager().abort(selected_worker, job_id))
                        except KeyError:
                            # A prior service may have lost the worker before it
                            # returned output. Do not invent a successful abort or
                            # discard a saved result that can still be recovered.
                            if not ranked_cancel and snapshot.created_at_ns < service_started_ns:
                                if snapshot.document.get("state") == "reserved":
                                    snapshot = authority.transition(snapshot, "indeterminate",
                                        failure_code="omni.cancel_worker_unavailable")
                                result_spool.discard_empty(snapshot.document)
                            raise ApplicationServiceError(
                                "omni.cancel_worker_unavailable",
                                "The worker is no longer managed. Cancellation is unconfirmed; use Recover to inspect saved output.",
                                status=409,
                            ) from None
                        except OmniPrivateWorkerConflict as exc:
                            if not ranked_cancel:
                                raise ApplicationServiceError("omni.cancel_conflict", str(exc), status=409) from None
                            runtime_results.append({"worker_id": selected_worker, "invocation_id": job_id,
                                                    "abort_requested": False, "no_active_invocation": True})
                        except Exception as exc:
                            # Still try the second owned worker if the first is unreachable.
                            cancel_errors.append(exc)
                    if cancel_errors:
                        raise cancel_errors[0]
                    runtime_result = (runtime_results[0] if len(runtime_results) == 1 else
                                      {"workers": runtime_results, "abort_requested": any(
                                          isinstance(item, Mapping) and item.get("abort_requested") for item in runtime_results)})
                    if not isinstance(runtime_result, Mapping):
                        raise TypeError("Omni cancellation result must be an object")
                    current = authority.require_owned(
                        operation_id, context.principal.principal_id
                    )
                    if current.document.get("state") not in {
                        "completed",
                        "rejected",
                        "cancelled",
                    }:
                        current_result = current.document.get("result")
                        if (
                            current.document.get("mode") == "generate_ranked"
                            and isinstance(current_result, Mapping)
                        ):
                            current_result = {
                                **dict(current_result),
                                "stage": "cancelled",
                                "cancelled": True,
                            }
                        else:
                            current_result = None
                        current = authority.transition(
                            current,
                            "cancelled",
                            result=current_result,
                            failure_code="omni.cancelled_by_request",
                        )
                    discard_generic_output(current)
                    return {
                        "operation": authority.project(current),
                        "runtime": dict(runtime_result),
                    }
                if runtime is None:
                    raise ApplicationServiceError(
                        "omni.runtime_unavailable",
                        "The private Omni runtime is disabled",
                        status=503,
                    )
                runtime_result = runtime.minimax_cancel(
                    str(snapshot.document["job_id"])
                )
                if not isinstance(runtime_result, Mapping):
                    raise TypeError("Omni cancellation result must be an object")
                current = authority.require_owned(
                    operation_id, context.principal.principal_id
                )
                # W19.5 review P1-3: keep cancellation pending until the exact worker is confirmed stopped so a
                # failed in-flight retirement never leaves a terminal "cancelled" record over a live worker.
                if (
                    runtime_result.get("pending")
                    or (
                        runtime_result.get("unloading")
                        and not runtime_result.get("cancelled")
                    )
                    or (
                        runtime_result.get("running")
                        and not runtime_result.get("cancelled")
                        and runtime_result.get("exact_operation_active") is not False
                    )
                ):
                    return {
                        "operation": authority.project(current),
                        "runtime": dict(runtime_result),
                    }
                if current.document.get("state") not in {
                    "completed",
                    "rejected",
                    "cancelled",
                }:
                    current = authority.transition(
                        current,
                        "cancelled",
                        failure_code="omni.cancelled_by_request",
                    )
                return {
                    "operation": authority.project(current),
                    "runtime": dict(runtime_result),
                }
            if action != "generate":
                raise ApplicationServiceError(
                    "omni.action_unsupported", "Omni generation action is unsupported. Supported actions: " + ", ".join(sorted(OMNI_GENERATE_ACTIONS))
                )
            _fields(
                payload,
                {
                    "action",
                    "engine_id",
                    "operation_id",
                    "idempotency_key",
                    "request",
                },
            )
            engine_id = _text(payload, "engine_id")
            if engine_id != MINIMAX_MUSIC3_ENGINE_ID:
                raise ApplicationServiceError(
                    "omni.engine_not_qualified",
                    "The requested Omni engine has no qualified generation binding",
                    status=409,
                )
            request = _minimax_request(payload)
            operation_id = _operation_id(payload)
            idempotency_key = _idempotency_key(payload)
            private_job_id = _minimax_job_id(
                operation_id=operation_id,
                owner_id=context.principal.principal_id,
                idempotency_key=idempotency_key,
            )
            active_runtime = require_loaded_runtime()
            reservation, fresh = authority.reserve(
                operation_id=operation_id,
                owner_id=context.principal.principal_id,
                idempotency_key=idempotency_key,
                engine_id=engine_id,
                request=payload,
                job_id=private_job_id,
            )
            if not fresh:
                state = str(reservation.document.get("state"))
                if state == "completed":
                    return completed_result(reservation)
                if state == "rejected":
                    raise ApplicationServiceError(
                        "omni.prior_request_rejected",
                        "The exact prior Omni request was rejected",
                        status=409,
                    )
                if state == "cancelled":
                    return authority.project(reservation)
                raise ApplicationServiceError(
                    "omni.indeterminate_prior_attempt",
                    "The prior Omni attempt will not be repeated; use recover",
                    status=409,
                )
            if context.cancelled() or context.deadline_expired():
                authority.transition(
                    reservation,
                    "rejected",
                    failure_code="omni.cancelled_before_effect",
                )
                raise ApplicationServiceError(
                    "omni.cancelled", "Omni request ended before execution", status=409
                )
            try:
                runtime_result = active_runtime.minimax_generate(
                    {**request, "job_id": private_job_id}
                )
            except ValueError:
                authority.transition(
                    reservation,
                    "rejected",
                    failure_code="omni.private_request_rejected",
                )
                raise
            except Exception:
                authority.transition(
                    reservation,
                    "indeterminate",
                    failure_code="omni.private_outcome_unknown",
                )
                raise
            try:
                if not isinstance(runtime_result, Mapping):
                    raise TypeError("Omni runtime result must be an object")
                result = import_output(reservation, runtime_result)
            except Exception:
                authority.transition(
                    reservation,
                    "indeterminate",
                    failure_code="omni.output_persistence_failed",
                )
                raise
            completed = authority.transition(
                reservation,
                "completed",
                result=result,
                artifact_id=str(result["artifact"]["artifact_id"]),
            )
            discard_private_output(completed)
            return completed_result(completed)
        except ApplicationServiceError:
            raise
        except KeyError:
            raise ApplicationServiceError(
                "omni.operation_not_found", "Omni operation was not found", status=404
            ) from None
        except (JobDocumentConflict, ProductArtifactConflict) as exc:
            raise ApplicationServiceError(
                "omni.conflict", str(exc), status=409
            ) from None
        except (JobDocumentError, ProductArtifactError, OSError, RuntimeError) as exc:
            raise ApplicationServiceError(
                "omni.runtime_failed", str(exc), status=503
            ) from None
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError(
                "omni.invalid_request", str(exc), status=400
            ) from None
        except Exception as error:
            note_failure("omni.service_internal_failure",
                         "The Omni request failed with an unexpected internal error.",
                         component="omni_application_services", error=error, code="omni.internal_failure",
                         kind="internal", log=operation_log)
            raise ApplicationServiceError(
                "omni.internal_failure", "Omni application service failed", status=500
            ) from None

    def status() -> ApplicationCapabilityStatus:
        generic_loaded: tuple[str, ...] = ()
        if generic_manager is not None:
            try:
                generic_loaded = tuple(
                    sorted(
                        str(item["worker_id"])
                        for item in generic_manager.list()
                        if item.get("loaded") is True
                        and isinstance(item.get("worker_id"), str)
                    )
                )
            except Exception:
                generic_loaded = ()
        if runtime is None:
            running = loaded = installed = False
        else:
            try:
                observed = runtime.minimax_status()
                running = bool(observed.get("running"))
                loaded = bool(observed.get("model_loaded"))
                installed = bool(observed.get("content_installed"))
            except Exception:
                running = loaded = installed = False
        if loaded:
            return ApplicationCapabilityStatus(
                "omni.generate",
                "available",
                "loaded",
                "qualified_with_limits",
                True,
                reason="MiniMax Music 3 is loaded behind the AR operation and artifact boundary",
                instance_ids=generic_loaded,
                partial=bool(generic_loaded),
            )
        if generic_loaded:
            return ApplicationCapabilityStatus(
                "omni.generate",
                "degraded",
                "loaded",
                "unqualified",
                True,
                reason=(
                    "Transferred generic Omni workers accept typed artifact-mediated "
                    "requests, but representative weighted qualification remains pending"
                ),
                instance_ids=generic_loaded,
                partial=True,
            )
        return ApplicationCapabilityStatus(
            "omni.generate",
            "degraded",
            "ready" if running else ("installed" if installed else "not_installed"),
            "qualified_with_limits",
            True,
            reason="No generation worker is loaded. Schemas, saved operations and retained-result recovery remain available.",
            partial=True,
        )

    return ApplicationServiceBinding("omni.generate", handle, status, actions=OMNI_GENERATE_ACTIONS)


__all__ = [
    "MAX_OMNI_TEXT_CHARS",
    "MINIMAX_MUSIC3_ENGINE_ID",
    "OMNI_APPLICATION_OPERATION_PROFILE",
    "OMNI_APPLICATION_OPERATION_SCHEMA",
    "OMNI_APPLICATION_OPERATION_SCHEMA_VERSION",
    "OmniApplicationOperationAuthority",
    "OmniDeviceProvider",
    "OmniMemoryProvider",
    "OmniRuntimeProtocol",
    "build_omni_generation_application_service_binding",
    "build_omni_management_application_service_binding",
    "minimax_music3_public_schema",
]
