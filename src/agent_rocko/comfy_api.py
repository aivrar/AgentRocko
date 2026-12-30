"""Bounded, typed access to one private ComfyUI instance.

The public Agent Rocko API never forwards arbitrary ComfyUI paths.  This
module owns the small reviewed subset needed by headless workflows and keeps
the upstream listener loopback-only.
"""

from __future__ import annotations

from .comfy_input_media import COMFY_INPUT_NODES

import hashlib
import http.client
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from contextlib import contextmanager
from typing import Any
from typing import BinaryIO

from .operation_debug_log import OperationDebugLog
from .model_http_control import HTTPExecutionControl


COMFY_WORKFLOW_SCHEMA_VERSION = 1
MAX_COMFY_WORKFLOW_BYTES = 8 * 1024 * 1024
MAX_COMFY_WORKFLOW_NODES = 4096
MAX_COMFY_JSON_DEPTH = 64
MAX_COMFY_JSON_ITEMS = 250_000
MAX_COMFY_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_COMFY_OBSERVATION_BYTES = 8 * 1024 * 1024
# Upstream mutation routes reply with an empty body; bound anything else.
MAX_COMFY_ACK_BYTES = 64 * 1024
MAX_COMFY_IN_MEMORY_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_COMFY_ARTIFACT_BYTES = 8 * 1024 * 1024 * 1024
MAX_COMFY_DISCOVERY_ITEMS = 50_000
MAX_COMFY_NODE_SEARCH_LIMIT = 200
MAX_COMFY_NODE_SEARCH_QUERY_CHARS = 160
MAX_COMFY_NODE_SCHEMA_BYTES = 256 * 1024
MAX_COMFY_NODE_SEARCH_RESULT_BYTES = (4 * 1024 * 1024) - (64 * 1024)
MAX_COMFY_MODEL_REQUIREMENTS = MAX_COMFY_WORKFLOW_NODES
MAX_COMFY_REQUIREMENT_MATCH_NAMES = 8

_INSTANCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_NODE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_CLASS_TYPE = re.compile(r"^[^\x00-\x1f\x7f]{1,256}$")
_PROMPT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")
_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_MODEL_INPUT_NAMES = frozenset(
    {
        "ckpt_name",
        "clip_name",
        "control_net_name",
        "controlnet_name",
        "diffusion_model",
        "lora_name",
        "model_name",
        "style_model_name",
        "unet_name",
        "upscale_model",
        "vae_name",
    }
)
_MODEL_REQUIREMENT_CATEGORIES = {
    "ckpt_name": "checkpoints",
    "checkpoint_name": "checkpoints",
    "unet_name": "diffusion_models",
    "diffusion_model_name": "diffusion_models",
    "vae_name": "vae",
    "clip_name": "text_encoders",
    "text_encoder": "text_encoders",
    "text_encoder_name": "text_encoders",
    "lora_name": "loras",
    "control_net_name": "controlnet",
    "controlnet_name": "controlnet",
    "style_model_name": "style_models",
    "gligen_name": "gligen",
    "hypernetwork_name": "hypernetworks",
    "upscale_model_name": "upscale_models",
    "audio_encoder_name": "audio_encoders",
    "projection": "clip_projections",
    "bg_removal_name": "background_removal",
    "detector_variant": "detection",
}
_MODEL_WEIGHT_EXTENSIONS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf")
_MEDIA_TYPES = {
    "image/png": "image",
    "image/jpeg": "image",
    "image/webp": "image",
    "image/gif": "image",
    "audio/wav": "audio",
    "audio/x-wav": "audio",
    "audio/flac": "audio",
    "audio/mpeg": "audio",
    "audio/ogg": "audio",
    "video/mp4": "video",
    "video/webm": "video",
    "application/octet-stream": "binary",
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Private worker calls carry a token: never through a proxy, never redirected.
_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


class ComfyApiError(RuntimeError):
    """Base error for private ComfyUI transport and contract failures."""


class ComfyApiRequestError(ComfyApiError):
    """A bounded upstream request failed."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class ComfyWorkflowValidationError(ComfyApiError, ValueError):
    """A supplied graph is not a bounded Comfy API workflow."""


@dataclass(frozen=True)
class ComfyInputArtifactBinding:
    """One immutable AR artifact selector for a qualified Comfy input."""

    artifact_id: str
    node_id: str
    input_name: str

    def __post_init__(self) -> None:
        if not isinstance(self.artifact_id, str) or _ARTIFACT_ID.fullmatch(
            self.artifact_id
        ) is None:
            raise ValueError("Comfy input artifact_id must be a SHA-256 artifact ID")
        if not isinstance(self.node_id, str) or _NODE_ID.fullmatch(self.node_id) is None:
            raise ValueError("Comfy input node_id is invalid")
        if self.input_name not in {"image", "audio", "file"}:
            raise ValueError("Comfy input_name must be image, audio or file")

    def as_dict(self) -> dict[str, str]:
        return {
            "artifact_id": self.artifact_id,
            "node_id": self.node_id,
            "input_name": self.input_name,
        }


@dataclass(frozen=True)
class ComfyPrivateInstance:
    """One AR-owned, loopback-only ComfyUI process endpoint."""

    instance_id: str
    worker_id: str
    host: str
    port: int
    generation: int
    dedicated: bool = True

    def __post_init__(self) -> None:
        for field in ("instance_id", "worker_id"):
            value = getattr(self, field)
            if not isinstance(value, str) or _INSTANCE_ID.fullmatch(value) is None:
                raise ValueError(f"{field} is invalid")
        if self.host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("ComfyUI instance host must be loopback")
        if isinstance(self.port, bool) or not isinstance(self.port, int):
            raise TypeError("ComfyUI instance port must be an integer")
        if not 1 <= self.port <= 65535 or self.port == int(os.environ.get("AR_PORT", "10190")):
            raise ValueError("ComfyUI instance port must be private")
        if isinstance(self.generation, bool) or not isinstance(self.generation, int):
            raise TypeError("ComfyUI instance generation must be an integer")
        if self.generation < 1:
            raise ValueError("ComfyUI instance generation must be positive")
        if not isinstance(self.dedicated, bool):
            raise TypeError("dedicated must be boolean")

    @property
    def endpoint(self) -> str:
        host = "[::1]" if self.host == "::1" else self.host
        return f"http://{host}:{self.port}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "worker_id": self.worker_id,
            "host": self.host,
            "port": self.port,
            "generation": self.generation,
            "dedicated": self.dedicated,
        }


@dataclass(frozen=True)
class ComfyWorkflowAnalysis:
    """Weight-free structural and optional live-catalog analysis."""

    schema_version: int
    workflow_sha256: str
    size_bytes: int
    node_count: int
    class_types: tuple[str, ...]
    model_references: tuple[str, ...]
    missing_node_types: tuple[str, ...]
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]
    live_catalog_used: bool

    @property
    def valid(self) -> bool:
        return not self.blockers

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "workflow_sha256": self.workflow_sha256,
            "size_bytes": self.size_bytes,
            "node_count": self.node_count,
            "class_types": list(self.class_types),
            "model_references": list(self.model_references),
            "missing_node_types": list(self.missing_node_types),
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
            "live_catalog_used": self.live_catalog_used,
            "valid": self.valid,
        }


@dataclass(frozen=True)
class ComfyOutputDescriptor:
    """One path-safe output reference returned by Comfy history."""

    filename: str
    subfolder: str
    storage_type: str
    node_id: str
    output_kind: str

    def __post_init__(self) -> None:
        _safe_filename(self.filename)
        _safe_subfolder(self.subfolder)
        if self.storage_type not in {"output", "temp", "input"}:
            raise ValueError("Comfy output storage type is unsupported")
        if not isinstance(self.node_id, str) or _NODE_ID.fullmatch(self.node_id) is None:
            raise ValueError("Comfy output node_id is invalid")
        if self.output_kind not in {"image", "audio", "video", "binary"}:
            raise ValueError("Comfy output kind is unsupported")

    def query(self) -> str:
        return urllib.parse.urlencode(
            {
                "filename": self.filename,
                "subfolder": self.subfolder,
                "type": self.storage_type,
            }
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "filename": self.filename,
            "subfolder": self.subfolder,
            "storage_type": self.storage_type,
            "node_id": self.node_id,
            "output_kind": self.output_kind,
        }


@dataclass(frozen=True)
class ComfyArtifactBytes:
    descriptor: ComfyOutputDescriptor
    content: bytes
    media_type: str

    def __post_init__(self) -> None:
        if not isinstance(self.descriptor, ComfyOutputDescriptor):
            raise TypeError("descriptor must be ComfyOutputDescriptor")
        if not isinstance(self.content, bytes) or not self.content:
            raise ValueError("Comfy artifact content must be non-empty bytes")
        if self.media_type not in _MEDIA_TYPES:
            raise ValueError("Comfy artifact media type is unsupported")
        _verify_media_signature(self.content, self.media_type)


@dataclass(frozen=True)
class ComfyArtifactStreamReceipt:
    descriptor: ComfyOutputDescriptor
    media_type: str
    size_bytes: int
    sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.descriptor, ComfyOutputDescriptor):
            raise TypeError("descriptor must be ComfyOutputDescriptor")
        if self.media_type not in _MEDIA_TYPES:
            raise ValueError("Comfy artifact media type is unsupported")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int):
            raise TypeError("Comfy artifact size must be an integer")
        if self.size_bytes < 1:
            raise ValueError("Comfy artifact size must be positive")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("Comfy artifact sha256 is invalid")


def _finite_json_bytes(value: Any, *, maximum: int) -> bytes:
    def plain(current: Any) -> Any:
        if isinstance(current, Mapping):
            return {str(key): plain(item) for key, item in current.items()}
        if isinstance(current, Sequence) and not isinstance(
            current, (str, bytes, bytearray)
        ):
            return [plain(item) for item in current]
        return current

    try:
        payload = json.dumps(
            plain(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ComfyWorkflowValidationError("workflow must be finite JSON") from exc
    if not payload or len(payload) > maximum:
        raise ComfyWorkflowValidationError("workflow exceeds its byte limit")
    return payload


def _validate_json_shape(value: Any) -> None:
    pending: list[tuple[Any, int]] = [(value, 0)]
    items = 0
    while pending:
        current, depth = pending.pop()
        if depth > MAX_COMFY_JSON_DEPTH:
            raise ComfyWorkflowValidationError("workflow exceeds its depth limit")
        items += 1
        if items > MAX_COMFY_JSON_ITEMS:
            raise ComfyWorkflowValidationError("workflow exceeds its item limit")
        if current is None or isinstance(current, (str, bool, int)):
            continue
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ComfyWorkflowValidationError("workflow contains non-finite numbers")
            continue
        if isinstance(current, Mapping):
            if any(not isinstance(key, str) for key in current):
                raise ComfyWorkflowValidationError("workflow object keys must be text")
            pending.extend((item, depth + 1) for item in current.values())
            continue
        if isinstance(current, Sequence) and not isinstance(
            current, (str, bytes, bytearray)
        ):
            pending.extend((item, depth + 1) for item in current)
            continue
        raise ComfyWorkflowValidationError("workflow contains a non-JSON value")


def _node_catalog_text(value: Any, field: str, *, default: str, maximum: int) -> str:
    if value is None or value == "":
        value = default
    if (
        not isinstance(value, str)
        or len(value) > maximum
        or any(ord(character) < 32 and character not in "\t\n\r" for character in value)
    ):
        raise ComfyApiRequestError(f"Comfy node catalog {field} is invalid")
    return value


def _node_catalog_strings(value: Any, field: str, *, maximum: int) -> list[str]:
    if value is None:
        return []
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes, bytearray))
        or len(value) > maximum
    ):
        raise ComfyApiRequestError(f"Comfy node catalog {field} is invalid")
    return [
        _node_catalog_text(item, field, default="", maximum=256) for item in value
    ]


def _bounded_node_schema(value: Any) -> Any:
    try:
        _validate_json_shape(value)
        encoded = _finite_json_bytes(value, maximum=MAX_COMFY_NODE_SCHEMA_BYTES)
        projected = json.loads(encoded.decode("utf-8"))
    except (ComfyWorkflowValidationError, UnicodeError, json.JSONDecodeError) as exc:
        raise ComfyApiRequestError("Comfy node schema exceeds its bound") from exc

    pending = [projected]
    unix_roots = (
        "/Users/",
        "/Volumes/",
        "/app/",
        "/config/",
        "/data/",
        "/etc/",
        "/home/",
        "/media/",
        "/mnt/",
        "/models/",
        "/opt/",
        "/private/",
        "/root/",
        "/run/",
        "/srv/",
        "/tmp/",
        "/usr/",
        "/var/",
        "/workspace/",
    )
    while pending:
        current = pending.pop()
        if isinstance(current, str):
            normalized = current.strip()
            lowered = normalized.casefold()
            if (
                re.match(r"^[A-Za-z]:[\\/]", normalized)
                or normalized.startswith(("\\\\", "//"))
                or lowered.startswith("file:")
                or any(
                    normalized == root[:-1] or normalized.startswith(root)
                    for root in unix_roots
                )
            ):
                raise ComfyApiRequestError(
                    "Comfy node schema contains a private absolute path"
                )
        elif isinstance(current, Mapping):
            pending.extend(current.values())
        elif isinstance(current, Sequence) and not isinstance(
            current, (str, bytes, bytearray)
        ):
            pending.extend(current)
    return projected


def search_comfy_node_catalog(
    inventory: Mapping[str, Any],
    *,
    query: str,
    exact: bool = False,
    include_schema: bool = False,
    limit: int = 50,
) -> Mapping[str, Any]:
    """Return a deterministic, bounded projection of one live node inventory."""

    if not isinstance(inventory, Mapping) or len(inventory) > MAX_COMFY_DISCOVERY_ITEMS:
        raise ComfyApiRequestError("Comfy node catalog is invalid or exceeds its bound")
    if not isinstance(query, str):
        raise TypeError("query must be text")
    if len(query) > MAX_COMFY_NODE_SEARCH_QUERY_CHARS:
        raise ValueError("query exceeds its character bound")
    normalized_query = query.strip()
    if not normalized_query:
        raise ValueError("query must contain non-whitespace text")
    if not isinstance(exact, bool) or not isinstance(include_schema, bool):
        raise TypeError("exact and include_schema must be boolean")
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_COMFY_NODE_SEARCH_LIMIT
    ):
        raise ValueError("limit is outside its allowed range")

    needle = normalized_query.casefold()
    matches: list[tuple[str, str, Mapping[str, Any], Mapping[str, Any]]] = []
    for class_type_value, raw_info in inventory.items():
        class_type = _node_catalog_text(
            class_type_value, "class_type", default="", maximum=256
        )
        if _CLASS_TYPE.fullmatch(class_type) is None or not isinstance(raw_info, Mapping):
            raise ComfyApiRequestError("Comfy node catalog entry is invalid")
        display_name = _node_catalog_text(
            raw_info.get("display_name"),
            "display_name",
            default=class_type,
            maximum=512,
        )
        category = _node_catalog_text(
            raw_info.get("category"), "category", default="", maximum=512
        )
        raw_description = raw_info.get("description")
        if raw_description is not None and not isinstance(raw_description, str):
            raise ComfyApiRequestError("Comfy node catalog description is invalid")
        description = _node_catalog_text(
            (raw_description or "")[:1000],
            "description",
            default="",
            maximum=1000,
        )
        aliases = _node_catalog_strings(
            raw_info.get("search_aliases"), "search_aliases", maximum=128
        )
        search_values = (class_type, display_name, category, description, *aliases)
        matched = (
            needle in {class_type.casefold(), display_name.casefold()}
            if exact
            else any(needle in value.casefold() for value in search_values)
        )
        if matched:
            matches.append(
                (
                    class_type.casefold(),
                    class_type,
                    raw_info,
                    {
                        "display_name": display_name,
                        "category": category,
                        "description": description,
                        "search_aliases": aliases,
                    },
                )
            )

    matches.sort(key=lambda item: (item[0], item[1]))
    schema_included = include_schema or exact
    rows: list[Mapping[str, Any]] = []
    used_bytes = 2048
    for _folded_class, class_type, info, searchable in matches:
        input_info = info.get("input")
        if input_info is None:
            input_info = {}
        if not isinstance(input_info, Mapping):
            raise ComfyApiRequestError("Comfy node catalog input is invalid")
        input_names: dict[str, list[str]] = {}
        for group in ("required", "optional", "hidden"):
            group_value = input_info.get(group)
            if group_value is None:
                continue
            if not isinstance(group_value, Mapping):
                raise ComfyApiRequestError("Comfy node catalog input group is invalid")
            input_names[group] = sorted(
                _node_catalog_strings(
                    tuple(group_value), group, maximum=MAX_COMFY_WORKFLOW_NODES
                ),
                key=lambda value: (value.casefold(), value),
            )
        output_node = info.get("output_node", False)
        if not isinstance(output_node, bool):
            raise ComfyApiRequestError("Comfy node catalog output_node is invalid")
        row: dict[str, Any] = {
            "class_type": class_type,
            **searchable,
            "output_node": output_node,
            "input_names": input_names,
            "output_types": _node_catalog_strings(
                info.get("output"), "output", maximum=MAX_COMFY_WORKFLOW_NODES
            ),
            "output_names": _node_catalog_strings(
                info.get("output_name"),
                "output_name",
                maximum=MAX_COMFY_WORKFLOW_NODES,
            ),
        }
        if schema_included:
            row["input_schema"] = _bounded_node_schema(
                {
                    group: input_info[group]
                    for group in ("required", "optional")
                    if group in input_info
                }
            )
            output_is_list = info.get("output_is_list")
            if output_is_list is None:
                output_is_list = []
            if (
                not isinstance(output_is_list, Sequence)
                or isinstance(output_is_list, (str, bytes, bytearray))
                or any(not isinstance(value, bool) for value in output_is_list)
            ):
                raise ComfyApiRequestError(
                    "Comfy node catalog output_is_list is invalid"
                )
            input_is_list = info.get("input_is_list")
            if input_is_list is None:
                input_is_list = {}
            if not isinstance(input_is_list, Mapping) or any(
                not isinstance(key, str) or not isinstance(value, bool)
                for key, value in input_is_list.items()
            ):
                raise ComfyApiRequestError(
                    "Comfy node catalog input_is_list is invalid"
                )
            row["output_is_list"] = _bounded_node_schema(output_is_list)
            row["input_is_list"] = _bounded_node_schema(input_is_list)
        try:
            row_bytes = len(
                _finite_json_bytes(
                    row, maximum=MAX_COMFY_NODE_SCHEMA_BYTES + (64 * 1024)
                )
            )
        except ComfyWorkflowValidationError as exc:
            raise ComfyApiRequestError("Comfy node projection exceeds its bound") from exc
        if used_bytes + row_bytes + 1 > MAX_COMFY_NODE_SEARCH_RESULT_BYTES:
            break
        rows.append(row)
        used_bytes += row_bytes + 1
        if len(rows) >= limit:
            break

    result = {
        "query": normalized_query,
        "exact": exact,
        "schema_included": schema_included,
        "catalog_node_count": len(inventory),
        "matched_total": len(matches),
        "returned": len(rows),
        "limit": limit,
        "has_more": len(rows) < len(matches),
        "nodes": rows,
    }
    try:
        _finite_json_bytes(result, maximum=MAX_COMFY_NODE_SEARCH_RESULT_BYTES)
    except ComfyWorkflowValidationError as exc:
        raise ComfyApiRequestError("Comfy node search result exceeds its bound") from exc
    return result


def _safe_model_reference(value: str) -> str:
    try:
        return normalize_comfy_model_reference(value)
    except (TypeError, ValueError) as exc:
        raise ComfyWorkflowValidationError("workflow model reference is unsafe") from exc


def normalize_comfy_model_reference(value: Any) -> str:
    """Normalize one bounded relative Comfy model or folder reference."""

    if not isinstance(value, str):
        raise TypeError("Comfy model reference must be text")
    normalized = value.replace("\\", "/").strip()
    if (
        not normalized
        or normalized.startswith("/")
        or ":" in normalized.split("/", 1)[0]
        or any(part in {"", ".", ".."} for part in normalized.split("/"))
        or len(normalized.encode("utf-8")) > 1024
        or any(ord(character) < 32 or ord(character) == 127 for character in normalized)
    ):
        raise ValueError("Comfy model reference is unsafe")
    return normalized


def search_comfy_model_catalog(
    inventory: Any,
    *,
    folder: str,
    query: str = "",
    limit: int = 100,
) -> Mapping[str, Any]:
    """Search one live Comfy model folder without loading or qualifying weights."""

    normalized_folder = normalize_comfy_model_reference(folder)
    if folder != folder.strip():
        raise ValueError("folder must be an exact relative model reference")
    if (
        not isinstance(inventory, Sequence)
        or isinstance(inventory, (str, bytes, bytearray))
        or len(inventory) > MAX_COMFY_DISCOVERY_ITEMS
    ):
        raise ComfyApiRequestError("Comfy model catalog is invalid or exceeds its bound")
    if not isinstance(query, str):
        raise TypeError("query must be text")
    if (
        len(query) > MAX_COMFY_NODE_SEARCH_QUERY_CHARS
        or any(ord(character) < 32 or ord(character) == 127 for character in query)
    ):
        raise ValueError("query exceeds its bound")
    normalized_query = query.strip()
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_COMFY_NODE_SEARCH_LIMIT
    ):
        raise ValueError("limit is outside its allowed range")

    names: set[str] = set()
    for raw_name in inventory:
        if not isinstance(raw_name, str) or raw_name != raw_name.strip():
            raise ComfyApiRequestError("Comfy model catalog contains an invalid name")
        try:
            name = normalize_comfy_model_reference(raw_name)
        except (TypeError, ValueError) as exc:
            raise ComfyApiRequestError(
                "Comfy model catalog contains an unsafe name"
            ) from exc
        if name in names:
            raise ComfyApiRequestError("Comfy model catalog contains duplicate names")
        names.add(name)

    ordered = sorted(names, key=lambda value: (value.casefold(), value))
    needle = normalized_query.casefold()
    matched = [
        name
        for name in ordered
        if not needle or needle in f"{normalized_folder} {name}".casefold()
    ]
    selected = matched[:limit]
    result = {
        "folder": normalized_folder,
        "query": normalized_query,
        "catalog_model_count": len(ordered),
        "matched_total": len(matched),
        "returned": len(selected),
        "limit": limit,
        "has_more": len(selected) < len(matched),
        "models": [{"name": name} for name in selected],
    }
    try:
        _finite_json_bytes(result, maximum=MAX_COMFY_NODE_SEARCH_RESULT_BYTES)
    except ComfyWorkflowValidationError as exc:
        raise ComfyApiRequestError("Comfy model search result exceeds its bound") from exc
    return result


def _normalized_model_input_name(value: str) -> str:
    normalized = value.strip().casefold()
    normalized = re.sub(r"_(\d+)$", "", normalized)
    return re.sub(r"(?<=name)\d+$", "", normalized)


def _model_requirement_category(input_name: str, class_type: str) -> str | None:
    """Apply only the donor's fixed input and class-sensitive category rules."""

    normalized = _normalized_model_input_name(input_name)
    normalized_class = class_type.casefold()
    if "clipvision" in normalized_class or "clip_vision" in normalized_class:
        return "clip_vision"
    if normalized == "upscale_model_name" and (
        "latent" in normalized_class or "spatialrefine" in normalized_class
    ):
        return "latent_upscale_models"
    if normalized == "duration_head_name":
        return "model_patches"
    category = _MODEL_REQUIREMENT_CATEGORIES.get(normalized)
    if category is not None:
        return category
    if normalized == "model_name":
        if "latentupscale" in normalized_class or "latent_upscale" in normalized_class:
            return "latent_upscale_models"
        if "upscale" in normalized_class:
            return "upscale_models"
        if "frame" in normalized_class and "interpolation" in normalized_class:
            return "frame_interpolation"
    if normalized == "name":
        if "control" in normalized_class:
            return "controlnet"
        if "patch" in normalized_class:
            return "model_patches"
    return None


def _looks_like_model_weight(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    normalized = value.strip()
    if not normalized or normalized.casefold() in {"none", "default"}:
        return False
    folded = normalized.casefold()
    return any(folded.endswith(extension) for extension in _MODEL_WEIGHT_EXTENSIONS)


def _live_model_catalog_index(
    categories: Sequence[str],
    live_model_catalogs: Mapping[str, Any],
) -> Mapping[str, Mapping[str, tuple[int, tuple[str, ...]]]]:
    if set(live_model_catalogs) != set(categories):
        raise ComfyApiRequestError("Comfy live model catalogs differ from requirements")
    indexed: dict[str, dict[str, tuple[int, tuple[str, ...]]]] = {}
    for category in categories:
        inventory = live_model_catalogs[category]
        if (
            not isinstance(inventory, Sequence)
            or isinstance(inventory, (str, bytes, bytearray))
            or len(inventory) > MAX_COMFY_DISCOVERY_ITEMS
        ):
            raise ComfyApiRequestError(
                "Comfy live model catalog is invalid or exceeds its bound"
            )
        exact_names: set[str] = set()
        counts: dict[str, int] = {}
        displays: dict[str, list[str]] = {}
        for raw_name in inventory:
            if not isinstance(raw_name, str) or raw_name != raw_name.strip():
                raise ComfyApiRequestError("Comfy live model catalog contains invalid data")
            try:
                name = normalize_comfy_model_reference(raw_name)
            except (TypeError, ValueError) as exc:
                raise ComfyApiRequestError(
                    "Comfy live model catalog contains an unsafe name"
                ) from exc
            if name in exact_names:
                continue
            exact_names.add(name)
            key = name.casefold()
            counts[key] = counts.get(key, 0) + 1
            matches = displays.setdefault(key, [])
            if len(matches) < MAX_COMFY_REQUIREMENT_MATCH_NAMES:
                matches.append(name)
        indexed[category] = {
            key: (
                counts[key],
                tuple(sorted(displays[key], key=lambda item: (item.casefold(), item))),
            )
            for key in counts
        }
    return indexed


def _project_comfy_model_requirements(
    workflow: Mapping[str, Any],
    *,
    live_model_catalogs: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    """Project fixed, model-free requirements from an already-validated API graph."""

    if not isinstance(workflow, Mapping) or not workflow:
        raise ComfyWorkflowValidationError("workflow must be a non-empty JSON object")
    requirements: list[dict[str, Any]] = []
    unclassified: list[dict[str, str]] = []
    for node_id, node in workflow.items():
        if not isinstance(node_id, str) or _NODE_ID.fullmatch(node_id) is None:
            raise ComfyWorkflowValidationError("workflow node ID is invalid")
        if not isinstance(node, Mapping):
            raise ComfyWorkflowValidationError("workflow node must be an object")
        class_type = node.get("class_type")
        inputs = node.get("inputs")
        if not isinstance(class_type, str) or _CLASS_TYPE.fullmatch(class_type) is None:
            raise ComfyWorkflowValidationError("workflow node class_type is invalid")
        if not isinstance(inputs, Mapping):
            raise ComfyWorkflowValidationError("workflow node inputs must be an object")
        for input_name, raw_value in inputs.items():
            if not _looks_like_model_weight(raw_value):
                continue
            if (
                not isinstance(input_name, str)
                or not input_name
                or len(input_name.encode("utf-8")) > 256
                or any(ord(character) < 32 or ord(character) == 127 for character in input_name)
            ):
                raise ComfyWorkflowValidationError(
                    "workflow model input name is invalid or exceeds its bound"
                )
            name = _safe_model_reference(raw_value)
            category = _model_requirement_category(input_name, class_type)
            base = {
                "name": name,
                "node_id": node_id,
                "class_type": class_type,
                "input_name": input_name,
            }
            if category is None:
                unclassified.append(base)
            else:
                requirements.append({"category": category, **base})
            if len(requirements) + len(unclassified) > MAX_COMFY_MODEL_REQUIREMENTS:
                raise ComfyWorkflowValidationError(
                    "workflow model requirements exceed their item bound"
                )

    requirements.sort(
        key=lambda item: (
            item["category"],
            item["name"].casefold(),
            item["name"],
            item["node_id"],
            item["input_name"],
        )
    )
    unclassified.sort(
        key=lambda item: (
            item["name"].casefold(),
            item["name"],
            item["node_id"],
            item["input_name"],
        )
    )
    categories = tuple(sorted({item["category"] for item in requirements}))
    catalog_index = (
        None
        if live_model_catalogs is None
        else _live_model_catalog_index(categories, live_model_catalogs)
    )
    missing = False
    ambiguous = False
    projected_requirements: list[dict[str, Any]] = []
    for item in requirements:
        match_count = 0
        matched_names: tuple[str, ...] = ()
        availability = "unverified"
        if catalog_index is not None:
            match_count, matched_names = catalog_index[item["category"]].get(
                item["name"].casefold(), (0, ())
            )
            if match_count == 0:
                availability = "missing"
                missing = True
            elif match_count == 1:
                # Comfy runs on a case-sensitive filesystem. A similar name is
                # useful guidance, but cannot make the literal graph runnable.
                availability = "available" if item["name"] in matched_names else "missing"
                missing = missing or availability == "missing"
            else:
                availability = "ambiguous"
                ambiguous = True
        projected_requirements.append(
            {
                **item,
                "availability": availability,
                "match_count": match_count,
                "matched_names": list(matched_names),
            }
        )

    blockers: list[str] = []
    if unclassified:
        blockers.append("comfy.unclassified_weight_inputs")
    if missing:
        blockers.append("comfy.missing_model_requirements")
    if ambiguous:
        blockers.append("comfy.ambiguous_model_requirements")
    result = {
        "model_requirements": projected_requirements,
        "unclassified_weight_inputs": unclassified,
        "model_categories_checked": list(categories) if catalog_index is not None else [],
        "model_catalogs_live": catalog_index is not None,
        "model_requirement_blockers": blockers,
    }
    try:
        _finite_json_bytes(result, maximum=MAX_COMFY_WORKFLOW_BYTES)
    except ComfyWorkflowValidationError as exc:
        raise ComfyWorkflowValidationError(
            "workflow model requirement projection exceeds its byte bound"
        ) from exc
    return result


def validate_comfy_api_workflow(
    workflow: Mapping[str, Any],
    *,
    live_object_info: Mapping[str, Any] | None = None,
) -> ComfyWorkflowAnalysis:
    """Validate an API-format graph without importing Comfy or loading weights."""

    if not isinstance(workflow, Mapping) or not workflow:
        raise ComfyWorkflowValidationError("workflow must be a non-empty JSON object")
    _validate_json_shape(workflow)
    payload = _finite_json_bytes(workflow, maximum=MAX_COMFY_WORKFLOW_BYTES)
    if len(workflow) > MAX_COMFY_WORKFLOW_NODES:
        raise ComfyWorkflowValidationError("workflow exceeds its node limit")

    class_types: set[str] = set()
    model_references: set[str] = set()
    referenced_nodes: set[str] = set()
    node_ids = set(workflow)
    for node_id, node in workflow.items():
        if not isinstance(node_id, str) or _NODE_ID.fullmatch(node_id) is None:
            raise ComfyWorkflowValidationError("workflow node ID is invalid")
        if not isinstance(node, Mapping):
            raise ComfyWorkflowValidationError("workflow node must be an object")
        class_type = node.get("class_type")
        inputs = node.get("inputs")
        if not isinstance(class_type, str) or _CLASS_TYPE.fullmatch(class_type) is None:
            raise ComfyWorkflowValidationError("workflow node class_type is invalid")
        if not isinstance(inputs, Mapping) or any(
            not isinstance(key, str) or not key for key in inputs
        ):
            raise ComfyWorkflowValidationError("workflow node inputs must be an object")
        class_types.add(class_type)
        for key, value in inputs.items():
            if key.casefold() in _MODEL_INPUT_NAMES and isinstance(value, str):
                model_references.add(_safe_model_reference(value))
            if (
                isinstance(value, Sequence)
                and not isinstance(value, (str, bytes, bytearray))
                and len(value) == 2
                and isinstance(value[0], str)
                and isinstance(value[1], int)
            ):
                referenced_nodes.add(value[0])
    missing_references = sorted(referenced_nodes - node_ids)
    if missing_references:
        raise ComfyWorkflowValidationError(
            "workflow references missing nodes: " + ", ".join(missing_references[:10])
        )

    missing_types: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    if live_object_info is not None:
        if not isinstance(live_object_info, Mapping):
            raise TypeError("live_object_info must be a mapping or null")
        missing_types = tuple(sorted(class_types - set(live_object_info)))
        if missing_types:
            blockers = ("comfy.missing_node_types",)
    return ComfyWorkflowAnalysis(
        schema_version=COMFY_WORKFLOW_SCHEMA_VERSION,
        workflow_sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        node_count=len(workflow),
        class_types=tuple(sorted(class_types)),
        model_references=tuple(sorted(model_references)),
        missing_node_types=missing_types,
        blockers=blockers,
        warnings=(),
        live_catalog_used=live_object_info is not None,
    )


def normalize_comfy_input_artifact_bindings(
    workflow: Mapping[str, Any], value: Any
) -> tuple[ComfyInputArtifactBinding, ...]:
    """Qualify immutable library inputs for known native file loaders."""

    validate_comfy_api_workflow(workflow)
    if value is None:
        value = ()
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes, bytearray))
        or len(value) > MAX_COMFY_WORKFLOW_NODES
    ):
        raise ComfyWorkflowValidationError(
            "input_artifacts must be a bounded array"
        )
    bindings: list[ComfyInputArtifactBinding] = []
    selectors: set[tuple[str, str]] = set()
    for raw in value:
        if not isinstance(raw, Mapping) or set(raw) != {
            "artifact_id",
            "node_id",
            "input_name",
        }:
            raise ComfyWorkflowValidationError(
                "Comfy input artifact binding fields are invalid"
            )
        try:
            binding = ComfyInputArtifactBinding(
                artifact_id=raw["artifact_id"],
                node_id=raw["node_id"],
                input_name=raw["input_name"],
            )
        except (TypeError, ValueError) as exc:
            raise ComfyWorkflowValidationError(str(exc)) from exc
        selector = (binding.node_id, binding.input_name)
        if selector in selectors:
            raise ComfyWorkflowValidationError(
                "Comfy input artifact selectors must be unique"
            )
        selectors.add(selector)
        node = workflow.get(binding.node_id)
        if not isinstance(node, Mapping):
            raise ComfyWorkflowValidationError(
                "Comfy input artifact binding references a missing node"
            )
        target = COMFY_INPUT_NODES.get(node.get("class_type"))
        if target is None or binding.input_name != target[0]:
            raise ComfyWorkflowValidationError(
                "Comfy input artifacts require the exact field of a supported native loader"
            )
        inputs = node.get("inputs")
        if not isinstance(inputs, Mapping) or binding.input_name not in inputs:
            raise ComfyWorkflowValidationError(
                "Comfy input artifact binding target is missing"
            )
        if node["class_type"] == "LoadImageMask" and inputs.get("channel") not in (
            "alpha", "red", "green", "blue"
        ):
            raise ComfyWorkflowValidationError("Comfy mask channel is invalid")
        if inputs[binding.input_name] != binding.artifact_id:
            raise ComfyWorkflowValidationError(
                "Comfy file loader target must be the exact path-free artifact_id"
            )
        bindings.append(binding)
    missing = []
    for node_id, node in workflow.items():
        target = COMFY_INPUT_NODES.get(node.get("class_type"))
        if target is None:
            continue
        name = target[0]
        value = node["inputs"].get(name)
        if (isinstance(value, str) and _ARTIFACT_ID.fullmatch(value)
                and (node_id, name) not in selectors):
            missing.append(f"{node_id}/{name}")
    if missing:
        raise ComfyWorkflowValidationError(
            "Library media inputs require matching input_artifacts bindings for node/input: "
            + ", ".join(missing[:16])
        )
    return tuple(
        sorted(
            bindings,
            key=lambda item: (item.node_id, item.input_name, item.artifact_id),
        )
    )


def _safe_filename(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value in {".", ".."}
        or "/" in value
        or "\\" in value
        or "\x00" in value
        or len(value.encode("utf-8")) > 512
    ):
        raise ValueError("Comfy output filename is unsafe")
    return value


def _safe_subfolder(value: str) -> str:
    if not isinstance(value, str) or len(value.encode("utf-8")) > 1024:
        raise ValueError("Comfy output subfolder is unsafe")
    if not value:
        return value
    normalized = value.replace("\\", "/")
    if normalized.startswith("/") or any(
        part in {"", ".", ".."} for part in normalized.split("/")
    ):
        raise ValueError("Comfy output subfolder is unsafe")
    return normalized


def _comfy_output_media_type(value: str) -> str:
    media_type = value.casefold().split(";", 1)[0].strip()
    # Comfy/aiohttp labels .opus files audio/opus; SaveAudioOpus writes an
    # Ogg container. Keep AR's existing interoperable Ogg media type and
    # signature check rather than treating an unfamiliar header as binary.
    return "audio/ogg" if media_type == "audio/opus" else media_type


def _verify_media_signature(content: bytes, media_type: str) -> None:
    tests = {
        "image/png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
        "image/webp": lambda data: data.startswith(b"RIFF") and data[8:12] == b"WEBP",
        "image/gif": lambda data: data.startswith((b"GIF87a", b"GIF89a")),
        "audio/wav": lambda data: data.startswith(b"RIFF") and data[8:12] == b"WAVE",
        "audio/x-wav": lambda data: data.startswith(b"RIFF") and data[8:12] == b"WAVE",
        "audio/flac": lambda data: data.startswith(b"fLaC"),
        "audio/x-flac": lambda data: data.startswith(b"fLaC"),
        "audio/mpeg": lambda data: data.startswith(b"ID3") or data[:2] in {
            b"\xff\xfb", b"\xff\xfa",  # MPEG-1 Layer III, with/without CRC
            b"\xff\xf3", b"\xff\xf2",  # MPEG-2 Layer III
            b"\xff\xe3", b"\xff\xe2",  # MPEG-2.5 Layer III
        },
        "audio/ogg": lambda data: data.startswith(b"OggS"),
        "audio/opus": lambda data: data.startswith(b"OggS"),
        "video/mp4": lambda data: len(data) >= 12 and data[4:8] == b"ftyp",
        "video/webm": lambda data: data.startswith(b"\x1aE\xdf\xa3"),
        "application/octet-stream": lambda _data: True,
    }
    if not tests[media_type](content):
        raise ValueError("Comfy artifact signature does not match its media type")


def _media_type_matches(output_kind: str, media_type: str) -> bool:
    expected_kind = _MEDIA_TYPES[media_type]
    if expected_kind == "binary" or expected_kind == output_kind:
        return True
    return output_kind == "video" and media_type in {"image/gif", "image/webp"}


def _prompt_ids(value: Any) -> set[str]:
    if not isinstance(value, (list, tuple)) or len(value) > 10_000:
        raise ComfyApiRequestError("Comfy queue entries must be a bounded array")
    found: set[str] = set()
    for item in value:
        if isinstance(item, Mapping):
            prompt_id = item.get("prompt_id")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            prompt_id = item[1]
        else:
            raise ComfyApiRequestError("Comfy queue entry is invalid")
        if not isinstance(prompt_id, str) or _PROMPT_ID.fullmatch(prompt_id) is None:
            raise ComfyApiRequestError("Comfy queue prompt identity is invalid")
        found.add(prompt_id)
    return found


class ComfyPrivateApiClient:
    """Strict stdlib HTTP client for the reviewed private Comfy endpoints."""

    def __init__(
        self,
        instance: ComfyPrivateInstance,
        *,
        timeout_seconds: float = 30.0,
        operation_log: OperationDebugLog | None = None,
        execution_control: HTTPExecutionControl | None = None,
    ) -> None:
        if not isinstance(instance, ComfyPrivateInstance):
            raise TypeError("instance must be ComfyPrivateInstance")
        if not 0 < timeout_seconds <= 600:
            raise ValueError("Comfy timeout must be within (0, 600]")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if execution_control is not None and not isinstance(execution_control, HTTPExecutionControl):
            raise TypeError("Comfy execution control must own an HTTP deadline")
        self.instance = instance
        self.timeout_seconds = float(timeout_seconds)
        self.operation_log = operation_log
        self.execution_control = execution_control

    @contextmanager
    def _open_request(self, request):
        if self.execution_control is None:
            with _LOOPBACK_OPENER.open(request, timeout=self.timeout_seconds) as response:
                yield response
            return
        control = self.execution_control
        connection = control.connection(self.instance.host, self.instance.port, secure=False)
        try:
            connection.request(request.get_method(), request.selector, body=request.data,
                               headers=request.headers)
            with connection.getresponse() as response:
                control.check()
                if response.status != 200:
                    raise ComfyApiRequestError("Comfy controlled request failed", status=response.status)
                yield response
                control.check()
        finally:
            connection.close()

    @staticmethod
    def _bounded_read(response: Any, maximum: int) -> bytes:
        declared = response.headers.get("Content-Length")
        if declared is not None:
            try:
                if int(declared) > maximum:
                    raise ComfyApiRequestError("Comfy response exceeds its byte limit")
            except ValueError as exc:
                raise ComfyApiRequestError("Comfy response Content-Length is invalid") from exc
        content = response.read(maximum + 1)
        if len(content) > maximum:
            raise ComfyApiRequestError("Comfy response exceeds its byte limit")
        return content

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: Mapping[str, Any] | None = None,
        maximum: int = MAX_COMFY_RESPONSE_BYTES,
        expect_json: bool = True,
    ) -> tuple[Any, str]:
        if not path.startswith("/") or "//" in path or ".." in path.split("?")[0].split("/"):
            raise ValueError("Comfy request path is invalid")
        body = None
        if payload is not None:
            body = _finite_json_bytes(payload, maximum=MAX_COMFY_WORKFLOW_BYTES + 4096)
        request = urllib.request.Request(
            self.instance.endpoint + path,
            data=body,
            method=method,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with self._open_request(request) as response:
                content = self._bounded_read(response, maximum)
                media_type = response.headers.get_content_type()
                status = response.status
        except urllib.error.HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", "replace")
            self._log(method, path, "failed", status=exc.code)
            raise ComfyApiRequestError(
                f"Comfy request failed ({exc.code}): {detail[:1024]}", status=exc.code
            ) from exc
        except (OSError, TimeoutError, urllib.error.URLError) as exc:
            self._log(method, path, "failed", status=None)
            raise ComfyApiRequestError(f"Comfy instance is unreachable: {exc}") from exc
        self._log(method, path, "completed", status=status)
        if not expect_json:
            return content, media_type
        try:
            value = json.loads(content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ComfyApiRequestError("Comfy returned invalid JSON") from exc
        return value, media_type

    def _log(self, method: str, path: str, outcome: str, *, status: int | None) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="INFO" if outcome == "completed" else "WARNING",
            event_type="comfy.private_request",
            component="creator.comfy",
            message="Processed one bounded private ComfyUI request.",
            correlation={
                "instance_id": self.instance.instance_id,
                "worker_id": self.instance.worker_id,
            },
            details={"method": method, "path": path.split("?", 1)[0], "status": status},
            outcome=outcome,
            durable=outcome != "completed",
        )

    def _post_acknowledged(self, path: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        """POST one reviewed mutation; ComfyUI replies 200 with an empty body."""
        content, _ = self._request("POST", path, payload=payload, maximum=MAX_COMFY_ACK_BYTES, expect_json=False)
        if not content.strip():
            return {}
        try:
            value = json.loads(content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            return {}
        return value if isinstance(value, Mapping) else {}

    def system_stats(self) -> Mapping[str, Any]:
        value, _ = self._request("GET", "/system_stats")
        if not isinstance(value, Mapping):
            raise ComfyApiRequestError("Comfy system_stats returned a non-object")
        return value

    def object_info(self, node_type: str | None = None) -> Mapping[str, Any]:
        path = "/object_info"
        if node_type is not None:
            if not isinstance(node_type, str) or _CLASS_TYPE.fullmatch(node_type) is None:
                raise ValueError("Comfy node type is invalid")
            path += "/" + urllib.parse.quote(node_type, safe="")
        value, _ = self._request("GET", path)
        if not isinstance(value, Mapping) or len(value) > MAX_COMFY_DISCOVERY_ITEMS:
            raise ComfyApiRequestError("Comfy object_info is invalid or exceeds its bound")
        return value

    def models(self, folder: str | None = None) -> Any:
        path = "/models"
        if folder is not None:
            folder = _safe_model_reference(folder)
            path += "/" + "/".join(
                urllib.parse.quote(part, safe="") for part in folder.split("/")
            )
        value, _ = self._request("GET", path)
        return value

    def submit(self, workflow: Mapping[str, Any], *, client_id: str,
               extra_data: Mapping[str, Any] | None = None) -> str:
        analysis = validate_comfy_api_workflow(workflow)
        if not isinstance(client_id, str) or _INSTANCE_ID.fullmatch(client_id) is None:
            raise ValueError("Comfy client_id is invalid")
        value, _ = self._request(
            "POST", "/prompt", payload={"prompt": workflow, "client_id": client_id,
                **({"extra_data": dict(extra_data)} if extra_data is not None else {})}
        )
        if not isinstance(value, Mapping):
            raise ComfyApiRequestError("Comfy prompt response is not an object")
        prompt_id = value.get("prompt_id")
        if not isinstance(prompt_id, str) or _PROMPT_ID.fullmatch(prompt_id) is None:
            raise ComfyApiRequestError("Comfy prompt response lacks a valid prompt_id")
        _ = analysis
        return prompt_id

    def queue(self) -> Mapping[str, Any]:
        value, _ = self._request("GET", "/queue")
        if not isinstance(value, Mapping) or not {"queue_running", "queue_pending"} <= value.keys():
            raise ComfyApiRequestError("Comfy queue response is incomplete")
        _prompt_ids(value["queue_running"])
        _prompt_ids(value["queue_pending"])
        return value

    def history(self, prompt_id: str) -> Mapping[str, Any]:
        if not isinstance(prompt_id, str) or _PROMPT_ID.fullmatch(prompt_id) is None:
            raise ValueError("Comfy prompt_id is invalid")
        value, _ = self._request(
            "GET", "/history/" + urllib.parse.quote(prompt_id, safe="")
        )
        if not isinstance(value, Mapping):
            raise ComfyApiRequestError("Comfy history returned a non-object")
        return value

    def job(self, prompt_id: str) -> Mapping[str, Any] | None:
        if not isinstance(prompt_id, str) or _PROMPT_ID.fullmatch(prompt_id) is None:
            raise ValueError("Comfy prompt_id is invalid")
        try:
            value, _ = self._request(
                "GET", "/api/jobs/" + urllib.parse.quote(prompt_id, safe="")
            )
        except ComfyApiRequestError as exc:
            if exc.status == 404:
                return None
            raise
        if not isinstance(value, Mapping):
            raise ComfyApiRequestError("Comfy job status returned a non-object")
        return value

    def observe_execution(self, prompt_id: str, *, timeout_seconds: float, cancellation=None) -> Mapping[str, Any]:
        """One deadline-bound status observation; never fetch outputs or mutate jobs."""
        from .model_http_control import HTTPExecutionControl

        if not isinstance(prompt_id, str) or _PROMPT_ID.fullmatch(prompt_id) is None:
            raise ValueError("Comfy prompt_id is invalid")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 0 < timeout_seconds <= 600:
            raise ValueError("Comfy observation timeout must be within (0, 600]")
        suffix = urllib.parse.quote(prompt_id, safe="")
        with HTTPExecutionControl(timeout_seconds, cancellation) as control:
            def read(path: str, *, optional: bool = False):
                connection = control.connection(self.instance.host, self.instance.port, secure=False)
                try:
                    connection.request("GET", path, headers={"Accept": "application/json"})
                    with connection.getresponse() as response:
                        if optional and response.status == 404:
                            return None
                        if response.status != 200:
                            raise ComfyApiRequestError("Comfy status request failed", status=response.status)
                        content = self._bounded_read(response, MAX_COMFY_OBSERVATION_BYTES)
                    control.check()
                    try:
                        value = json.loads(content.decode("utf-8"))
                    except (UnicodeError, json.JSONDecodeError) as exc:
                        raise ComfyApiRequestError("Comfy status returned invalid JSON") from exc
                    if not isinstance(value, Mapping):
                        raise ComfyApiRequestError("Comfy status returned a non-object")
                    return value
                except (OSError, http.client.HTTPException) as exc:
                    control.check()
                    raise ComfyApiRequestError("Comfy instance is unreachable during observation") from exc
                finally:
                    connection.close()

            job = read("/api/jobs/" + suffix, optional=True)
            entry = job.get("job", job) if isinstance(job, Mapping) else None
            if isinstance(entry, Mapping):
                if entry.get("prompt_id", prompt_id) != prompt_id:
                    raise ComfyApiRequestError("Comfy job identity differs from the owned prompt")
                if isinstance(entry.get("status"), str) and entry["status"] in {"pending", "queued", "running", "in_progress", "active",
                                         "completed", "failed", "error", "cancelled", "canceled"}:
                    return {"job": entry, "history_record": None, "queue": None}
            # Older Comfy releases lack /api/jobs; use the same exact-prompt
            # history/queue fallback as ordinary refresh, within this deadline.
            history = read("/history/" + suffix)
            queue = read("/queue")
            return {"job": entry, "history_record": history.get(prompt_id), "queue": queue}

    def clear_pending(self, prompt_id: str) -> Mapping[str, Any]:
        """Delete only this pending entry. Never interrupt or call job cancellation."""
        if not isinstance(prompt_id, str) or _PROMPT_ID.fullmatch(prompt_id) is None:
            raise ValueError("Comfy prompt_id is invalid")
        self._post_acknowledged("/queue", {"delete": [prompt_id]})
        observed = self.queue()
        if prompt_id in _prompt_ids(observed["queue_running"]):
            return {"cancelled": False, "strategy": "started_before_delete"}
        if prompt_id in _prompt_ids(observed["queue_pending"]):
            raise ComfyApiRequestError("Comfy pending prompt remained after cancellation")
        if prompt_id in self.history(prompt_id):
            return {"cancelled": False, "strategy": "already_terminal"}
        return {"cancelled": True, "strategy": "exact_queue_delete"}

    def cancel(self, prompt_id: str) -> Mapping[str, Any]:
        """Cancel exactly one prompt; global interrupt is a last, dedicated fallback."""

        if not isinstance(prompt_id, str) or _PROMPT_ID.fullmatch(prompt_id) is None:
            raise ValueError("Comfy prompt_id is invalid")
        queue = self.queue()
        running = _prompt_ids(queue.get("queue_running", ()))
        pending = _prompt_ids(queue.get("queue_pending", ()))
        if prompt_id in pending:
            outcome = self.clear_pending(prompt_id)
            if outcome["strategy"] == "started_before_delete":
                raise ComfyApiRequestError("Comfy prompt started before pending deletion; refresh status before cancelling again")
            return outcome

        try:
            value = self._post_acknowledged(
                "/api/jobs/" + urllib.parse.quote(prompt_id, safe="") + "/cancel", {},
            )
            return {
                "cancelled": True,
                "strategy": "exact_job_cancel",
                "upstream": value,
            }
        except ComfyApiRequestError as exc:
            if exc.status not in {404, 405}:
                raise

        if prompt_id not in running:
            history = self.history(prompt_id)
            if prompt_id in history:
                return {"cancelled": False, "strategy": "already_terminal"}
            raise ComfyApiRequestError("Comfy prompt is not queued, running, or terminal")
        if not self.instance.dedicated or running != {prompt_id}:
            raise ComfyApiRequestError(
                "global Comfy interrupt refused because sibling work may be affected"
            )
        # Upstream interrupts only when this exact prompt is the running one.
        self._post_acknowledged("/interrupt", {"prompt_id": prompt_id})
        return {"cancelled": True, "strategy": "dedicated_instance_interrupt"}

    def forget_history(self, prompt_id: str) -> Mapping[str, Any]:
        """Delete exactly one upstream history record, then confirm it is gone."""
        if not isinstance(prompt_id, str) or _PROMPT_ID.fullmatch(prompt_id) is None:
            raise ValueError("Comfy prompt_id is invalid")
        self._post_acknowledged("/history", {"delete": [prompt_id]})
        if prompt_id in self.history(prompt_id):
            raise ComfyApiRequestError("Comfy history entry remained after deletion")
        return {"forgotten": True, "strategy": "exact_history_delete"}

    def free_memory(self, *, unload_models: bool, free_memory: bool) -> Mapping[str, Any]:
        """Ask the instance to unload models and/or free cached memory between prompts."""
        if not isinstance(unload_models, bool) or not isinstance(free_memory, bool):
            raise ValueError("unload_models and free_memory must be booleans")
        if not unload_models and not free_memory:
            raise ValueError("Choose unload_models, free_memory or both")
        self._post_acknowledged("/free", {"unload_models": unload_models, "free_memory": free_memory})
        return {"acknowledged": True, "unload_models": unload_models, "free_memory": free_memory}

    def output_descriptors(
        self, prompt_id: str, history: Mapping[str, Any]
    ) -> tuple[ComfyOutputDescriptor, ...]:
        record = history.get(prompt_id)
        if not isinstance(record, Mapping):
            return ()
        outputs = record.get("outputs")
        if not isinstance(outputs, Mapping):
            return ()
        descriptors: list[ComfyOutputDescriptor] = []
        seen: set[tuple[str, str, str]] = set()
        kind_map = {
            "images": "image",
            "audio": "audio",
            "videos": "video",
            "gifs": "video",
        }
        for node_id, node_outputs in outputs.items():
            if not isinstance(node_id, str) or not isinstance(node_outputs, Mapping):
                continue
            for key, output_kind in kind_map.items():
                values = node_outputs.get(key)
                if not isinstance(values, Sequence) or isinstance(
                    values, (str, bytes, bytearray)
                ):
                    continue
                for item in values:
                    if not isinstance(item, Mapping):
                        continue
                    filename = item.get("filename")
                    subfolder = item.get("subfolder", "")
                    storage_type = item.get("type", "output")
                    identity = (str(filename), str(subfolder), str(storage_type))
                    if identity in seen:
                        continue
                    # Native PreviewVideo uses the images key for MP4/WebM.
                    # Transport media type and byte signatures remain checked.
                    item_kind = output_kind
                    if key == "images" and str(filename).casefold().endswith((".mp4", ".webm")):
                        item_kind = "video"
                    descriptor = ComfyOutputDescriptor(
                        filename=str(filename),
                        subfolder=str(subfolder),
                        storage_type=str(storage_type),
                        node_id=node_id,
                        output_kind=item_kind,
                    )
                    descriptors.append(descriptor)
                    seen.add(identity)
                    if len(descriptors) > MAX_COMFY_DISCOVERY_ITEMS:
                        raise ComfyApiError("Comfy output descriptor count exceeds its bound")
        return tuple(descriptors)

    def fetch_output(self, descriptor: ComfyOutputDescriptor) -> ComfyArtifactBytes:
        if not isinstance(descriptor, ComfyOutputDescriptor):
            raise TypeError("descriptor must be ComfyOutputDescriptor")
        content, media_type = self._request(
            "GET",
            "/view?" + descriptor.query(),
            maximum=MAX_COMFY_IN_MEMORY_ARTIFACT_BYTES,
            expect_json=False,
        )
        normalized_type = _comfy_output_media_type(media_type)
        if normalized_type not in _MEDIA_TYPES:
            raise ComfyApiRequestError("Comfy output media type is unsupported")
        if not _media_type_matches(descriptor.output_kind, normalized_type):
            raise ComfyApiRequestError("Comfy output kind does not match its media type")
        try:
            return ComfyArtifactBytes(descriptor, content, normalized_type)
        except ValueError as exc:
            raise ComfyApiRequestError(str(exc)) from exc

    def stream_output(
        self,
        descriptor: ComfyOutputDescriptor,
        stream: BinaryIO,
        *,
        maximum: int = MAX_COMFY_ARTIFACT_BYTES,
    ) -> ComfyArtifactStreamReceipt:
        """Stream a large output into caller-owned storage with bounded hashing."""

        if not isinstance(descriptor, ComfyOutputDescriptor):
            raise TypeError("descriptor must be ComfyOutputDescriptor")
        if not callable(getattr(stream, "write", None)):
            raise TypeError("stream must be a writable binary stream")
        if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum < 1:
            raise ValueError("maximum must be a positive integer")
        path = "/view?" + descriptor.query()
        request = urllib.request.Request(
            self.instance.endpoint + path,
            method="GET",
            headers={"Accept": "*/*"},
        )
        try:
            with self._open_request(request) as response:
                declared = response.headers.get("Content-Length")
                expected_bytes: int | None = None
                if declared is not None:
                    try:
                        expected_bytes = int(declared)
                        if expected_bytes < 0:
                            raise ValueError("negative Content-Length")
                        if expected_bytes > maximum:
                            raise ComfyApiRequestError(
                                "Comfy output exceeds its byte limit"
                            )
                    except ValueError as exc:
                        raise ComfyApiRequestError(
                            "Comfy output Content-Length is invalid"
                        ) from exc
                media_type = _comfy_output_media_type(response.headers.get_content_type())
                if media_type not in _MEDIA_TYPES:
                    raise ComfyApiRequestError(
                        "Comfy output media type is unsupported"
                    )
                if not _media_type_matches(descriptor.output_kind, media_type):
                    raise ComfyApiRequestError(
                        "Comfy output kind does not match its media type"
                    )
                digest = hashlib.sha256()
                prefix = bytearray()
                size = 0
                while True:
                    chunk = response.read(min(1024 * 1024, maximum - size + 1))
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > maximum:
                        raise ComfyApiRequestError(
                            "Comfy output exceeds its byte limit"
                        )
                    if len(prefix) < 16:
                        prefix.extend(chunk[: 16 - len(prefix)])
                    digest.update(chunk)
                    written = stream.write(chunk)
                    if written != len(chunk):
                        raise ComfyApiRequestError(
                            "Comfy output destination accepted a short write"
                        )
        except urllib.error.HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", "replace")
            self._log("GET", path, "failed", status=exc.code)
            raise ComfyApiRequestError(
                f"Comfy output request failed ({exc.code}): {detail[:1024]}",
                status=exc.code,
            ) from exc
        except (OSError, TimeoutError, urllib.error.URLError) as exc:
            self._log("GET", path, "failed", status=None)
            raise ComfyApiRequestError(f"Comfy output is unreachable: {exc}") from exc
        if size < 1:
            raise ComfyApiRequestError("Comfy output is empty")
        if expected_bytes is not None and size != expected_bytes:
            raise ComfyApiRequestError(
                "Comfy output was truncated before its declared Content-Length"
            )
        try:
            _verify_media_signature(bytes(prefix), media_type)
        except ValueError as exc:
            raise ComfyApiRequestError(str(exc)) from exc
        self._log("GET", path, "completed", status=200)
        return ComfyArtifactStreamReceipt(
            descriptor, media_type, size, digest.hexdigest()
        )


__all__ = [
    "COMFY_WORKFLOW_SCHEMA_VERSION",
    "MAX_COMFY_ARTIFACT_BYTES",
    "MAX_COMFY_IN_MEMORY_ARTIFACT_BYTES",
    "MAX_COMFY_MODEL_REQUIREMENTS",
    "MAX_COMFY_NODE_SCHEMA_BYTES",
    "MAX_COMFY_NODE_SEARCH_LIMIT",
    "MAX_COMFY_NODE_SEARCH_QUERY_CHARS",
    "MAX_COMFY_NODE_SEARCH_RESULT_BYTES",
    "MAX_COMFY_RESPONSE_BYTES",
    "MAX_COMFY_WORKFLOW_BYTES",
    "MAX_COMFY_WORKFLOW_NODES",
    "ComfyApiError",
    "ComfyApiRequestError",
    "ComfyArtifactBytes",
    "ComfyArtifactStreamReceipt",
    "ComfyInputArtifactBinding",
    "ComfyOutputDescriptor",
    "ComfyPrivateApiClient",
    "ComfyPrivateInstance",
    "ComfyWorkflowAnalysis",
    "ComfyWorkflowValidationError",
    "normalize_comfy_input_artifact_bindings",
    "normalize_comfy_model_reference",
    "search_comfy_model_catalog",
    "search_comfy_node_catalog",
    "validate_comfy_api_workflow",
]
