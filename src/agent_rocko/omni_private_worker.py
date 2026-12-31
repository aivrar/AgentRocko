"""AR-owned lifecycle for the transferred generic Omni private worker.

This module deliberately does not revive Omni Studio's public gateway.  It
owns one closed loopback protocol, one direct Agent Rocko Python, one H1
private-worker generation, one contained process, and one H2 lease for each
explicit engine/variant/placement/port identity.

The eleven weighted engine families covered here remain ``source_transferred``
until their optional packages, content, representative inference, artifact
import, and unload behavior are qualified.  An idle worker or a source route
is never reported as weighted-model success.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import importlib.util
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType
from typing import Any, IO

from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_json
from .group_launch import base_interpreter
from .bounded_subprocess_output import BoundedSubprocessLogFile
from .distro_containment import (
    ContainedProcessRecord,
    DistroProcessContainment,
    DistroShutdownIncomplete,
)
from .global_resource_broker import GlobalResourceBroker, GlobalResourceLeaseRejected
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from .omni_engine_catalog import (
    OmniEngineCatalog,
    load_omni_engine_catalog,
    omni_quantized_runtime_blockers,
)
from .operation_debug_log import OperationDebugLog
from .private_worker_lifecycle import (
    DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS,
    PRIVATE_WORKER_SCHEMA_VERSION,
    PrivateWorkerDefinition,
    PrivateWorkerError,
    PrivateWorkerHeartbeat,
    PrivateWorkerLifecycleAuthority,
    PrivateWorkerSnapshot,
)
from .resource_contracts import AdmissionClass, ResourceVector
from .runtime_limits import bounded_native_cpu_launch, release_empty_workload_cache


from .omni_model_assets import STANDALONE_LORA_ENGINES, custom_asset_name
from .omni_placement import component_placement_blocker
from .omni_cold_memory import standalone_cold_memory_estimate, qwen_gptq_publication_qualified
from .log_failure_note import note_failure


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Private worker calls carry a token: never through a proxy, never redirected.
_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
_STDLIB_URLOPEN = urllib.request.urlopen


def _open_loopback(request, *, timeout: float):
    if urllib.request.urlopen is not _STDLIB_URLOPEN:  # Replaced transport (tests).
        return urllib.request.urlopen(request, timeout=timeout)
    return _LOOPBACK_OPENER.open(request, timeout=timeout)


def _variant_identifier(value):
    if isinstance(value, str) and value.startswith("custom:"):
        custom_asset_name(value)
        return value
    return _identifier(value, "variant_id")


OMNI_GENERIC_WORKER_SCHEMA_VERSION = 1
OMNI_GENERIC_WORKER_HOST = "127.0.0.1"
OMNI_GENERIC_PORT_MIN = 18_400
OMNI_GENERIC_PORT_MAX = 18_463
MAX_OMNI_GENERIC_WORKERS = 32
MAX_OMNI_WORKER_REQUEST_BYTES = 32 * 1024 * 1024
MAX_OMNI_WORKER_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_OMNI_WORKER_ERROR_BYTES = 4 * 1024
MAX_OMNI_WORKER_JSON_DEPTH = 16
MAX_OMNI_WORKER_JSON_NODES = 100_000
MAX_OMNI_WORKER_OBJECT_FIELDS = 1_024
MAX_OMNI_WORKER_ARRAY_ITEMS = 4_096
MAX_OMNI_STREAM_EVENTS = 4_096
MAX_OMNI_STREAM_EVENT_BYTES = 256 * 1024
OMNI_GENERIC_RESOURCE_LEASE_DURATION_NS = 1_800 * 1_000_000_000

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,95}\Z")
_INVOCATION_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:-]{0,63}\Z")
_ACE_LORA_NAME = re.compile(
    r"\A(?:custom:)?[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z"
)
_ACE_LORA_ADAPTER = re.compile(
    r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,186}\.safetensors\Z"
)
_STABLE_GPU_ID = re.compile(r"\A(?:GPU|MIG)-[A-Za-z0-9._:-]{4,120}\Z")
_TERMINAL_STATES = frozenset({"stopped", "failed", "quarantined"})
_PRECISIONS = frozenset({"auto", "fp16", "bf16", "fp32"})
_FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "autospawn",
        "endpoint",
        "host",
        "method",
        "path",
        "port",
        "route",
        "token",
        "worker_id",
        "worker_token",
    }
)


class OmniPrivateWorkerError(RuntimeError):
    """Base error for the generic private-worker boundary."""


class OmniPrivateWorkerUnavailable(OmniPrivateWorkerError):
    """A required source, authority, process, or private endpoint is absent."""


RESOURCE_WAIT_SECONDS = 30.0


class OmniPrivateWorkerResourceDeferred(OmniPrivateWorkerUnavailable):
    """Temporary capacity refusal, proved before any invocation effect."""


class OmniPrivateWorkerConflict(OmniPrivateWorkerError):
    """An identity, port, state, or active-operation invariant was violated."""


class OmniPrivateWorkerCancelledBeforeEffect(OmniPrivateWorkerConflict):
    """A caller-owned cancellation fence closed before private inference began."""


class OmniPrivateWorkerPrerequisiteRejected(OmniPrivateWorkerError):
    """The prerequisite read failed before any private inference effect."""


class OmniPrivateWorkerUnsupported(OmniPrivateWorkerError):
    """The transferred worker does not implement the requested engine mode."""


class OmniPrivateWorkerProtocolError(OmniPrivateWorkerError):
    """The private worker returned invalid, oversized, or unsafe data."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} is invalid")
    return value


def _invocation_id(value: Any) -> str:
    if not isinstance(value, str) or _INVOCATION_ID.fullmatch(value) is None:
        raise ValueError("invocation_id is invalid")
    return value


def _ace_lora_name(value: Any) -> str:
    if not isinstance(value, str) or _ACE_LORA_NAME.fullmatch(value) is None:
        raise ValueError("ACE-Step LoRA name is invalid")
    return value


def _ace_lora_adapter(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _ACE_LORA_ADAPTER.fullmatch(value) is None:
        raise ValueError("ACE-Step adapter_file must be a safetensors basename")
    return value


def _public_ace_lora_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != {"loras"}:
        raise OmniPrivateWorkerProtocolError(
            "ACE-Step LoRA response fields are invalid"
        )
    entries = value["loras"]
    if not isinstance(entries, list) or len(entries) > 64:
        raise OmniPrivateWorkerProtocolError(
            "ACE-Step LoRA response exceeds its entry bound"
        )
    result = []
    expected = {"name", "multiplier", "adapter_file", "tier", "enables_mode"}
    for item in entries:
        if not isinstance(item, Mapping) or set(item) != expected:
            raise OmniPrivateWorkerProtocolError(
                "ACE-Step LoRA entry fields are invalid"
            )
        try:
            name = _ace_lora_name(item["name"])
            adapter_file = _ace_lora_adapter(item["adapter_file"])
            multiplier = item["multiplier"]
            if isinstance(multiplier, bool) or not isinstance(
                multiplier, (int, float)
            ):
                raise ValueError("ACE-Step LoRA multiplier is invalid")
            multiplier = float(multiplier)
            if not math.isfinite(multiplier) or not -2.0 <= multiplier <= 2.0:
                raise ValueError("ACE-Step LoRA multiplier is outside its bound")
            tier = item["tier"]
            enables_mode = item["enables_mode"]
            if tier is not None:
                tier = _identifier(tier, "ACE-Step LoRA tier")
            if enables_mode is not None:
                enables_mode = _identifier(
                    enables_mode, "ACE-Step LoRA enabled mode"
                )
        except (TypeError, ValueError) as exc:
            raise OmniPrivateWorkerProtocolError(
                "ACE-Step LoRA entry contains an invalid value"
            ) from exc
        result.append(
            {
                "name": name,
                "multiplier": multiplier,
                "adapter_file": adapter_file,
                "tier": tier,
                "enables_mode": enables_mode,
            }
        )
    return {"loras": result}


def _positive(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds its bound")
    return value


def _finite_json_shape(value: Any, *, forbid_transport_fields: bool) -> int:
    """Validate finite JSON structure and return its bounded node count."""

    nodes = 0
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        nodes += 1
        if nodes > MAX_OMNI_WORKER_JSON_NODES:
            raise ValueError("Omni worker JSON node count exceeds its bound")
        if depth > MAX_OMNI_WORKER_JSON_DEPTH:
            raise ValueError("Omni worker JSON depth exceeds its bound")
        if current is None or isinstance(current, (bool, int, str)):
            continue
        if isinstance(current, float):
            if not (-sys.float_info.max <= current <= sys.float_info.max):
                raise ValueError("Omni worker JSON contains a non-finite number")
            continue
        if isinstance(current, Mapping):
            if len(current) > MAX_OMNI_WORKER_OBJECT_FIELDS:
                raise ValueError("Omni worker object field count exceeds its bound")
            for key, item in current.items():
                if (
                    not isinstance(key, str)
                    or not key
                    or len(key.encode("utf-8")) > 128
                ):
                    raise ValueError("Omni worker object key is invalid")
                normalized = key.lower()
                if forbid_transport_fields and (
                    normalized in _FORBIDDEN_PAYLOAD_KEYS
                    or normalized.endswith(("_path", "_dir", "_url"))
                ):
                    raise ValueError(
                        f"Omni invocation field {key!r} crosses a private transport boundary"
                    )
                stack.append((item, depth + 1))
            continue
        if isinstance(current, Sequence) and not isinstance(
            current, (str, bytes, bytearray)
        ):
            if len(current) > MAX_OMNI_WORKER_ARRAY_ITEMS:
                raise ValueError("Omni worker array length exceeds its bound")
            stack.extend((item, depth + 1) for item in current)
            continue
        raise TypeError("Omni worker value must be finite JSON")
    return nodes


def _encode_json(
    value: Mapping[str, Any],
    *,
    maximum_bytes: int,
    forbid_transport_fields: bool = False,
) -> bytes:
    _finite_json_shape(value, forbid_transport_fields=forbid_transport_fields)
    try:
        encoded = json.dumps(
            dict(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("Omni worker value must be finite JSON") from exc
    if len(encoded) > maximum_bytes:
        raise ValueError("Omni worker JSON exceeds its byte bound")
    return encoded


def _freeze_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _freeze_json(item) for key, item in value.items()}
        )
    if isinstance(value, list):
        return tuple(_freeze_json(item) for item in value)
    return value


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value


@dataclass(frozen=True)
class OmniWorkerOperationDefinition:
    mode: str
    route: str | None
    required_fields: tuple[str, ...] = ()
    stream_route: str | None = None
    unsupported_reason: str | None = None

    def __post_init__(self) -> None:
        _identifier(self.mode, "Omni operation mode")
        if (self.route is None) == (self.unsupported_reason is None):
            raise ValueError(
                "Omni operation must have either a route or an unsupported reason"
            )
        for path in (self.route, self.stream_route):
            if path is not None and (
                not path.startswith("/")
                or len(path.encode("utf-8")) > 128
                or "?" in path
                or "#" in path
            ):
                raise ValueError("Omni private route is invalid")
        required = tuple(self.required_fields)
        if len(required) != len(set(required)):
            raise ValueError("Omni required fields are duplicated")
        for field in required:
            _identifier(field, "Omni required field")
        object.__setattr__(self, "required_fields", required)

    @property
    def supported(self) -> bool:
        return self.route is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "supported": self.supported,
            "route_exposed": False,
            "streaming": self.stream_route is not None,
            "required_fields": list(self.required_fields),
            "unsupported_reason": self.unsupported_reason,
        }


@dataclass(frozen=True)
class OmniWorkerEngineRuntimeDefinition:
    engine_id: str
    load_strategy: str
    variant_weights_dirs: Mapping[str, str | None]
    operations: tuple[OmniWorkerOperationDefinition, ...]
    abort_strategy: str | None
    cancel_clear_route: str | None
    unsupported_input_fields: tuple[str, ...]
    expected_output_kinds: tuple[str, ...]

    def __post_init__(self) -> None:
        _identifier(self.engine_id, "engine_id")
        if self.engine_id == "minimax_music3":
            raise ValueError("MiniMax uses its separately qualified supervisor")
        if self.load_strategy not in {"standard", "audio_lab", "ace_step", "native_yue2", "native_groova_music"}:
            raise ValueError("Omni load strategy is unsupported")
        variants = dict(self.variant_weights_dirs)
        if not variants or len(variants) != len(set(variants)):
            raise ValueError("Omni variant launch map is invalid")
        for variant, directory in variants.items():
            _identifier(variant, "variant_id")
            if directory is not None and (
                not isinstance(directory, str)
                or not directory
                or len(directory.encode("utf-8")) > 256
                or Path(directory).is_absolute()
                or ".." in Path(directory).parts
            ):
                raise ValueError("Omni variant weights directory is invalid")
        operations = tuple(self.operations)
        if not operations or len({item.mode for item in operations}) != len(operations):
            raise ValueError("Omni operation definitions are invalid or duplicated")
        if self.abort_strategy not in {None, "stream", "audio_lab", "ace_step", "native_yue2", "native_groova_music"}:
            raise ValueError("Omni abort strategy is unsupported")
        if (self.abort_strategy in {"audio_lab", "ace_step"}) != (
            self.cancel_clear_route is not None
        ):
            raise ValueError("Omni cancellation clear route differs from strategy")
        object.__setattr__(self, "variant_weights_dirs", MappingProxyType(variants))
        object.__setattr__(self, "operations", operations)
        object.__setattr__(
            self, "unsupported_input_fields", tuple(self.unsupported_input_fields)
        )
        object.__setattr__(
            self, "expected_output_kinds", tuple(self.expected_output_kinds)
        )

    def operation(self, mode: str) -> OmniWorkerOperationDefinition:
        normalized = _identifier(mode, "mode")
        try:
            return next(item for item in self.operations if item.mode == normalized)
        except StopIteration:
            raise OmniPrivateWorkerUnsupported(
                f"engine {self.engine_id} does not declare mode {normalized}"
            ) from None

    def as_dict(self) -> dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "load_strategy": self.load_strategy,
            "variant_ids": sorted(self.variant_weights_dirs),
            "operations": [item.as_dict() for item in self.operations],
            "abort_strategy": self.abort_strategy,
            "unsupported_input_fields": list(self.unsupported_input_fields),
            "expected_output_kinds": list(self.expected_output_kinds),
            "weighted_runtime_qualified": False,
        }


def _operation(
    mode: str,
    route: str,
    *required: str,
    stream: bool = False,
) -> OmniWorkerOperationDefinition:
    return OmniWorkerOperationDefinition(
        mode,
        route,
        tuple(required),
        "/infer/stream" if stream else None,
        None,
    )


def _unsupported(mode: str, reason: str) -> OmniWorkerOperationDefinition:
    return OmniWorkerOperationDefinition(mode, None, (), None, reason)


_STANDARD_VARIANT_DIRS: dict[str, dict[str, str | None]] = {
    "anygpt": {"chat": "anygpt", "base": "anygpt-base"},
    "minicpm_o": {
        "2_6": "minicpm-o",
        "2_6-int4": "minicpm-o-2_6-int4",
        "4_5": "minicpm-o-4_5",
        "4_5-int4": "minicpm-o-4_5-int4",
        "5_5": "minicpm-o-5_5",
        "5_5-gguf-q4": "minicpm-o-5_5-gguf-q4",
        "5_5-gguf-q3": "minicpm-o-5_5-gguf-q3",
        "5_5-gguf-q8": "minicpm-o-5_5-gguf-q8",
    },
    "moshi": {
        "moshiko-bf16": "moshi",
        "moshika-bf16": "moshi-moshika-bf16",
        "moshiko-q8": "moshi-moshiko-q8",
        "moshika-q8": "moshi-moshika-q8",
    },
    "moss_sfx": {"sfx-v2.0": "moss-soundeffect-v2.0"},
    "moss_tts": {"local-v1.5": "moss-tts-local-v1.5"},
    "nemotron_nano_omni": {
        "bf16": "nemotron-nano-omni-30b-bf16",
        "fp8": "nemotron-nano-omni-30b-fp8",
        "nvfp4": "nemotron-nano-omni-30b-nvfp4",
    },
    "qwen3_omni": {
        "instruct": "qwen3-omni-30b-instruct",
        "thinking": "qwen3-omni-30b-thinking",
        "captioner": "qwen3-omni-30b-captioner",
    },
    "qwen_omni_3b": {"base": "qwen-omni-3b"},
    "qwen_omni_7b": {
        "base": "qwen-omni-7b",
        "awq": "qwen-omni-7b-awq",
        "gptq-int4": "qwen-omni-7b-gptq-int4",
    },
}


def _runtime_definitions() -> dict[str, OmniWorkerEngineRuntimeDefinition]:
    ace_modes = (
        _operation("analyze_audio", "/infer/ace_analyze", "audio_base64"),
        _operation("audio_to_audio", "/infer/ace_a2a", "prompt", "init_audio_base64"),
        _operation(
            "complete", "/infer/ace_complete", "init_audio_base64", "track_names"
        ),
        _operation("cover", "/infer/ace_cover", "prompt", "init_audio_base64"),
        _operation("create_sample", "/infer/ace_create_sample", "query"),
        _operation(
            "edit", "/infer/ace_edit", "prompt", "init_audio_base64", "edit_mode"
        ),
        _operation(
            "extend", "/infer/ace_extend", "prompt", "init_audio_base64", "extend_mode"
        ),
        _operation("extract", "/infer/ace_extract", "init_audio_base64", "track_name"),
        _operation("format_sample", "/infer/ace_format_sample", "prompt"),
        _operation("generate", "/infer/ace_generate", "prompt"),
        _operation("simple", "/infer/ace_simple", "query"),
        _unsupported("generate_ranked", "ACE/CLAP ranking is composed by the AR application service"),
        _operation("lego", "/infer/ace_lego", "init_audio_base64", "track_name"),
        _operation("lyric2vocal", "/infer/ace_lyric2vocal", "prompt"),
        _operation(
            "repaint",
            "/infer/ace_repaint",
            "prompt",
            "init_audio_base64",
            "mask_start_s",
            "mask_end_s",
        ),
        _operation("text2samples", "/infer/ace_text2samples", "prompt"),
        _operation("train_lora", "/infer/ace_train_lora", "adapter_name", "audio_base64", "prompt"),
        _operation("understand", "/infer/ace_understand", "audio_codes"),
        _operation("vocal_to_bgm", "/infer/ace_vocal2bgm", "init_audio_base64"),
    )
    audio_modes = (
        _operation("audio_to_audio", "/infer/audio_a2a", "prompt", "init_audio_base64"),
        _operation("clap_score", "/infer/audio_score", "text", "audio_base64"),
        _operation("generate", "/infer/audio_gen", "prompt"),
        _unsupported(
            "generate_ranked",
            "ranked fan-out and CLAP orchestration lived in the retired donor gateway",
        ),
        _operation(
            "inpaint",
            "/infer/audio_inpaint",
            "prompt",
            "init_audio_base64",
            "mask_start_s",
            "mask_end_s",
        ),
        _operation("unconditional", "/infer/audio_uncond"),
        _operation("vae_decode", "/infer/vae_decode", "latent_base64"),
        _operation("vae_encode", "/infer/vae_encode", "audio_base64"),
        _operation("vae_reconstruct", "/infer/vae_reconstruct", "audio_base64"),
    )
    values = {
        "groova_music": OmniWorkerEngineRuntimeDefinition(
            "groova_music",
            "native_groova_music",
            {"producer-48k": "groova-music"},
            (_operation("generate", "/infer/groova_music", "prompt"),),
            "native_groova_music",
            None,
            (),
            ("audio", "metadata"),
        ),
        "yue2": OmniWorkerEngineRuntimeDefinition(
            "yue2", "native_yue2", {"q8": "yue2", "q4": "yue2", "bf16": "yue2"},
            (_operation("generate", "/infer/yue2", "prompt"),
             _operation("plan", "/infer/yue2_plan", "prompt")),
            "native_yue2", None, (), ("audio", "score", "metadata")),
        "ace_step": OmniWorkerEngineRuntimeDefinition(
            "ace_step",
            "ace_step",
            {
                "ace-xl-turbo": None,
                "ace-xl-sft": None,
                "ace-xl-base": None,
                "ace-xl-turbo-diffusers": None,
                "ace-1.5": None,
                "ace-base": None,
                "ace-sft": None,
                "ace-turbo-cont": None,
            },
            ace_modes,
            "ace_step",
            "/ace_step/cancel/clear",
            (),
            ("audio", "metadata"),
        ),
        "audio_lab": OmniWorkerEngineRuntimeDefinition(
            "audio_lab",
            "audio_lab",
            {
                "sao-open-1.0": None,
                "sao-open-small": None,
                "foundation-1-diffusers": None,
                "foundation-1": None,
                "rc-infinite-pianos": None,
                "rc-vocal-textures": None,
                "sao-instrumental": None,
                "audialab-edm": None,
                "nightdefined-violins": None,
                "nekochu-music": None,
                "sa1-fp8": None,
                "bharatverse-beats": None,
                "kurbloid-burn": None,
                "gluten-v1": None,
                "innermost47-obsidian": None,
                "fundwotsai-control": None,
                "aestudio-foundation1": None,
                "aestudio-sao": None,
            },
            audio_modes,
            "audio_lab",
            "/audio_lab/cancel/clear",
            (),
            ("audio", "score", "latent"),
        ),
        "anygpt": OmniWorkerEngineRuntimeDefinition(
            "anygpt",
            "standard",
            _STANDARD_VARIANT_DIRS["anygpt"],
            (_operation("chat", "/infer", stream=True),),
            "stream",
            None,
            ("audio", "image", "video"),
            ("text",),
        ),
        "minicpm_o": OmniWorkerEngineRuntimeDefinition(
            "minicpm_o",
            "standard",
            _STANDARD_VARIANT_DIRS["minicpm_o"],
            (
                _operation("chat", "/infer", stream=True),
                _operation("speech", "/infer/tts", "text"),
            ),
            "stream",
            None,
            ("video",),
            ("audio", "text"),
        ),
        "moshi": OmniWorkerEngineRuntimeDefinition(
            "moshi",
            "standard",
            _STANDARD_VARIANT_DIRS["moshi"],
            (
                _unsupported(
                    "chat",
                    "Moshi live two-way audio is not available in Rocko yet",
                ),
            ),
            None,
            None,
            (),
            (),
        ),
        "moss_sfx": OmniWorkerEngineRuntimeDefinition(
            "moss_sfx",
            "standard",
            _STANDARD_VARIANT_DIRS["moss_sfx"],
            (_operation("sound_effect", "/infer", "text"),),
            None,
            None,
            ("audio", "image", "video"),
            ("audio",),
        ),
        "moss_tts": OmniWorkerEngineRuntimeDefinition(
            "moss_tts",
            "standard",
            _STANDARD_VARIANT_DIRS["moss_tts"],
            (_operation("speech", "/infer/tts", "text"),),
            None,
            None,
            ("audio", "image", "video"),
            ("audio",),
        ),
        "nemotron_nano_omni": OmniWorkerEngineRuntimeDefinition(
            "nemotron_nano_omni",
            "standard",
            _STANDARD_VARIANT_DIRS["nemotron_nano_omni"],
            (_operation("chat", "/infer"),),
            None,
            None,
            ("audio", "video"),
            ("text",),
        ),
        "qwen3_omni": OmniWorkerEngineRuntimeDefinition(
            "qwen3_omni",
            "standard",
            _STANDARD_VARIANT_DIRS["qwen3_omni"],
            (_operation("caption", "/infer"), _operation("chat", "/infer")),
            None,
            None,
            ("audio", "video"),
            ("text",),
        ),
        "qwen_omni_3b": OmniWorkerEngineRuntimeDefinition(
            "qwen_omni_3b",
            "standard",
            _STANDARD_VARIANT_DIRS["qwen_omni_3b"],
            (_operation("chat", "/infer", stream=True),),
            "stream",
            None,
            ("audio", "video"),
            ("text",),
        ),
        "qwen_omni_7b": OmniWorkerEngineRuntimeDefinition(
            "qwen_omni_7b",
            "standard",
            _STANDARD_VARIANT_DIRS["qwen_omni_7b"],
            (_operation("chat", "/infer", stream=True),),
            "stream",
            None,
            ("audio", "video"),
            ("text",),
        ),
    }
    return values


OMNI_GENERIC_RUNTIME_DEFINITIONS = MappingProxyType(_runtime_definitions())


def validate_omni_runtime_definitions(
    catalog: OmniEngineCatalog | None = None,
) -> Mapping[str, OmniWorkerEngineRuntimeDefinition]:
    """Prove the closed runtime matrix matches all eleven transferred engines."""

    selected = load_omni_engine_catalog() if catalog is None else catalog
    expected = {
        item.engine_id: item
        for item in selected.list()
        if item.engine_id != "minimax_music3"
    }
    if set(expected) != set(OMNI_GENERIC_RUNTIME_DEFINITIONS):
        raise OmniPrivateWorkerProtocolError(
            "generic Omni runtime definitions differ from the engine catalog"
        )
    for engine_id, engine in expected.items():
        runtime = OMNI_GENERIC_RUNTIME_DEFINITIONS[engine_id]
        if set(runtime.variant_weights_dirs) != {
            item.variant_id for item in engine.variants
        }:
            raise OmniPrivateWorkerProtocolError(
                f"generic Omni variants differ for {engine_id}"
            )
        if {item.mode for item in runtime.operations} != set(engine.operation_modes):
            raise OmniPrivateWorkerProtocolError(
                f"generic Omni operation modes differ for {engine_id}"
            )
        stream_declared = any(
            item.stream_route is not None for item in runtime.operations
        )
        if stream_declared != engine.supports_streaming:
            raise OmniPrivateWorkerProtocolError(
                f"generic Omni streaming truth differs for {engine_id}"
            )
        cancel_declared = runtime.abort_strategy is not None
        if cancel_declared != engine.supports_cancellation:
            raise OmniPrivateWorkerProtocolError(
                f"generic Omni cancellation truth differs for {engine_id}"
            )
    return OMNI_GENERIC_RUNTIME_DEFINITIONS


def require_omni_runtime_definition(
    engine_id: str,
) -> OmniWorkerEngineRuntimeDefinition:
    normalized = _identifier(engine_id, "engine_id")
    validate_omni_runtime_definitions()
    try:
        return OMNI_GENERIC_RUNTIME_DEFINITIONS[normalized]
    except KeyError:
        raise OmniPrivateWorkerUnsupported(
            f"engine {normalized} is not a generic transferred Omni engine"
        ) from None


@dataclass(frozen=True)
class OmniWorkerLaunchConfiguration:
    instance_id: str
    engine_id: str
    variant_id: str
    port: int
    placement_plan: Mapping[str, Any]
    precision: str = "auto"
    trust_remote_code: bool = False
    lora_asset: str | None = None

    def __post_init__(self) -> None:
        instance_id = _identifier(self.instance_id, "instance_id")
        engine_id = _identifier(self.engine_id, "engine_id")
        variant_id = _variant_identifier(self.variant_id)
        if not OMNI_GENERIC_PORT_MIN <= self.port <= OMNI_GENERIC_PORT_MAX:
            raise ValueError("Omni private port is outside the managed pool")
        if self.precision not in _PRECISIONS:
            raise ValueError("Omni precision is unsupported")
        if not isinstance(self.trust_remote_code, bool):
            raise TypeError("trust_remote_code must be boolean")
        runtime = require_omni_runtime_definition(engine_id)
        if engine_id == "yue2" and self.precision != "auto":
            raise ValueError("YuE2 precision is encoded in the selected GGUF model; use auto")
        if engine_id == "groova_music" and self.precision != "auto":
            raise ValueError("GroovaMusic precision is managed by its offline worker; use auto")
        custom = variant_id.startswith("custom:")
        if custom and engine_id not in {"ace_step", "audio_lab"}:
            raise ValueError("This engine does not support custom base models")
        if not custom and variant_id not in runtime.variant_weights_dirs:
            raise ValueError("Omni variant is not declared for this engine")
        catalog_engine = load_omni_engine_catalog().require(engine_id)
        if not custom:
            catalog_engine.variant(variant_id)
        if self.lora_asset is not None:
            custom_asset_name(self.lora_asset)
            if engine_id not in STANDALONE_LORA_ENGINES:
                raise ValueError("This engine does not support a LoRA at startup")
        if not isinstance(self.placement_plan, Mapping):
            raise TypeError("placement_plan must be an object")
        encoded = _encode_json(
            dict(self.placement_plan),
            maximum_bytes=128 * 1024,
        )
        parsed = loads_bounded_json(encoded, max_bytes=128 * 1024)
        if not isinstance(parsed, Mapping):
            raise ValueError("placement_plan must remain an object")
        if parsed.get("valid") is not True or parsed.get("blockers") not in ([], ()):
            raise ValueError("Omni placement plan is not valid")
        if (
            parsed.get("model") != engine_id
            or parsed.get("variant") != variant_id
            or parsed.get("placement_family") != catalog_engine.placement_family
            or parsed.get("mode") not in catalog_engine.placement_modes
        ):
            raise ValueError("Omni placement identity differs from engine/variant")
        unsupported = component_placement_blocker(parsed)
        if unsupported:
            raise ValueError(unsupported)
        gpu_pool = tuple(parsed.get("gpu_pool") or ())
        gpu_uuids = tuple(parsed.get("gpu_uuids") or ())
        budgets = dict(parsed.get("budgets_mb") or {})
        if len(gpu_pool) != len(gpu_uuids) or len(gpu_pool) != len(set(gpu_pool)):
            raise ValueError("Omni placement GPU identities are inconsistent")
        if set(budgets) != set(gpu_pool):
            raise ValueError("Omni placement GPU budgets differ from the selected pool")
        for gpu_uuid in gpu_uuids:
            if (
                not isinstance(gpu_uuid, str)
                or _STABLE_GPU_ID.fullmatch(gpu_uuid) is None
            ):
                raise ValueError("Omni placement requires stable GPU UUID identity")
        for amount in budgets.values():
            _positive(amount, "Omni GPU budget MB")
        if not gpu_pool:
            if (
                parsed.get("allow_cpu") is not True
                or parsed.get("primary_device") != "cpu"
            ):
                raise ValueError("Omni placement selected neither GPU nor explicit CPU")
            _positive(parsed.get("cpu_memory_mb"), "Omni CPU memory MB")
        object.__setattr__(self, "instance_id", instance_id)
        object.__setattr__(self, "engine_id", engine_id)
        object.__setattr__(self, "variant_id", variant_id)
        object.__setattr__(self, "placement_plan", _freeze_json(parsed))
        if engine_id == 'yue2':
            if len(self.gpu_uuids) != 1 or not self.worker_device.startswith('cuda:'):
                raise ValueError('YuE2 currently requires one selected CUDA GPU')
            if sum(self.vram_budget_mb_by_gpu.values()) < (20480 if variant_id == 'bf16' else 16384):
                raise ValueError('YuE2 currently reserves at least 16 GiB VRAM for its full context; select a larger GPU')
        if engine_id == 'groova_music':
            if len(self.gpu_uuids) != 1 or not self.worker_device.startswith('cuda:'):
                raise ValueError('GroovaMusic currently requires one selected CUDA GPU')
            if sum(self.vram_budget_mb_by_gpu.values()) < 16384:
                raise ValueError('GroovaMusic currently reserves at least 16 GiB VRAM for 48 kHz stereo generation; select a larger GPU')
        if engine_id == 'minicpm_o' and variant_id.startswith('5_5'):
            if '-gguf-' in variant_id:
                raise ValueError(
                    f'MiniCPM-o {variant_id} is a managed GGUF weight pack for llama.cpp/omni-GGUF runtimes '
                    'and cannot be launched on the Transformers omni_worker.py'
                )
            raise ValueError(
                'MiniCPM-o 5.5 BF16 (omni.minicpm-o-5_5) is a deferred standalone weight pack; '
                'its dedicated Transformers 5.5 MoE loader is not yet wired into the frozen omni_worker.py'
            )

    @property
    def worker_id(self) -> str:
        return f"omni.{self.engine_id}.{self.instance_id}"

    @property
    def component_id(self) -> str:
        return self.worker_id

    @property
    def operation_id(self) -> str:
        return f"runtime-{self.worker_id}"

    @property
    def runtime_definition(self) -> OmniWorkerEngineRuntimeDefinition:
        return require_omni_runtime_definition(self.engine_id)

    @property
    def worker_device(self) -> str:
        explicit = self.placement_plan.get("worker_device")
        if explicit:
            return str(explicit)
        if self.placement_plan.get("gpu_pool"):
            return "cuda:0"
        return "cpu"

    @property
    def gpu_uuids(self) -> tuple[str, ...]:
        return tuple(str(item) for item in self.placement_plan.get("gpu_uuids", ()))

    @property
    def vram_budget_mb_by_gpu(self) -> dict[str, int]:
        pool = tuple(str(item) for item in self.placement_plan.get("gpu_pool", ()))
        budgets = dict(self.placement_plan.get("budgets_mb", {}))
        return {
            uuid: int(budgets[physical])
            for physical, uuid in zip(pool, self.gpu_uuids, strict=True)
        }

    @property
    def cpu_memory_mb(self) -> int:
        minimum = 16_384 if self.engine_id in {'yue2', 'groova_music'} else 2_048
        return max(minimum, int(self.placement_plan.get("cpu_memory_mb") or 0))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": OMNI_GENERIC_WORKER_SCHEMA_VERSION,
            "instance_id": self.instance_id,
            "worker_id": self.worker_id,
            "engine_id": self.engine_id,
            "variant_id": self.variant_id,
            "port": self.port,
            "placement_plan": _thaw_json(self.placement_plan),
            "precision": self.precision,
            "trust_remote_code": self.trust_remote_code,
            **({"lora_asset": self.lora_asset} if self.lora_asset is not None else {}),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OmniWorkerLaunchConfiguration":
        if not isinstance(value, Mapping):
            raise TypeError("Omni launch configuration must be an object")
        allowed = {
            "schema_version",
            "instance_id",
            "worker_id",
            "engine_id",
            "variant_id",
            "port",
            "placement_plan",
            "precision",
            "trust_remote_code",
        }
        if set(value) - {"lora_asset"} != allowed or value.get("schema_version") != 1:
            raise ValueError("Omni launch configuration fields differ")
        selected = cls(
            instance_id=value["instance_id"],
            engine_id=value["engine_id"],
            variant_id=value["variant_id"],
            port=value["port"],
            placement_plan=value["placement_plan"],
            precision=value["precision"],
            trust_remote_code=value["trust_remote_code"],
            lora_asset=value.get("lora_asset"),
        )
        if value["worker_id"] != selected.worker_id:
            raise ValueError("Omni launch worker identity differs")
        return selected


def omni_generic_worker_definition(
    configuration: OmniWorkerLaunchConfiguration,
) -> PrivateWorkerDefinition:
    if not isinstance(configuration, OmniWorkerLaunchConfiguration):
        raise TypeError("configuration must be OmniWorkerLaunchConfiguration")
    engine = load_omni_engine_catalog().require(configuration.engine_id)
    runtime = configuration.runtime_definition
    return PrivateWorkerDefinition(
        schema_version=PRIVATE_WORKER_SCHEMA_VERSION,
        worker_id=configuration.worker_id,
        component_id=configuration.component_id,
        capability_id=engine.runtime_capability_id,
        host=OMNI_GENERIC_WORKER_HOST,
        port=configuration.port,
        readiness_kind="http",
        readiness_target="/health",
        warm_policy="on_demand",
        idle_timeout_seconds=None,
        supports_load=True,
        supports_unload=True,
        supports_cancel=engine.supports_cancellation,
        supports_graceful_stop=False,
        supports_hard_release=True,
        supported_placement_families=(engine.placement_family,),
        expected_output_kinds=runtime.expected_output_kinds,
        declared_blockers=(),
    )


_ALLOWED_PRIVATE_PATHS = frozenset(
    {
        "/infer/groova_music", "/groova_music/cancel", "/groova_music/validate",
        "/infer/yue2", "/infer/yue2_plan", "/yue2/cancel", "/yue2/validate",
        "/health",
        "/load",
        "/unload",
        "/infer",
        "/infer/stream",
        "/infer/tts",
        "/abort",
        "/audio_lab/load_sa",
        "/audio_lab/load_clap",
        "/audio_lab/unload",
        "/audio_lab/state",
        "/audio_lab/cancel",
        "/audio_lab/cancel/clear",
        "/infer/audio_gen",
        "/infer/audio_score",
        "/infer/audio_a2a",
        "/infer/audio_inpaint",
        "/infer/audio_uncond",
        "/infer/vae_encode",
        "/infer/vae_decode",
        "/infer/vae_reconstruct",
        "/ace_step/load_model",
        "/ace_step/load_lm",
        "/ace_step/unload",
        "/ace_step/state",
        "/ace_step/cancel",
        "/ace_step/cancel/clear",
        "/ace_step/lora/attach",
        "/ace_step/lora/detach",
        "/ace_step/lora/list",
        "/infer/ace_generate",
        "/infer/ace_simple",
        "/infer/ace_a2a",
        "/infer/ace_repaint",
        "/infer/ace_edit",
        "/infer/ace_extend",
        "/infer/ace_cover",
        "/infer/ace_vocal2bgm",
        "/infer/ace_lyric2vocal",
        "/infer/ace_text2samples",
        "/infer/ace_train_lora",
        "/infer/ace_extract",
        "/infer/ace_lego",
        "/infer/ace_complete",
        "/infer/ace_create_sample",
        "/infer/ace_format_sample",
        "/infer/ace_understand",
        "/infer/ace_analyze",
    }
)


class OmniPrivateWorkerClient:
    """Bounded token-authenticated client with no arbitrary-route method."""

    def __init__(self, port: int, token: str) -> None:
        if not OMNI_GENERIC_PORT_MIN <= port <= OMNI_GENERIC_PORT_MAX:
            raise ValueError("Omni client port is outside the managed pool")
        if not isinstance(token, str) or len(token) < 32 or len(token) > 256:
            raise ValueError("Omni worker token is invalid")
        self.port = port
        self._token = token

    @property
    def endpoint(self) -> str:
        return f"http://{OMNI_GENERIC_WORKER_HOST}:{self.port}"

    def _request(
        self,
        path: str,
        *,
        payload: Mapping[str, Any] | None,
        timeout_seconds: float,
        stream: bool = False,
    ) -> Mapping[str, Any]:
        if path not in _ALLOWED_PRIVATE_PATHS:
            raise OmniPrivateWorkerProtocolError(
                "Omni private route is not allowlisted"
            )
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0 < float(timeout_seconds) <= 7_200
        ):
            raise ValueError("Omni worker timeout is outside its bound")
        body = None
        if payload is not None:
            body = _encode_json(
                payload,
                maximum_bytes=MAX_OMNI_WORKER_REQUEST_BYTES,
                forbid_transport_fields=False,
            )
        request = urllib.request.Request(
            self.endpoint + path,
            data=body,
            method="GET" if payload is None else "POST",
            headers={
                "X-AR-Worker-Token": self._token,
                "Content-Type": "application/json",
            },
        )
        try:
            with _open_loopback(
                request, timeout=float(timeout_seconds)
            ) as response:
                declared = response.headers.get("Content-Length")
                if declared is not None:
                    try:
                        declared_size = int(declared)
                    except ValueError as exc:
                        raise OmniPrivateWorkerProtocolError(
                            "Omni worker returned invalid Content-Length"
                        ) from exc
                    if not 0 <= declared_size <= MAX_OMNI_WORKER_RESPONSE_BYTES:
                        raise OmniPrivateWorkerProtocolError(
                            "Omni worker response exceeds its byte bound"
                        )
                content = response.read(MAX_OMNI_WORKER_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            detail = exc.read(MAX_OMNI_WORKER_ERROR_BYTES + 1)
            if len(detail) > MAX_OMNI_WORKER_ERROR_BYTES:
                detail = detail[:MAX_OMNI_WORKER_ERROR_BYTES]
            try:
                parsed_error = loads_bounded_json(
                    detail, max_bytes=MAX_OMNI_WORKER_ERROR_BYTES
                )
                safe_detail = (
                    str(parsed_error.get("detail", "worker request rejected"))
                    if isinstance(parsed_error, Mapping)
                    else "worker request rejected"
                )
            except (BoundedJsonError, UnicodeError, ValueError):
                safe_detail = "worker request rejected"
            raise OmniPrivateWorkerProtocolError(
                f"Omni worker rejected {path} with status {exc.code}: "
                f"{safe_detail[:1024]}"
            ) from exc
        except (OSError, TimeoutError, urllib.error.URLError) as exc:
            raise OmniPrivateWorkerUnavailable(
                "Omni private worker request failed"
            ) from exc
        if len(content) > MAX_OMNI_WORKER_RESPONSE_BYTES:
            raise OmniPrivateWorkerProtocolError(
                "Omni worker response exceeds its byte bound"
            )
        if stream:
            return self._decode_stream(content)
        try:
            result = loads_bounded_json(
                content, max_bytes=MAX_OMNI_WORKER_RESPONSE_BYTES
            )
        except (BoundedJsonError, UnicodeError, ValueError) as exc:
            raise OmniPrivateWorkerProtocolError(
                "Omni worker returned invalid JSON"
            ) from exc
        if not isinstance(result, Mapping):
            raise OmniPrivateWorkerProtocolError(
                "Omni worker returned a non-object response"
            )
        _finite_json_shape(result, forbid_transport_fields=False)
        return dict(result)

    @staticmethod
    def _decode_stream(content: bytes) -> Mapping[str, Any]:
        events: list[dict[str, Any]] = []
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(b":"):
                continue
            if not line.startswith(b"data:"):
                raise OmniPrivateWorkerProtocolError(
                    "Omni stream returned a non-data SSE field"
                )
            data = line[5:].strip()
            if len(data) > MAX_OMNI_STREAM_EVENT_BYTES:
                raise OmniPrivateWorkerProtocolError(
                    "Omni stream event exceeds its byte bound"
                )
            if len(events) >= MAX_OMNI_STREAM_EVENTS:
                raise OmniPrivateWorkerProtocolError(
                    "Omni stream event count exceeds its bound"
                )
            try:
                value = loads_bounded_json(data, max_bytes=MAX_OMNI_STREAM_EVENT_BYTES)
            except (BoundedJsonError, UnicodeError, ValueError) as exc:
                raise OmniPrivateWorkerProtocolError(
                    "Omni stream returned invalid event JSON"
                ) from exc
            if not isinstance(value, Mapping):
                raise OmniPrivateWorkerProtocolError(
                    "Omni stream event must be an object"
                )
            event = dict(value)
            if set(event) not in (
                {"delta"},
                {"done"},
                {"cancelled"},
                {"error"},
            ):
                raise OmniPrivateWorkerProtocolError(
                    "Omni stream event shape is unsupported"
                )
            if "error" in event:
                raise OmniPrivateWorkerProtocolError(
                    f"Omni streamed inference failed: {str(event['error'])[:1024]}"
                )
            events.append(event)
        if not events or not (
            events[-1].get("done") is True or events[-1].get("cancelled") is True
        ):
            raise OmniPrivateWorkerProtocolError(
                "Omni stream ended without a terminal event"
            )
        return {"events": events, "event_count": len(events)}

    def health(self) -> Mapping[str, Any]:
        return self._request("/health", payload=None, timeout_seconds=5)

    def get(self, path: str, *, timeout_seconds: float) -> Mapping[str, Any]:
        return self._request(path, payload=None, timeout_seconds=timeout_seconds)

    def post(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        return self._request(
            path,
            payload=payload,
            timeout_seconds=timeout_seconds,
        )

    def stream(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        return self._request(
            path,
            payload=payload,
            timeout_seconds=timeout_seconds,
            stream=True,
        )


@dataclass(frozen=True)
class OmniActiveInvocation:
    """Content-free identity for one currently executing worker operation."""

    invocation_id: str
    mode: str
    streaming: bool
    started_at_ns: int

    def __post_init__(self) -> None:
        _invocation_id(self.invocation_id)
        _identifier(self.mode, "mode")
        if not isinstance(self.streaming, bool):
            raise TypeError("streaming must be boolean")
        _positive(self.started_at_ns, "started_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "invocation_id": self.invocation_id,
            "mode": self.mode,
            "streaming": self.streaming,
            "started_at_ns": self.started_at_ns,
        }


class OmniPrivateWorkerSupervisor:
    """Own one exact generic Omni worker generation and its H1/H2 lifecycle."""

    _LOAD_OPTION_FIELDS = frozenset(
        {
            "vae_variant",
            "bf16",
            "cpu_offload",
            "int8",
            "torch_compile",
            "load_lm",
            "lm_variant",
            "lm_device",
            "lm_backend",
            "load_clap",
            "clap_variant",
        }
    )

    def __init__(
        self,
        configuration: OmniWorkerLaunchConfiguration,
        *,
        source_root: str | Path,
        state_root: str | Path,
        cache_root: str | Path,
        run_root: str | Path,
        log_root: str | Path,
        containment: DistroProcessContainment,
        worker_lifecycle: PrivateWorkerLifecycleAuthority,
        resource_broker: GlobalResourceBroker,
        resource_owner_instance_id: str,
        python_executable: str | Path = base_interpreter(),
        worker_script: str | Path | None = None,
        operation_log: OperationDebugLog | None = None,
        startup_timeout_seconds: float = 180.0,
        require_linux: bool = True,
        resource_lease_duration_ns: int = OMNI_GENERIC_RESOURCE_LEASE_DURATION_NS,
        cold_memory_estimator: Callable[[], Mapping[str, Any]] | None = None,
    ) -> None:
        if not isinstance(configuration, OmniWorkerLaunchConfiguration):
            raise TypeError("configuration must be OmniWorkerLaunchConfiguration")
        if not isinstance(containment, DistroProcessContainment):
            raise TypeError("containment must be DistroProcessContainment")
        if not isinstance(worker_lifecycle, PrivateWorkerLifecycleAuthority):
            raise TypeError("worker_lifecycle must be PrivateWorkerLifecycleAuthority")
        if worker_lifecycle.containment is not containment:
            raise ValueError("worker lifecycle and supervisor containment must agree")
        if not isinstance(resource_broker, GlobalResourceBroker):
            raise TypeError("resource_broker must be GlobalResourceBroker")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if not isinstance(require_linux, bool):
            raise TypeError("require_linux must be boolean")
        if (
            isinstance(startup_timeout_seconds, bool)
            or not isinstance(startup_timeout_seconds, (int, float))
            or not 0 < float(startup_timeout_seconds) <= 300
        ):
            raise ValueError("startup_timeout_seconds must be within (0, 300]")
        _positive(
            resource_lease_duration_ns,
            "resource_lease_duration_ns",
            maximum=7 * 24 * 60 * 60 * 1_000_000_000,
        )
        self.configuration = configuration
        self._cold_memory_estimator = cold_memory_estimator
        if cold_memory_estimator is not None and not callable(cold_memory_estimator):
            raise TypeError("cold_memory_estimator must be callable")
        self._cold_memory_estimate = None if cold_memory_estimator is None else dict(cold_memory_estimator())
        self._cold_ram_bytes = None
        if self._cold_memory_estimate is not None:
            self._cold_ram_bytes = _positive(self._cold_memory_estimate.get("cpu_memory_mb"),
                "Standalone cold memory MB", maximum=1048576) * 1024**2
        self.source_root = Path(source_root).resolve(strict=False)
        self.state_root = Path(state_root).resolve(strict=False)
        self.cache_root = Path(cache_root).resolve(strict=False)
        self.run_root = Path(run_root).resolve(strict=False)
        self.log_root = Path(log_root).resolve(strict=False)
        self.containment = containment
        self.worker_lifecycle = worker_lifecycle
        self.resource_broker = resource_broker
        self.resource_owner_instance_id = _identifier(
            resource_owner_instance_id, "resource_owner_instance_id"
        )
        self.python_executable = Path(python_executable).resolve(strict=False)
        self.worker_script = (
            (Path(__file__).with_name("yue2_worker.py") if configuration.engine_id == "yue2"
             else Path(__file__).with_name("groova_music_worker.py") if configuration.engine_id == "groova_music"
             else self.source_root / "engines" / "omni" / "server" / "omni_worker.py")
            if worker_script is None
            else Path(worker_script).resolve(strict=False)
        )
        self.operation_log = operation_log
        self.startup_timeout_seconds = float(startup_timeout_seconds)
        self.require_linux = require_linux
        self.resource_lease_duration_ns = resource_lease_duration_ns
        self.worker_run_root = (
            self.run_root / "engines" / "omni" / "generic" / configuration.worker_id
        )
        self.process_record_path = self.worker_run_root / "worker-process.json"
        self.log_path = (
            self.log_root
            / "engines"
            / "omni"
            / "generic"
            / f"{configuration.worker_id}.log"
        )
        self._token = secrets.token_urlsafe(48)
        self._client = OmniPrivateWorkerClient(configuration.port, self._token)
        self._process: subprocess.Popen[str] | None = None
        self._contained_record: ContainedProcessRecord | None = None
        self._worker_snapshot: PrivateWorkerSnapshot | None = None
        self._heartbeat: PrivateWorkerHeartbeat | None = None
        self._resource_receipt: GlobalResourceLeaseReceipt | None = None
        self._resource_process_bound = False
        self._resource_process_identity: tuple[int, str] | None = None
        self._resource_release_error: str | None = None
        self._log_stream: IO[bytes] | None = None
        self._engine_log = BoundedSubprocessLogFile(self.log_path)
        self._active_invocation: OmniActiveInvocation | None = None
        self._invocation_cancels: dict[str, threading.Event] = {}
        self._model_epoch = 0
        self._ranked_depth: dict[int, int] = {}
        self._lifecycle_sequence = 0
        self._lifecycle_lock = threading.RLock()
        self._operation_lock = threading.RLock()
        self._active_lock = threading.RLock()
        self._resource_lock = threading.RLock()

    @property
    def worker_id(self) -> str:
        return self.configuration.worker_id

    @property
    def endpoint(self) -> str:
        return self._client.endpoint

    @property
    def active_invocation(self) -> OmniActiveInvocation | None:
        with self._active_lock:
            return self._active_invocation

    def _emit(
        self,
        *,
        level: str,
        event_type: str,
        message: str,
        details: Mapping[str, Any] | None = None,
        outcome: str | None = None,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="omni.private_worker",
            message=message,
            correlation={
                "worker_id": self.worker_id,
                "engine_id": self.configuration.engine_id,
                "instance_id": self.configuration.instance_id,
            },
            details=details,
            outcome=outcome,
            durable=durable,
        )

    def _validate_runtime(self) -> None:
        if self.require_linux and sys.platform != "linux":
            raise OmniPrivateWorkerUnavailable(
                "generic Omni workers require the AR Linux distro"
            )
        if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
            raise OmniPrivateWorkerUnavailable(
                "generic Omni workers refuse venv execution"
            )
        if self.python_executable != Path(base_interpreter()).resolve(strict=False):
            raise OmniPrivateWorkerUnavailable(
                "generic Omni workers must use the active direct AR Python"
            )
        if not self.worker_script.is_file() or self.worker_script.is_symlink():
            raise OmniPrivateWorkerUnavailable(
                "generic Omni worker source is missing or not a regular file"
            )
        if not self.worker_script.parent.is_dir():
            raise OmniPrivateWorkerUnavailable("generic Omni worker root is missing")

    def _port_available(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((OMNI_GENERIC_WORKER_HOST, self.configuration.port))
            except OSError:
                return False
        return True

    def _environment(self) -> dict[str, str]:
        environment = dict(os.environ)
        for key in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH"):
            environment.pop(key, None)
        gpu_ids = self.configuration.gpu_uuids
        environment.update(
            {
                "AR_OMNI_WORKER_TOKEN": self._token,
                "AR_OMNI_WORKER_ID": self.worker_id,
                "AR_OMNI_RESULT_ROOT": str(self.state_root / "private-results" / "omni"),
                "AR_STATE_ROOT": str(self.state_root),
                "AR_CACHE_ROOT": str(self.cache_root),
                "AR_OMNI_OFFLOAD_DIR": str(self.worker_run_root / "offload"),
                "AR_RUN_ROOT": str(self.run_root),
                "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
                "CUDA_VISIBLE_DEVICES": ",".join(gpu_ids),
                "OMNI_WORKER_PLACEMENT": json.dumps(
                    _thaw_json(self.configuration.placement_plan),
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "OMNI_TRUST_REMOTE_CODE": (
                    "1" if self.configuration.trust_remote_code else "0"
                ),
                "HF_HOME": str(self.state_root / "models"),
                "HUGGINGFACE_HUB_CACHE": str(self.state_root / "models" / "hub"),
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
                "XDG_CACHE_HOME": str(self.cache_root / "xdg"),
                "TORCH_HOME": str(self.cache_root / "torch"),
                "TRITON_CACHE_DIR": str(self.cache_root / "triton"),
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1",
                "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
            }
        )
        if self.configuration.engine_id == "qwen_omni_7b" and self.configuration.variant_id == "gptq-int4":
            # Preserve the qualified eager path before importing Torch/Transformers.
            environment["TORCH_COMPILE_DISABLE"] = "1"
            environment["HF_DEACTIVATE_ASYNC_LOAD"] = "1"
        return environment

    def _command(self) -> list[str]:
        runtime = self.configuration.runtime_definition
        command = [
            str(self.python_executable),
            *(['-P'] if self.configuration.engine_id in {'yue2', 'groova_music'} else []),
            str(self.worker_script),
            "--model",
            self.configuration.engine_id,
            "--port",
            str(self.configuration.port),
            "--device",
            self.configuration.worker_device,
            "--variant",
            self.configuration.variant_id,
        ]
        if self.configuration.precision != "auto":
            command.extend(("--precision", self.configuration.precision))
        weights_dir = runtime.variant_weights_dirs.get(self.configuration.variant_id)
        if weights_dir is not None:
            command.extend(("--variant-weights-dir", weights_dir))
        if self.configuration.lora_asset is not None:
            name = custom_asset_name(self.configuration.lora_asset)
            command.extend(("--lora", str(self.state_root / "models" / self.configuration.engine_id / "custom" / "lora" / name)))
        from .python_environment_use import background_repair, launch_argv
        return launch_argv(command, repair=background_repair)  # Baby step 8 (W5): through the wrapper only when an environment is selected; otherwise argv as it was.

    def _write_process_record(self) -> None:
        process = self._process
        record = self._contained_record
        snapshot = self._worker_snapshot
        if process is None or record is None or snapshot is None:
            raise OmniPrivateWorkerConflict("worker process identity is incomplete")
        payload = {
            "schema_version": OMNI_GENERIC_WORKER_SCHEMA_VERSION,
            "owner": "agent-rocko",
            "worker_id": self.worker_id,
            "engine_id": self.configuration.engine_id,
            "variant_id": self.configuration.variant_id,
            "instance_id": self.configuration.instance_id,
            "generation": snapshot.generation,
            "pid": process.pid,
            "process_start_token": record.process_start_token,
            "port": self.configuration.port,
            "placement_mode": self.configuration.placement_plan["mode"],
            "gpu_uuids": list(self.configuration.gpu_uuids),
            "started_at_ns": record.registered_at_ns,
        }
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.worker_run_root,
            prefix=".worker-process.",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.process_record_path)
        finally:
            temporary.unlink(missing_ok=True)

    def _transition(
        self, state: str, *, failure_code: str | None = None
    ) -> PrivateWorkerSnapshot:
        snapshot = self.worker_lifecycle.get(self.worker_id)
        if snapshot is None:
            raise OmniPrivateWorkerConflict("private-worker lifecycle is missing")
        if snapshot.state in _TERMINAL_STATES:
            raise OmniPrivateWorkerConflict("private-worker generation is terminal")
        self._lifecycle_sequence += 1
        updated = self.worker_lifecycle.transition(
            self.worker_id,
            state,
            expected_generation=snapshot.generation,
            command_id=(
                f"omni-{state}-{snapshot.generation}-{self._lifecycle_sequence}-"
                f"{hashlib.sha256(self.worker_id.encode('utf-8')).hexdigest()}"
            ),
            observed_at_ns=max(time.time_ns(), 1),
            failure_code=failure_code,
        )
        self._worker_snapshot = updated
        return updated

    def _degrade(self, failure_code: str) -> None:
        snapshot = self.worker_lifecycle.get(self.worker_id)
        if snapshot is None or snapshot.state in _TERMINAL_STATES | {"degraded"}:
            return
        try:
            self._transition("degraded", failure_code=failure_code)
        except Exception as error:
            note_failure("omni.worker_degrade_failed",
                         "An Omni worker could not be marked degraded after a failed step, so it may be reused.",
                         component="omni_private_worker", error=error, code="omni.worker_degrade_not_recorded",
                         correlation={"worker_id": self.worker_id, "engine_id": self.configuration.engine_id},
                         log=self.operation_log, degrade_code=failure_code)
            return

    def _resource_request(self) -> GlobalResourceRequest:
        snapshot = self._worker_snapshot
        if snapshot is None:
            raise OmniPrivateWorkerConflict("worker generation is not reserved")
        now = max(time.time_ns(), 1)
        vram = {
            device: amount * 1024**2
            for device, amount in self.configuration.vram_budget_mb_by_gpu.items()
        }
        return GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=(
                f"omni-worker-{self.configuration.instance_id}-{snapshot.generation}"
            ),
            operation_id=self.configuration.operation_id,
            workload_id=f"{self.worker_id}.{snapshot.generation}",
            workload_kind="omni",
            owner_instance_id=self.resource_owner_instance_id,
            admission_class=AdmissionClass("batch"),
            requested=ResourceVector(
                cpu_millicores=1_000,
                ram_bytes=self.configuration.cpu_memory_mb * 1024**2,
                process_slots=8,
                io_read_bytes_per_second=16 * 1024**2,
                io_write_bytes_per_second=16 * 1024**2,
                vram_bytes_by_device=vram,
            ),
            submitted_at_ns=now,
            lease_duration_ns=self.resource_lease_duration_ns,
            priority=100,
            preemptible=False,
        )

    def _admit_resources(self) -> None:
        request = self._resource_request()
        outcome = self.resource_broker.admit(request, now_ns=request.submitted_at_ns)
        if not outcome.admitted or outcome.receipt is None:
            raise OmniPrivateWorkerUnavailable(
                f"generic Omni resource admission was rejected: {outcome.reason}"
            )
        with self._resource_lock:
            self._resource_receipt = outcome.receipt
            self._resource_process_bound = False
            self._resource_process_identity = None
            self._resource_release_error = None

    def _bind_resource_process(self) -> None:
        with self._resource_lock:
            receipt = self._resource_receipt
            record = self._contained_record
            if receipt is None or record is None:
                raise OmniPrivateWorkerConflict(
                    "resource or process identity is unavailable"
                )
            self.resource_broker.bind_process(
                receipt,
                pid=record.pid,
                process_start_token=record.process_start_token,
                process_group_id=record.process_group_id if os.name == "posix" else None,
                now_ns=max(time.time_ns(), 1),
            )
            self._resource_process_bound = True
            self._resource_process_identity = (
                record.pid,
                record.process_start_token,
            )

    def _renew_resources(self) -> None:
        with self._resource_lock:
            receipt = self._resource_receipt
            if receipt is None:
                return
            self._resource_receipt = self.resource_broker.renew(
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                now_ns=max(time.time_ns(), 1),
                lease_duration_ns=self.resource_lease_duration_ns,
            )

    def _release_resources_after_process_stop(self) -> None:
        with self._resource_lock:
            receipt = self._resource_receipt
            if receipt is None:
                return
            active = self.containment.active(
                component_id=self.configuration.component_id
            )
            if active:
                raise OmniPrivateWorkerConflict(
                    "resource release preceded exact worker cleanup"
                )
            if self._resource_process_bound:
                if self._resource_process_identity is None:
                    raise OmniPrivateWorkerConflict(
                        "bound resource process identity is unavailable"
                    )
                pid, start_token = self._resource_process_identity
                self.resource_broker.confirm_process_stopped(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    pid=pid,
                    process_start_token=start_token,
                    now_ns=max(time.time_ns(), 1),
                    reason="omni_private_worker_exact_stop",
                )
            phase = self.resource_broker.model_load_phase(receipt)
            if phase is not None:
                if not self._resource_process_bound:
                    raise RuntimeError("model load needs exact bound-worker cleanup evidence")
                self.resource_broker.release_model_load(receipt, phase)
            self.resource_broker.release(
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                operation_id=receipt.request.operation_id,
                now_ns=max(time.time_ns(), 1),
                reason="omni_private_worker_released",
            )
            self._resource_receipt = None
            self._resource_process_bound = False
            self._resource_process_identity = None
            self._resource_release_error = None

    def _health_checked(self) -> Mapping[str, Any]:
        health = self._client.health()
        if (
            health.get("model") != self.configuration.engine_id
            or health.get("variant") != self.configuration.variant_id
            or health.get("status") not in {"idle", "ready", "ok"}
            or not isinstance(health.get("loaded"), bool)
        ):
            raise OmniPrivateWorkerProtocolError(
                "Omni worker health identity differs from its reservation"
            )
        return health

    def _start_heartbeat(self) -> None:
        self._engine_log.start_best_effort()
        snapshot = self._worker_snapshot
        if snapshot is None:
            raise OmniPrivateWorkerConflict("worker is not ready for heartbeat")
        heartbeat = PrivateWorkerHeartbeat(
            self.worker_lifecycle,
            worker_id=self.worker_id,
            generation=snapshot.generation,
            readiness_probe=lambda: (
                self._health_checked().get("status") in {"idle", "ready", "ok"}
            ),
            heartbeat_callback=self._renew_resources,
        )
        heartbeat.start()
        self._heartbeat = heartbeat

    def start(self) -> Mapping[str, Any]:
        with self._lifecycle_lock:
            self._validate_runtime()
            if self._process is not None and self._process.poll() is None:
                return self.status()
            now = max(time.time_ns(), 1)
            self._worker_snapshot = self.worker_lifecycle.reserve(
                omni_generic_worker_definition(self.configuration),
                holder_id="omni-private-worker-manager",
                operation_id=self.configuration.operation_id,
                command_id=f"omni-reserve-{self.configuration.instance_id}-{now}",
                observed_at_ns=now,
            )
            self._emit(
                level="INFO",
                event_type="omni.worker.start.requested",
                message="Reserved a generic Omni private-worker generation.",
                details={
                    "variant_id": self.configuration.variant_id,
                    "port": self.configuration.port,
                    "placement_mode": self.configuration.placement_plan["mode"],
                    "gpu_uuids": list(self.configuration.gpu_uuids),
                },
                outcome="started",
                durable=True,
            )
            try:
                self._admit_resources()
                if not self._port_available():
                    raise OmniPrivateWorkerConflict(
                        "generic Omni private listener is occupied"
                    )
                for directory in (
                    self.worker_run_root,
                    self.log_path.parent,
                    self.cache_root,
                    self.state_root / "models",
                ):
                    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                self._log_stream = self._engine_log.open_for_child()
                self._engine_log.start()
                command, environment = bounded_native_cpu_launch(
                    self._command(), self._environment(), cpu_millicores=1_000,
                    operation_id=self.configuration.operation_id,
                )
                self._process = subprocess.Popen(
                    command,
                    cwd=self.worker_script.parent,
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=self._log_stream,
                    stderr=subprocess.STDOUT,
                    text=True,
                    shell=False,
                    start_new_session=os.name == "posix",
                    creationflags=(
                        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                        if os.name == "nt"
                        else 0
                    ),
                )
                registered_at = max(time.time_ns(), 1)
                self._contained_record = self.containment.register(
                    component_id=self.configuration.component_id,
                    operation_id=self.configuration.operation_id,
                    pid=self._process.pid,
                    process_owner=self._process,
                    process_group_id=(
                        os.getpgid(self._process.pid)
                        if os.name == "posix"
                        else self._process.pid
                    ),
                    observed_at_ns=registered_at,
                )
                self._worker_snapshot = self.worker_lifecycle.attach_process(
                    self.worker_id,
                    self._contained_record,
                    expected_generation=self._worker_snapshot.generation,
                    command_id=(
                        f"omni-attach-{self.configuration.instance_id}-"
                        f"{self._worker_snapshot.generation}"
                    ),
                    observed_at_ns=registered_at,
                )
                self._bind_resource_process()
                self._write_process_record()
                deadline = time.monotonic() + self.startup_timeout_seconds
                next_renewal = time.monotonic()
                last_error: BaseException | None = None
                while time.monotonic() < deadline:
                    if self._process.poll() is not None:
                        raise OmniPrivateWorkerUnavailable(
                            "generic Omni worker exited during startup"
                        )
                    if time.monotonic() >= next_renewal:
                        self._renew_resources()
                        now = max(time.time_ns(), 1)
                        self._worker_snapshot = self.worker_lifecycle.heartbeat(
                            self.worker_id,
                            expected_generation=self._worker_snapshot.generation,
                            command_id=f"omni-startup-{self.configuration.instance_id}-{now}",
                            observed_at_ns=now,
                        )
                        next_renewal = time.monotonic() + DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS
                    try:
                        health = self._health_checked()
                        self._worker_snapshot = self.worker_lifecycle.mark_ready(
                            self.worker_id,
                            expected_generation=self._worker_snapshot.generation,
                            command_id=(
                                f"omni-ready-{self.configuration.instance_id}-"
                                f"{self._worker_snapshot.generation}"
                            ),
                            observed_at_ns=max(time.time_ns(), 1),
                        )
                        self._start_heartbeat()
                        self._emit(
                            level="INFO",
                            event_type="omni.worker.start.completed",
                            message="Generic Omni private worker became ready.",
                            details={
                                "generation": self._worker_snapshot.generation,
                                "pid": self._contained_record.pid,
                                "loaded": health["loaded"],
                            },
                            outcome="succeeded",
                            durable=True,
                        )
                        return self.status()
                    except (
                        OmniPrivateWorkerError,
                        OSError,
                        TimeoutError,
                        urllib.error.URLError,
                    ) as error:
                        last_error = error
                        time.sleep(0.1)
                raise OmniPrivateWorkerUnavailable(
                    "generic Omni worker did not become healthy"
                ) from last_error
            except BaseException as error:
                self._emit(
                    level="ERROR",
                    event_type="omni.worker.start.failed",
                    message="Generic Omni private-worker start failed.",
                    details={"error_type": type(error).__name__},
                    outcome="failed",
                    durable=True,
                )
                try:
                    self.stop(raise_on_survivors=False)
                except Exception as note_error:
                    note_failure("omni.worker_start_cleanup_failed",
                                 "Cleanup after a failed Omni worker start did not finish, so its process or "
                                 "memory claim may still be held.",
                                 component="omni_private_worker", error=note_error,
                                 code="omni.worker_start_cleanup_failed",
                                 correlation={"worker_id": self.worker_id,
                                              "engine_id": self.configuration.engine_id},
                                 log=self.operation_log)
                    pass
                raise

    def _resource_status(self) -> dict[str, Any]:
        with self._resource_lock:
            receipt = self._resource_receipt
            lease_status: str | None = None
            status_error: str | None = None
            if receipt is not None:
                try:
                    lease_status = self.resource_broker.lease_view(
                        receipt.lease_id
                    ).status
                except Exception as error:
                    status_error = type(error).__name__
            return {
                "admitted": receipt is not None and lease_status == "active",
                "status": lease_status,
                "lease_id": None if receipt is None else receipt.lease_id,
                "expires_at_ns": (None if receipt is None else receipt.expires_at_ns),
                "process_bound": self._resource_process_bound,
                "release_error": self._resource_release_error,
                "status_error_type": status_error,
            }

    def status(self) -> dict[str, Any]:
        process = self._process
        snapshot = self.worker_lifecycle.get(self.worker_id)
        contained = self.containment.active(
            component_id=self.configuration.component_id
        )
        process_integrity_error = (
            None if len(contained) <= 1 else "multiple_exact_process_incarnations"
        )
        health: Mapping[str, Any] | None = None
        health_error: str | None = None
        if process is not None and process.poll() is None and len(contained) == 1:
            try:
                health = self._health_checked()
            except Exception as error:
                health_error = type(error).__name__
        active = self.active_invocation
        runtime = self.configuration.runtime_definition
        return {
            "schema_version": OMNI_GENERIC_WORKER_SCHEMA_VERSION,
            "worker_id": self.worker_id,
            "instance_id": self.configuration.instance_id,
            "engine_id": self.configuration.engine_id,
            "variant_id": self.configuration.variant_id,
            "port": self.configuration.port,
            "loopback_only": True,
            "state": None if snapshot is None else snapshot.state,
            "generation": None if snapshot is None else snapshot.generation,
            "process": (
                None
                if len(contained) != 1
                else {
                    "pid": contained[0].pid,
                    "process_start_token": contained[0].process_start_token,
                    "contained": True,
                    "live": process is not None and process.poll() is None,
                }
            ),
            "process_integrity_error": process_integrity_error,
            "placement": {
                "family": self.configuration.placement_plan["placement_family"],
                "mode": self.configuration.placement_plan["mode"],
                "primary_device": self.configuration.placement_plan["primary_device"],
                "gpu_uuids": list(self.configuration.gpu_uuids),
            },
            "loaded": None if health is None else health["loaded"],
            "health_status": None if health is None else health["status"],
            "health_error_type": health_error,
            "active_invocation": None if active is None else active.as_dict(),
            "operations": [item.as_dict() for item in runtime.operations],
            "resource_lease": self._resource_status(),
            "memory_estimate": self._cold_memory_estimate,
            "weighted_runtime_qualified": False,
        }

    def validate_mode_prerequisites(self, *, mode: str, timeout_seconds: float = 5.0) -> None:
        """Refuse missing ACE components before cancellation-clear or inference."""
        native_tasks = {"extract", "lego", "complete", "vocal_to_bgm"}
        tasks = {"extract": "extract", "lego": "lego", "complete": "complete", "vocal_to_bgm": "complete",
                 "audio_to_audio": "cover", "cover": "cover", "edit": "cover",
                 "repaint": "repaint", "extend": "repaint"}
        lm_modes = {"simple", "create_sample", "format_sample", "understand"}
        lora_modes = {"lyric2vocal", "text2samples"}
        if self.configuration.engine_id != "ace_step" or mode not in tasks.keys() | lm_modes | lora_modes:
            return
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 0 < timeout_seconds <= 7200:
            raise ValueError("ACE state timeout must be within (0, 7200]")
        deadline = time.monotonic() + min(5.0, timeout_seconds)
        if not self._operation_lock.acquire(timeout=min(5.0, timeout_seconds)):
            raise OmniPrivateWorkerConflict("ACE worker is busy; retry the mode check")
        try:
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state != "loaded":
                raise OmniPrivateWorkerConflict("ACE worker must be loaded before checking mode prerequisites")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise OmniPrivateWorkerUnavailable("ACE mode check deadline expired")
            state = self._client.get("/ace_step/state", timeout_seconds=remaining)
            if state.get("model_variant") != self.configuration.variant_id or state.get("model_loaded") is not True:
                raise OmniPrivateWorkerProtocolError("ACE component state identity differs from the loaded worker")
            if mode in tasks:
                supported = state.get("model_supported_tasks")
                if not isinstance(supported, list) or len(supported) > 32 or any(not isinstance(t, str) for t in supported):
                    raise OmniPrivateWorkerProtocolError("ACE supported-task state is invalid")
                if tasks[mode] not in supported or (mode in native_tasks and state.get("model_format") != "native"):
                    requirement = "a native base checkpoint" if mode in native_tasks else "a checkpoint"
                    raise ValueError(f"ACE mode {mode} requires {requirement} supporting {tasks[mode]}; choose and load a compatible variant")
            if mode in lm_modes:
                if type(state.get("lm_ready")) is not bool:
                    raise OmniPrivateWorkerProtocolError("ACE LM readiness is unavailable; update the worker runtime")
                if not state["lm_ready"]:
                    raise ValueError(f"ACE mode {mode} requires a ready 5Hz language model; load an installed LM variant")
            if mode in lora_modes:
                ready = state.get("mode_lora_ready")
                if not isinstance(ready, Mapping) or type(ready.get(mode)) is not bool:
                    raise OmniPrivateWorkerProtocolError("ACE mode-adapter readiness is unavailable; update the worker runtime")
                if not ready[mode]:
                    raise ValueError(f"ACE mode {mode} requires its available installed or attached mode adapter; this worker cannot run it")
        finally:
            self._operation_lock.release()

    def audio_lab_state(self, *, timeout_seconds: float = 10.0) -> Mapping[str, Any]:
        """Read one bounded, path-free projection of the loaded Audio Lab state."""

        if self.configuration.engine_id != "audio_lab":
            raise OmniPrivateWorkerUnsupported(
                "audio_lab_state is available only for an Audio Lab worker"
            )
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0 < float(timeout_seconds) <= 7_200
        ):
            raise ValueError("state timeout must be within (0, 7200]")
        state_deadline_ns = time.monotonic_ns() + max(
            1, int(float(timeout_seconds) * 1_000_000_000)
        )
        # The worker operation lock is never held by the application operation
        # authority.  State reads therefore cannot invert the durable-store lock.
        with self._operation_lock:
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state != "loaded":
                raise OmniPrivateWorkerConflict(
                    "Audio Lab worker must be loaded before reading component state"
                )
            self._renew_resources()
            remaining = (state_deadline_ns - time.monotonic_ns()) / 1e9
            if remaining <= 0:
                raise OmniPrivateWorkerUnavailable(
                    "Audio Lab state deadline expired before the private read"
                )
            observed = self._client.get(
                "/audio_lab/state",
                timeout_seconds=min(10.0, remaining),
            )

        def component(value: Any, field: str) -> Mapping[str, Any] | None:
            if value is None:
                return None
            if not isinstance(value, Mapping):
                raise OmniPrivateWorkerProtocolError(
                    f"Audio Lab {field} state must be an object or null"
                )
            variant_id = value.get("variant_id")
            try:
                normalized_variant = _variant_identifier(variant_id)
            except (TypeError, ValueError) as exc:
                raise OmniPrivateWorkerProtocolError(
                    f"Audio Lab {field} state has an invalid variant identity"
                ) from exc
            return {"variant_id": normalized_variant}

        sa = component(observed.get("sa"), "sa")
        if sa is not None:
            # Older transferred workers omitted this; do not guess their backend.
            raw_format = observed["sa"].get("format")
            if raw_format not in {None, "native", "diffusers"}:
                raise OmniPrivateWorkerProtocolError("Audio Lab state has an invalid format")
            raw_sample_rate = observed["sa"].get("sample_rate")
            raw_max_duration = observed["sa"].get("max_duration_s")
            raw_samplers = observed["sa"].get("valid_samplers")
            if (
                isinstance(raw_sample_rate, bool)
                or not isinstance(raw_sample_rate, int)
                or not 8_000 <= raw_sample_rate <= 192_000
            ):
                raise OmniPrivateWorkerProtocolError(
                    "Audio Lab state has an invalid sample rate"
                )
            if (
                isinstance(raw_max_duration, bool)
                or not isinstance(raw_max_duration, (int, float))
                or not math.isfinite(float(raw_max_duration))
                or not 1 <= float(raw_max_duration) <= 120
            ):
                raise OmniPrivateWorkerProtocolError(
                    "Audio Lab state has an invalid duration bound"
                )
            if (
                isinstance(raw_samplers, (str, bytes, bytearray))
                or not isinstance(raw_samplers, Sequence)
                or not 1 <= len(raw_samplers) <= 32
            ):
                raise OmniPrivateWorkerProtocolError(
                    "Audio Lab state has an invalid sampler set"
                )
            samplers: list[str] = []
            for raw_sampler in raw_samplers:
                try:
                    sampler = _identifier(raw_sampler, "sampler")
                except (TypeError, ValueError) as exc:
                    raise OmniPrivateWorkerProtocolError(
                        "Audio Lab state has an invalid sampler identity"
                    ) from exc
                if sampler in samplers:
                    raise OmniPrivateWorkerProtocolError(
                        "Audio Lab state has duplicate sampler identities"
                    )
                samplers.append(sampler)
            sa = {
                **dict(sa),
                "format": raw_format,
                "sample_rate": raw_sample_rate,
                "max_duration_s": float(raw_max_duration),
                "valid_samplers": samplers,
            }
        clap = component(observed.get("clap"), "clap")
        cancelled = observed.get("cancelled")
        if not isinstance(cancelled, bool):
            raise OmniPrivateWorkerProtocolError(
                "Audio Lab state has an invalid cancellation flag"
            )
        return {
            "schema_version": OMNI_GENERIC_WORKER_SCHEMA_VERSION,
            "worker_id": self.worker_id,
            "engine_id": "audio_lab",
            "sa": None if sa is None else dict(sa),
            "clap": None if clap is None else dict(clap),
            "cancelled": cancelled,
        }

    @contextmanager
    def ranked_audio_session(
        self, *, timeout_seconds: float
    ) -> Iterator[Mapping[str, Any]]:
        """Exclusively own this worker across one bounded ranked transaction."""

        if self.configuration.engine_id not in {"audio_lab", "ace_step"}:
            raise OmniPrivateWorkerUnsupported(
                "ranked sessions require an Audio Lab or ACE-Step worker"
            )
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0 < float(timeout_seconds) <= 7_200
        ):
            raise ValueError("ranked session timeout must be within (0, 7200]")
        acquired = self._operation_lock.acquire(timeout=float(timeout_seconds))
        if not acquired:
            raise OmniPrivateWorkerConflict(
                "Ranked audio session acquisition timed out"
            )
        try:
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state != "loaded":
                raise OmniPrivateWorkerConflict(
                    "Audio worker must be loaded before ranked generation"
                )
            thread_id = threading.get_ident()
            self._ranked_depth[thread_id] = self._ranked_depth.get(thread_id, 0) + 1
            try:
                yield {
                    "schema_version": OMNI_GENERIC_WORKER_SCHEMA_VERSION,
                    "worker_id": self.worker_id,
                    "engine_id": self.configuration.engine_id,
                    "exclusive": True,
                }
            finally:
                self._ranked_depth[thread_id] -= 1
                if not self._ranked_depth[thread_id]:
                    del self._ranked_depth[thread_id]
        finally:
            self._operation_lock.release()

    def audio_lab_ranked_session(self, *, timeout_seconds: float):
        if self.configuration.engine_id != "audio_lab":
            raise OmniPrivateWorkerUnsupported("Audio Lab ranked session requires an Audio Lab worker")
        return self.ranked_audio_session(timeout_seconds=timeout_seconds)

    @classmethod
    def _load_options(
        cls,
        strategy: str,
        value: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        if strategy == 'native_yue2':
            from .yue2_native import validate_load_options
            return validate_load_options(dict(value) if isinstance(value, Mapping) else {} if value is None else value)
        if strategy == 'native_groova_music':
            from .groova_music_worker import validate_load_options
            return validate_load_options(dict(value) if isinstance(value, Mapping) else {} if value is None else value)
        if value is None:
            options: dict[str, Any] = {}
        elif isinstance(value, Mapping):
            options = dict(value)
        else:
            raise TypeError("Omni load options must be an object")
        unknown = set(options) - cls._LOAD_OPTION_FIELDS
        if unknown:
            raise ValueError(f"unknown Omni load option: {sorted(unknown)[0]}")
        if strategy == "standard" and options:
            raise ValueError("standard Omni workers do not accept load options")
        allowed = {
            "ace_step": {
                "vae_variant",
                "bf16",
                "cpu_offload",
                "int8",
                "torch_compile",
                "load_lm",
                "lm_variant",
                "lm_device",
                "lm_backend",
            },
            "audio_lab": {
                "vae_variant",
                "load_clap",
                "clap_variant",
            },
            "standard": set(),
        }[strategy]
        unexpected = set(options) - allowed
        if unexpected:
            raise ValueError(
                f"load option {sorted(unexpected)[0]} is invalid for {strategy}"
            )
        for field in (
            "bf16",
            "cpu_offload",
            "int8",
            "torch_compile",
            "load_lm",
            "load_clap",
        ):
            if field in options and not isinstance(options[field], bool):
                raise TypeError(f"{field} must be boolean")
        for field in (
            "vae_variant",
            "lm_variant",
            "lm_device",
            "clap_variant",
        ):
            if field in options and options[field] is not None:
                if field == "lm_device":
                    if not isinstance(options[field], str) or not re.fullmatch(r"cpu|cuda(?::[0-9]{1,2})?", options[field]):
                        raise ValueError("LM device must be cpu or a worker-local CUDA device")
                else:
                    _variant_identifier(options[field])
        if options.get("lm_backend") not in (None, "pt", "vllm"):
            raise ValueError("lm_backend must be pt or vllm")
        if options.get("load_lm") and not options.get("lm_variant"):
            raise ValueError("load_lm requires lm_variant")
        if options.get("load_clap") and not options.get("clap_variant"):
            raise ValueError("load_clap requires clap_variant")
        _encode_json(options, maximum_bytes=32 * 1024)
        return options

    def load(self, options: Mapping[str, Any] | None = None, *,
             cancelled: Callable[[], bool] | None = None,
             deadline_monotonic_ns: int | None = None) -> Mapping[str, Any]:
        if cancelled is not None and not callable(cancelled):
            raise TypeError("Load cancellation must be callable")
        if deadline_monotonic_ns is not None and (type(deadline_monotonic_ns) is not int or deadline_monotonic_ns <= 0):
            raise ValueError("Load deadline must be a positive monotonic timestamp")

        def check_before_dispatch():
            if ((cancelled is not None and cancelled()) or (deadline_monotonic_ns is not None
                    and time.monotonic_ns() >= deadline_monotonic_ns)):
                raise OmniPrivateWorkerCancelledBeforeEffect("Omni load cancelled or expired before private allocation")

        check_before_dispatch()
        runtime = self.configuration.runtime_definition
        normalized = self._load_options(runtime.load_strategy, options)
        if runtime.engine_id == 'yue2':
            from .yue2_native import adapter_paths
            adapter_paths(self.state_root, normalized)
        with self._operation_lock:
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state != "ready":
                raise OmniPrivateWorkerConflict("Omni worker must be ready before load")
            self._renew_resources()
            with self._resource_lock:
                receipt = self._resource_receipt
            if receipt is None:
                raise OmniPrivateWorkerConflict("Omni load has no active resource lease")
            if self._cold_memory_estimator is not None and (
                dict(self._cold_memory_estimator()) != self._cold_memory_estimate
            ):
                raise OmniPrivateWorkerConflict("Standalone model content or cold estimate changed; stop and restart this worker")
            wait_deadline = time.monotonic() + 15.0
            retry_delay = 0.25
            last_refusal = None
            admission_attempts = 0
            while True:
                check_before_dispatch()
                if last_refusal is not None and time.monotonic() >= wait_deadline:
                    raise OmniPrivateWorkerUnavailable(str(last_refusal)) from last_refusal
                current = self.worker_lifecycle.get(self.worker_id)
                if current is None or current.state != "ready" or current.generation != snapshot.generation:
                    raise OmniPrivateWorkerConflict("Omni worker changed while waiting for cold admission")
                try:
                    admission_attempts += 1
                    load_phase = self.resource_broker.acquire_model_load(
                        receipt, now_ns=max(time.time_ns(), 1), required_ram_bytes=self._cold_ram_bytes)
                    break
                except GlobalResourceLeaseRejected as error:
                    # The exact cold phase refused before any native dispatch.
                    # Never retry ownership, configuration or post-dispatch errors.
                    if (not str(error).startswith("host_pressure_") or admission_attempts >= 4
                            or time.monotonic() >= wait_deadline):
                        raise OmniPrivateWorkerUnavailable(str(error)) from error
                    last_refusal = error
                    retry_at = min(wait_deadline, time.monotonic() + retry_delay)
                    retry_delay = min(2.0, retry_delay * 2)
                    while time.monotonic() < retry_at:
                        check_before_dispatch()
                        time.sleep(min(0.05, max(0.0, retry_at - time.monotonic())))
            try:
                check_before_dispatch()
                self._transition("loading")
                check_before_dispatch()
            except BaseException:
                # No native call was made. Reconcile the exact state before
                # releasing its phase; a failed reconciliation retains the gate.
                current = self.worker_lifecycle.get(self.worker_id)
                if current is not None and current.generation == snapshot.generation and current.state == "loading":
                    self._transition("ready")
                self.resource_broker.release_model_load(receipt, load_phase)
                raise
            try:
                results: list[Mapping[str, Any]] = [
                    self._client.post(
                        "/load",
                        normalized if runtime.engine_id in {'yue2', 'groova_music'} else {},
                        timeout_seconds=7_200,
                    )
                ]
                if runtime.load_strategy == "ace_step":
                    results.append(
                        self._client.post(
                            "/ace_step/load_model",
                            {
                                "model_variant": self.configuration.variant_id,
                                "vae_variant": normalized.get("vae_variant"),
                                "bf16": normalized.get("bf16", True),
                                "cpu_offload": normalized.get("cpu_offload", False),
                                "int8": normalized.get("int8", False),
                                "torch_compile": normalized.get("torch_compile", False),
                            },
                            timeout_seconds=7_200,
                        )
                    )
                    if normalized.get("load_lm"):
                        results.append(
                            self._client.post(
                                "/ace_step/load_lm",
                                {
                                    "lm_variant": normalized["lm_variant"],
                                    "lm_device": normalized.get("lm_device"),
                                    "backend": normalized.get("lm_backend"),
                                },
                                timeout_seconds=7_200,
                            )
                        )
                elif runtime.load_strategy == "audio_lab":
                    results.append(
                        self._client.post(
                            "/audio_lab/load_sa",
                            {
                                "sa_variant": self.configuration.variant_id,
                                "vae_variant": normalized.get("vae_variant"),
                            },
                            timeout_seconds=7_200,
                        )
                    )
                    if normalized.get("load_clap"):
                        results.append(
                            self._client.post(
                                "/audio_lab/load_clap",
                                {"clap_variant": normalized["clap_variant"]},
                                timeout_seconds=7_200,
                            )
                        )
                self._transition("loaded")
                self._model_epoch += 1
                self.resource_broker.release_model_load(receipt, load_phase)
            except BaseException:
                # A timeout is not evidence that model allocation stopped.
                self._degrade("worker.load_failed")
                raise
        self._emit(
            level="INFO",
            event_type="omni.worker.load.completed",
            message="Generic Omni worker load completed.",
            details={"load_strategy": runtime.load_strategy},
            outcome="succeeded",
            durable=True,
        )
        return {
            "worker_id": self.worker_id,
            "engine_id": self.configuration.engine_id,
            "variant_id": self.configuration.variant_id,
            "loaded": True,
            "stage_count": len(results),
            "weighted_runtime_qualified": False,
        }

    def unload(self) -> Mapping[str, Any]:
        runtime = self.configuration.runtime_definition
        with self._operation_lock:
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state in _TERMINAL_STATES:
                raise OmniPrivateWorkerConflict("Omni worker is not active")
            health = self._health_checked()
            if health["loaded"] is False and snapshot.state == "ready":
                return {
                    "worker_id": self.worker_id,
                    "unloaded": True,
                    "replayed": True,
                }
            if snapshot.state == "degraded":
                self._transition("draining")
            elif snapshot.state != "loaded":
                raise OmniPrivateWorkerConflict(
                    "Omni worker must be loaded before unload"
                )
            self._model_epoch += 1  # waiting requests must not cross an unload/reload
            self._transition("unloading")
            self._renew_resources()
            try:
                if health["loaded"] is True:
                    if runtime.load_strategy == "ace_step":
                        self._client.post(
                            "/ace_step/unload",
                            {"component": "all"},
                            timeout_seconds=600,
                        )
                    elif runtime.load_strategy == "audio_lab":
                        self._client.post(
                            "/audio_lab/unload",
                            {"component": "all"},
                            timeout_seconds=600,
                        )
                self._client.post("/unload", {}, timeout_seconds=600)
                post_health = self._health_checked()
                if post_health.get("loaded") is not False:
                    raise OmniPrivateWorkerError(
                        "Omni worker still reports loaded after unload"
                    )
                self._transition("ready")
            except BaseException:
                self._degrade("worker.unload_failed")
                raise
        release_empty_workload_cache()
        self._emit(
            level="INFO",
            event_type="omni.worker.unload.completed",
            message="Generic Omni worker unload completed.",
            details={"load_strategy": runtime.load_strategy},
            outcome="succeeded",
            durable=True,
        )
        return {"worker_id": self.worker_id, "unloaded": True, "replayed": False}

    def ace_step_loras(self) -> Mapping[str, Any]:
        """Read the bounded LoRA stack of one loaded ACE-Step worker."""

        if self.configuration.engine_id != "ace_step":
            raise OmniPrivateWorkerUnsupported(
                "ACE-Step LoRA controls require an ace_step worker"
            )
        with self._operation_lock:
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state != "loaded":
                raise OmniPrivateWorkerConflict(
                    "ACE-Step worker must be loaded before LoRA inspection"
                )
            return {
                "worker_id": self.worker_id,
                **_public_ace_lora_state(
                    self._client.get(
                        "/ace_step/lora/list",
                        timeout_seconds=30,
                    )
                ),
            }

    def ace_step_lora_attach(
        self,
        name: str,
        *,
        multiplier: float = 1.0,
        adapter_file: str | None = None,
    ) -> Mapping[str, Any]:
        """Attach one already-installed, named LoRA under worker/H2 ownership."""

        if self.configuration.engine_id != "ace_step":
            raise OmniPrivateWorkerUnsupported(
                "ACE-Step LoRA controls require an ace_step worker"
            )
        selected_name = _ace_lora_name(name)
        selected_adapter = _ace_lora_adapter(adapter_file)
        if isinstance(multiplier, bool) or not isinstance(multiplier, (int, float)):
            raise TypeError("ACE-Step LoRA multiplier must be a number")
        selected_multiplier = float(multiplier)
        if not math.isfinite(selected_multiplier) or not -2.0 <= selected_multiplier <= 2.0:
            raise ValueError("ACE-Step LoRA multiplier is outside [-2, 2]")
        with self._operation_lock:
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state != "loaded":
                raise OmniPrivateWorkerConflict(
                    "ACE-Step worker must be loaded before LoRA attachment"
                )
            current = _public_ace_lora_state(
                self._client.get("/ace_step/lora/list", timeout_seconds=30)
            )
            if len(current["loras"]) >= 64:
                raise OmniPrivateWorkerConflict(
                    "ACE-Step LoRA stack reached its entry bound"
                )
            self._renew_resources()
            result = _public_ace_lora_state(
                self._client.post(
                    "/ace_step/lora/attach",
                    {
                        "name": selected_name,
                        "multiplier": selected_multiplier,
                        "adapter_file": selected_adapter,
                    },
                    timeout_seconds=600,
                )
            )
        self._emit(
            level="INFO",
            event_type="omni.worker.ace_step_lora.attached",
            message="Attached one installed ACE-Step LoRA.",
            details={
                "lora_name": selected_name,
                "adapter_file_selected": selected_adapter is not None,
                "lora_count": len(result["loras"]),
            },
            outcome="succeeded",
            durable=True,
        )
        return {"worker_id": self.worker_id, **result}

    def ace_step_lora_detach(self, name: str) -> Mapping[str, Any]:
        """Detach one exact named LoRA from a loaded ACE-Step worker."""

        if self.configuration.engine_id != "ace_step":
            raise OmniPrivateWorkerUnsupported(
                "ACE-Step LoRA controls require an ace_step worker"
            )
        selected_name = _ace_lora_name(name)
        with self._operation_lock:
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state != "loaded":
                raise OmniPrivateWorkerConflict(
                    "ACE-Step worker must be loaded before LoRA detachment"
                )
            self._renew_resources()
            result = _public_ace_lora_state(
                self._client.post(
                    "/ace_step/lora/detach",
                    {"name": selected_name},
                    timeout_seconds=600,
                )
            )
        self._emit(
            level="INFO",
            event_type="omni.worker.ace_step_lora.detached",
            message="Detached one exact ACE-Step LoRA.",
            details={
                "lora_name": selected_name,
                "lora_count": len(result["loras"]),
            },
            outcome="succeeded",
            durable=True,
        )
        return {"worker_id": self.worker_id, **result}

    @staticmethod
    def _invocation_payload(
        operation: OmniWorkerOperationDefinition,
        runtime: OmniWorkerEngineRuntimeDefinition,
        value: Mapping[str, Any],
        *,
        invocation_id: str,
        streaming: bool,
    ) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise TypeError("Omni invocation payload must be an object")
        payload = dict(value)
        _encode_json(
            payload,
            maximum_bytes=MAX_OMNI_WORKER_REQUEST_BYTES,
            forbid_transport_fields=True,
        )
        missing = [
            field
            for field in operation.required_fields
            if field not in payload or payload[field] in (None, "", [])
        ]
        if missing:
            raise ValueError(f"Omni invocation requires field {missing[0]}")
        for field in runtime.unsupported_input_fields:
            if payload.get(field) not in (None, "", [], {}):
                raise OmniPrivateWorkerUnsupported(
                    f"{runtime.engine_id} input field {field} is not wired by the transferred worker"
                )
        if streaming or runtime.engine_id in {"yue2", "groova_music"}:
            payload["job_id"] = invocation_id
        return payload

    @contextmanager
    def _invocation_admission(self, invocation_id, deadline_ns, cancel_check, pre_effect_check=None):
        """Own a bounded pre-effect wait; cleanup can still obtain the worker."""
        cancelled = threading.Event()
        with self._active_lock:
            if invocation_id in self._invocation_cancels or len(self._invocation_cancels) >= 16:
                raise OmniPrivateWorkerConflict("Omni invocation is already pending or the wait limit is full")
            self._invocation_cancels[invocation_id] = cancelled

        def is_cancelled():
            return cancelled.is_set() or (cancel_check is not None and cancel_check())

        def check_wait():
            if is_cancelled():
                raise OmniPrivateWorkerCancelledBeforeEffect("Omni invocation cancelled while waiting for resources")
            if time.monotonic_ns() >= deadline_ns:
                raise OmniPrivateWorkerResourceDeferred("host_pressure_deadline: no private inference started")

        try:
            epoch = self._model_epoch
            initial = self.worker_lifecycle.get(self.worker_id)
            wait_until = min(deadline_ns, time.monotonic_ns() + int(RESOURCE_WAIT_SECONDS * 1e9))
            while True:
                check_wait()
                remaining = max(0, (deadline_ns - time.monotonic_ns()) / 1e9)
                if not self._operation_lock.acquire(timeout=min(0.05, remaining)):
                    continue
                try:
                    check_wait()
                    current = self.worker_lifecycle.get(self.worker_id)
                    if (initial is None or current is None or current.state != "loaded"
                            or current.generation != initial.generation or self._model_epoch != epoch):
                        raise OmniPrivateWorkerResourceDeferred(
                            "host_pressure_worker_changed: worker unloaded or changed while waiting; inspect before retrying")
                    self._renew_resources()
                    with self._resource_lock:
                        receipt = self._resource_receipt
                    if receipt is None:
                        raise OmniPrivateWorkerConflict("Omni invocation has no active resource lease")
                    if pre_effect_check is not None:
                        pre_effect_check()
                    check_wait()
                    pressure = self.resource_broker.effect_headroom(receipt)
                    check_wait()
                    if pressure is None:
                        yield is_cancelled
                        return
                    # Ranked transactions already own an outer reentrant lock.
                    # Return a no-effect stage refusal instead of sleeping with it.
                    if self._ranked_depth.get(threading.get_ident(), 0):
                        raise OmniPrivateWorkerResourceDeferred(pressure)
                finally:
                    self._operation_lock.release()
                if time.monotonic_ns() >= wait_until:
                    raise OmniPrivateWorkerResourceDeferred(pressure)
                next_probe = min(wait_until, time.monotonic_ns() + 1_000_000_000)
                while time.monotonic_ns() < next_probe:
                    check_wait()
                    cancelled.wait(min(0.05, max(0, (next_probe - time.monotonic_ns()) / 1e9)))
        finally:
            with self._active_lock:
                if self._invocation_cancels.get(invocation_id) is cancelled:
                    self._invocation_cancels.pop(invocation_id)

    def invoke(
        self,
        *,
        invocation_id: str,
        mode: str,
        payload: Mapping[str, Any],
        streaming: bool = False,
        timeout_seconds: float = 7_200,
        cancel_check: Callable[[], bool] | None = None,
        result_sink: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> Mapping[str, Any]:
        normalized_invocation = _invocation_id(invocation_id)
        if not isinstance(streaming, bool):
            raise TypeError("streaming must be boolean")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0 < float(timeout_seconds) <= 7_200
        ):
            raise ValueError("timeout_seconds must be within (0, 7200]")
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable")
        if result_sink is not None and not callable(result_sink):
            raise TypeError("result_sink must be callable")
        invocation_deadline_ns = time.monotonic_ns() + max(
            1, int(float(timeout_seconds) * 1_000_000_000)
        )
        runtime = self.configuration.runtime_definition
        operation = runtime.operation(mode)
        if not operation.supported:
            raise OmniPrivateWorkerUnsupported(
                operation.unsupported_reason or "Omni operation is unsupported"
            )
        if streaming and operation.stream_route is None:
            raise OmniPrivateWorkerUnsupported(
                f"engine {runtime.engine_id} mode {operation.mode} does not stream"
            )
        request_payload = self._invocation_payload(
            operation,
            runtime,
            payload,
            invocation_id=normalized_invocation,
            streaming=streaming,
        )
        def remaining_timeout(*, maximum: float | None = None) -> float:
            remaining = (invocation_deadline_ns - time.monotonic_ns()) / 1e9
            if remaining <= 0:
                raise OmniPrivateWorkerUnavailable(
                    "Omni invocation deadline expired before private inference"
                )
            return remaining if maximum is None else min(maximum, remaining)

        def validate_loaded_mode():
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state != "loaded":
                raise OmniPrivateWorkerConflict(
                    "Omni worker must be loaded before invoke"
                )
            with self._active_lock:
                if self._active_invocation is not None:
                    raise OmniPrivateWorkerConflict(
                        "Omni worker already owns an invocation"
                    )
            try:
                self.validate_mode_prerequisites(
                    mode=operation.mode, timeout_seconds=remaining_timeout(maximum=5.0),
                )
            except (OmniPrivateWorkerProtocolError, OmniPrivateWorkerUnavailable,
                    OmniPrivateWorkerConflict) as error:
                note_failure("omni.prerequisites_unverified",
                             "An Omni mode's prerequisites could not be verified before generation, so the "
                             "request was refused.",
                             component="omni_private_worker", error=error,
                             code="omni.mode_prerequisites_unverified",
                             correlation={"worker_id": self.worker_id, "engine_id": self.configuration.engine_id,
                                          "invocation_id": normalized_invocation},
                             log=self.operation_log, mode=operation.mode)
                # This read-only boundary precedes cancellation-clear, active
                # invocation publication and inference. Never apply this
                # classification to failures after that boundary.
                raise OmniPrivateWorkerPrerequisiteRejected(
                    "Mode prerequisites could not be verified before generation. "
                    "Check the loaded components and update the worker runtime "
                    "if readiness fields are unavailable, then check again."
                ) from None
            # Validate loaded controls under the same lock as invocation. A bad
            # request must not reach inference or degrade a healthy loaded worker.
            if runtime.engine_id == 'yue2':
                validated = self._client.post('/yue2/validate',
                    {**request_payload, '_plan_only': operation.mode == 'plan'},
                    timeout_seconds=remaining_timeout(maximum=10.0))
                if validated.get('valid') is not True:
                    raise ValueError('YuE2 request could not be validated before generation')
            if runtime.engine_id == 'groova_music':
                validated = self._client.post('/groova_music/validate',
                    dict(request_payload),
                    timeout_seconds=remaining_timeout(maximum=10.0))
                if validated.get('valid') is not True:
                    raise ValueError('GroovaMusic request could not be validated before generation')
            if runtime.engine_id == "audio_lab" and operation.mode in {
                "generate", "audio_to_audio", "inpaint", "unconditional",
            }:
                state = self.audio_lab_state(
                    timeout_seconds=remaining_timeout(maximum=5.0),
                )
                sa = state.get("sa")
                if not isinstance(sa, Mapping):
                    raise ValueError("Stable Audio must be loaded before generation")
                if sa.get("format") == "diffusers":
                    for field in ("sampler", "sigma_min", "sigma_max", "init_noise_level"):
                        if request_payload.get(field) is not None:
                            raise ValueError(
                                f"request.{field} requires a native Stable Audio model; "
                                "the loaded model uses Diffusers. Omit this control."
                            )
                sampler = request_payload.get("sampler")
                if sampler is not None and sampler not in sa["valid_samplers"]:
                    raise ValueError("request.sampler is not valid for the loaded Stable Audio model")
                duration = request_payload.get("duration_s", 10.0)
                if duration > sa["max_duration_s"]:
                    raise ValueError("request.duration_s exceeds the loaded Stable Audio model limit")
        with self._invocation_admission(
            normalized_invocation, invocation_deadline_ns, cancel_check, validate_loaded_mode,
        ) as cancel_check:
            active = OmniActiveInvocation(
                normalized_invocation,
                operation.mode,
                streaming,
                max(time.time_ns(), 1),
            )
            active_published = False
            # Ranked composition supplies a durable cancellation fence. Publish
            # the exact invocation before clearing stale native cancellation so
            # every concurrent cancel either sees this invocation or is caught
            # by the post-clear fence before inference can begin.
            if cancel_check is not None:
                with self._active_lock:
                    self._active_invocation = active
                active_published = True
            private_effect_started = False
            try:
                if cancel_check():
                    raise OmniPrivateWorkerCancelledBeforeEffect("Omni invocation cancelled before private inference")
                if runtime.cancel_clear_route is not None:
                    self._client.post(
                        runtime.cancel_clear_route,
                        {},
                        timeout_seconds=remaining_timeout(maximum=10.0),
                    )
                if cancel_check is not None and cancel_check():
                    raise OmniPrivateWorkerCancelledBeforeEffect(
                        "Omni invocation was cancelled before private inference"
                    )
                route_timeout = remaining_timeout()
                if not active_published:
                    with self._active_lock:
                        self._active_invocation = active
                    active_published = True
                self._transition("busy")
                route = operation.stream_route if streaming else operation.route
                if route is None:
                    raise OmniPrivateWorkerUnsupported(
                        "Omni operation route is unavailable"
                    )
                private_effect_started = True
                if streaming:
                    result = self._client.stream(
                        route,
                        request_payload,
                        timeout_seconds=route_timeout,
                    )
                else:
                    result = self._client.post(
                        route,
                        request_payload,
                        timeout_seconds=route_timeout,
                    )
                self._transition("loaded")
            except OmniPrivateWorkerCancelledBeforeEffect:
                raise
            except BaseException:
                if private_effect_started:
                    self._degrade("worker.invoke_failed")
                raise
            finally:
                if active_published:
                    with self._active_lock:
                        if self._active_invocation == active:
                            self._active_invocation = None
        if result_sink is not None:
            result_sink(result)
        self._emit(
            level="INFO",
            event_type="omni.worker.invoke.completed",
            message="Generic Omni worker invocation completed.",
            details={
                "invocation_id": normalized_invocation,
                "mode": operation.mode,
                "streaming": streaming,
                "response_fields": sorted(result),
            },
            outcome="succeeded",
            durable=True,
        )
        return {
            "worker_id": self.worker_id,
            "invocation_id": normalized_invocation,
            "mode": operation.mode,
            "streaming": streaming,
            "result": dict(result),
        }

    def abort(self, invocation_id: str) -> Mapping[str, Any]:
        normalized = _invocation_id(invocation_id)
        runtime = self.configuration.runtime_definition
        with self._active_lock:
            active = self._active_invocation
            pending = self._invocation_cancels.get(normalized)
            if pending is not None:
                pending.set()
                if active is None or active.invocation_id != normalized:
                    return {"worker_id": self.worker_id, "invocation_id": normalized,
                            "abort_requested": False, "cancelled_before_effect": True}
        if active is None or active.invocation_id != normalized:
            raise OmniPrivateWorkerConflict(
                "invocation is not the exact active Omni operation"
            )
        if runtime.abort_strategy == "stream" and active.streaming:
            result = self._client.post(
                "/abort", {"job_id": normalized}, timeout_seconds=10
            )
        elif runtime.abort_strategy == "ace_step":
            result = self._client.post("/ace_step/cancel", {}, timeout_seconds=10)
        elif runtime.abort_strategy == "audio_lab":
            result = self._client.post("/audio_lab/cancel", {}, timeout_seconds=10)
        elif runtime.abort_strategy == "native_yue2":
            result = self._client.post("/yue2/cancel", {"job_id": normalized}, timeout_seconds=10)
            if result.get("child_exited") is not True:
                raise OmniPrivateWorkerUnavailable("YuE2 native child has not exited; resources remain reserved")
        elif runtime.abort_strategy == "native_groova_music":
            result = self._client.post("/groova_music/cancel", {"job_id": normalized}, timeout_seconds=10)
            if result.get("child_exited") is not True:
                raise OmniPrivateWorkerUnavailable("GroovaMusic child has not exited; resources remain reserved")
        else:
            raise OmniPrivateWorkerUnsupported(
                "the exact active Omni invocation has no cancellation primitive"
            )
        self._emit(
            level="INFO",
            event_type="omni.worker.abort.requested",
            message="Requested cancellation of the exact active Omni invocation.",
            details={
                "invocation_id": normalized,
                "mode": active.mode,
                "streaming": active.streaming,
            },
            outcome="accepted",
            durable=True,
        )
        return {
            "worker_id": self.worker_id,
            "invocation_id": normalized,
            "abort_requested": True,
            "worker_response": dict(result),
        }

    @staticmethod
    def _terminate_unregistered_process(
        process: subprocess.Popen[str] | None,
    ) -> bool:
        if process is None or process.poll() is not None:
            return True
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                return False
        return process.poll() is not None

    def _cleanup_stopped_offload(self) -> None:
        # Only this exact worker's private directory, after confirmed process death.
        folder = self.worker_run_root / "offload"
        expected = self.run_root / "engines" / "omni" / "generic" / self.worker_id / "offload"
        if folder.absolute() != expected.absolute() or folder.resolve() != expected.absolute():
            raise OmniPrivateWorkerConflict("Owned offload directory is redirected")
        if folder.is_symlink():
            raise OmniPrivateWorkerConflict("Owned offload directory is redirected")
        if folder.exists():
            shutil.rmtree(folder)

    def stop(self, *, raise_on_survivors: bool = True) -> Mapping[str, Any]:
        if not isinstance(raise_on_survivors, bool):
            raise TypeError("raise_on_survivors must be boolean")
        with self._lifecycle_lock:
            heartbeat = self._heartbeat
            self._heartbeat = None
            lifecycle_error: str | None = None
            if heartbeat is not None:
                try:
                    heartbeat.stop()
                except PrivateWorkerError as error:
                    lifecycle_error = f"{type(error).__name__}: {str(error)[:512]}"
            active = self.active_invocation
            if active is not None:
                try:
                    self.abort(active.invocation_id)
                except OmniPrivateWorkerError:
                    pass
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is not None and snapshot.state != "stopped":
                try:
                    self.worker_lifecycle.stop_worker(
                        self.worker_id, observed_at_ns=max(time.time_ns(), 1)
                    )
                except Exception as error:
                    lifecycle_error = f"{type(error).__name__}: {str(error)[:512]}"
            for record in self.containment.active(
                component_id=self.configuration.component_id
            ):
                self.containment.stop_exact(
                    record, observed_at_ns=max(time.time_ns(), 1)
                )
            process_clean = self._terminate_unregistered_process(self._process)
            survivors = self.containment.active(
                component_id=self.configuration.component_id
            )
            offload_clean = False
            if not survivors and process_clean:
                try:
                    self._cleanup_stopped_offload()
                    offload_clean = True
                except Exception as error:
                    lifecycle_error = f"Owned offload cleanup failed ({type(error).__name__})"
                latest = self.worker_lifecycle.get(self.worker_id)
                if latest is not None and not latest.cleanup_verified and offload_clean:
                    try:
                        self._worker_snapshot = self.worker_lifecycle.complete_stop(
                            self.worker_id,
                            expected_generation=latest.generation,
                            command_id=(
                                f"omni-clean-stop-{self.configuration.instance_id}-"
                                f"{latest.generation}-{time.time_ns()}"
                            ),
                            observed_at_ns=max(time.time_ns(), 1),
                            cleanup_verified=True,
                        )
                        lifecycle_error = None
                    except Exception:
                        if lifecycle_error is None:
                            lifecycle_error = "private-worker cleanup commit failed"
                try:
                    self._release_resources_after_process_stop()
                except Exception as error:
                    self._resource_release_error = (
                        f"{type(error).__name__}: {str(error)[:512]}"
                    )
                    if raise_on_survivors:
                        raise OmniPrivateWorkerConflict(
                            "Omni resource ownership survived worker shutdown"
                        ) from error
                self._contained_record = None
                self._process = None
                self.process_record_path.unlink(missing_ok=True)
                if self._log_stream is not None:
                    self._log_stream.close()
                    self._log_stream = None
                self._engine_log.stop_best_effort()
                release_empty_workload_cache()
            latest = self.worker_lifecycle.get(self.worker_id)
            lifecycle_clean = latest is None or (
                latest.state == "stopped" and latest.cleanup_verified
            )
            clean = (
                not survivors
                and process_clean
                and offload_clean
                and self._resource_receipt is None
                and lifecycle_clean
                and lifecycle_error is None
            )
            receipt = {
                "worker_id": self.worker_id,
                "clean": clean,
                "survivor_pids": [item.pid for item in survivors],
                "process_clean": process_clean,
                "lifecycle_clean": lifecycle_clean,
                "lifecycle_error": lifecycle_error,
                "resource_released": self._resource_receipt is None,
            }
            self._emit(
                level="INFO" if clean else "ERROR",
                event_type="omni.worker.stop.completed",
                message="Generic Omni private-worker stop completed.",
                details=receipt,
                outcome="succeeded" if clean else "failed",
                durable=True,
            )
            if not clean and raise_on_survivors:
                raise DistroShutdownIncomplete(
                    "generic Omni worker or resource ownership survived shutdown"
                )
            return receipt


class OmniPrivateWorkerManager:
    """Bounded collision-safe owner of generic Omni private-worker handles."""

    def __init__(
        self,
        *,
        source_root: str | Path,
        state_root: str | Path,
        cache_root: str | Path,
        run_root: str | Path,
        log_root: str | Path,
        containment: DistroProcessContainment,
        worker_lifecycle: PrivateWorkerLifecycleAuthority,
        resource_broker: GlobalResourceBroker,
        resource_owner_instance_id: str,
        python_executable: str | Path = base_interpreter(),
        worker_script: str | Path | None = None,
        operation_log: OperationDebugLog | None = None,
        startup_timeout_seconds: float = 180.0,
        require_linux: bool = True,
    ) -> None:
        if not isinstance(containment, DistroProcessContainment):
            raise TypeError("containment must be DistroProcessContainment")
        if not isinstance(worker_lifecycle, PrivateWorkerLifecycleAuthority):
            raise TypeError("worker_lifecycle must be PrivateWorkerLifecycleAuthority")
        if worker_lifecycle.containment is not containment:
            raise ValueError("worker lifecycle and manager containment must agree")
        if not isinstance(resource_broker, GlobalResourceBroker):
            raise TypeError("resource_broker must be GlobalResourceBroker")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if not isinstance(require_linux, bool):
            raise TypeError("require_linux must be boolean")
        if (
            isinstance(startup_timeout_seconds, bool)
            or not isinstance(startup_timeout_seconds, (int, float))
            or not 0 < float(startup_timeout_seconds) <= 300
        ):
            raise ValueError("startup_timeout_seconds must be within (0, 300]")
        self.source_root = Path(source_root).resolve(strict=False)
        self.state_root = Path(state_root).resolve(strict=False)
        self.cache_root = Path(cache_root).resolve(strict=False)
        self.run_root = Path(run_root).resolve(strict=False)
        self.log_root = Path(log_root).resolve(strict=False)
        self.containment = containment
        self.worker_lifecycle = worker_lifecycle
        self.resource_broker = resource_broker
        self.resource_owner_instance_id = _identifier(
            resource_owner_instance_id, "resource_owner_instance_id"
        )
        self.python_executable = Path(python_executable).resolve(strict=False)
        self.worker_script = worker_script
        self.operation_log = operation_log
        self.startup_timeout_seconds = float(startup_timeout_seconds)
        self.require_linux = require_linux
        self.configuration_root = (
            self.state_root / "engines" / "omni" / "generic-workers"
        )
        self._workers: dict[str, OmniPrivateWorkerSupervisor] = {}
        self._pending: dict[str, OmniWorkerLaunchConfiguration] = {}
        self._lock = threading.RLock()
        self.model_assets = None
        self._asset_mutations: set[str] = set()
        self._retiring: dict[str, OmniPrivateWorkerSupervisor] = {}
        self._audio_lab_config = None

    def _standalone_cold_estimator(self, configuration):
        if configuration.engine_id not in {"anygpt", "qwen_omni_7b", "qwen3_omni", "nemotron_nano_omni"}:
            return None
        def estimate():
            content = self.variant_content(configuration.engine_id, configuration.variant_id)
            if content is None or not content["content_present"]:
                raise OmniPrivateWorkerUnavailable("Standalone model content is incomplete before cold admission")
            config = self._audio_lab_config
            info = config.get_variant(configuration.engine_id, configuration.variant_id)
            path = config.omni_weights_path(configuration.engine_id, info["weights_dir"], state_root=self.state_root)
            # Qwen7 may enable NF4 dynamically below this native-loader budget.
            # Unknown/fallback-to-live VRAM must retain conservative host staging.
            gpu_budget = sum(int(value) for key, value in
                dict(configuration.placement_plan.get("logical_max_memory_mb") or {}).items()
                if str(key).startswith("cuda:"))
            qualified_gptq = (configuration.engine_id == "qwen_omni_7b"
                               and configuration.variant_id == "gptq-int4"
                               and qwen_gptq_publication_qualified(
                                   path=path, state_root=self.state_root, source_root=self.source_root,
                                   worker_script=self.worker_script, lora_asset=configuration.lora_asset))
            direct_policy = (qualified_gptq or configuration.engine_id != "qwen_omni_7b" or
                (gpu_budget >= 28000 and not any(token in info["weights_dir"].lower()
                                                for token in ("awq", "gptq", "int4", "int8"))))
            return standalone_cold_memory_estimate(path, precision=configuration.precision,
                device=configuration.worker_device, minimum_cpu_memory_mb=configuration.cpu_memory_mb,
                qwen_gptq_eager=qualified_gptq,
                direct_gpu=(direct_policy
                            and configuration.engine_id in {"anygpt", "qwen_omni_7b", "qwen3_omni"}
                            and configuration.placement_plan.get("mode") == "single"
                            and configuration.placement_plan.get("allow_cpu") is False
                            and configuration.worker_device.startswith("cuda:")
                            and configuration.placement_plan.get("hf_device_map") == configuration.worker_device))
        return estimate

    def _supervisor(
        self, configuration: OmniWorkerLaunchConfiguration
    ) -> OmniPrivateWorkerSupervisor:
        return OmniPrivateWorkerSupervisor(
            configuration,
            source_root=self.source_root,
            state_root=self.state_root,
            cache_root=self.cache_root,
            run_root=self.run_root,
            log_root=self.log_root,
            containment=self.containment,
            worker_lifecycle=self.worker_lifecycle,
            resource_broker=self.resource_broker,
            resource_owner_instance_id=self.resource_owner_instance_id,
            python_executable=self.python_executable,
            worker_script=self.worker_script,
            operation_log=self.operation_log,
            startup_timeout_seconds=self.startup_timeout_seconds,
            require_linux=self.require_linux,
            cold_memory_estimator=self._standalone_cold_estimator(configuration),
        )

    def _configuration_path(self, worker_id: str) -> Path:
        _identifier(worker_id, "worker_id")
        return self.configuration_root / f"{worker_id}.json"

    def _save_configuration(self, configuration: OmniWorkerLaunchConfiguration) -> None:
        self.configuration_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        encoded = _encode_json(
            configuration.as_dict(), maximum_bytes=128 * 1024
        ).decode("utf-8")
        destination = self._configuration_path(configuration.worker_id)
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.configuration_root,
            prefix=".worker-config.",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.chmod(temporary, 0o600)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def _require_worker(self, worker_id: str) -> OmniPrivateWorkerSupervisor:
        normalized = _identifier(worker_id, "worker_id")
        with self._lock:
            worker = self._workers.get(normalized)
            if normalized in self._retiring:
                raise OmniPrivateWorkerConflict("This worker is stopping; wait for its cleanup result")
        if worker is None:
            raise KeyError("generic Omni worker is not managed in this process")
        return worker

    @contextmanager
    def asset_mutation(self, engine_id):
        # Reserve the engine under start admission's lock, then release the lock
        # during hashing. Other engines and status requests remain responsive.
        with self._lock:
            if (engine_id in self._asset_mutations
                    or any(w.configuration.engine_id == engine_id for w in self._workers.values())
                    or any(c.engine_id == engine_id for c in self._pending.values())):
                raise OmniPrivateWorkerConflict("Stop this engine's workers before changing its assets")
            self._asset_mutations.add(engine_id)
        try:
            yield
        finally:
            with self._lock:
                self._asset_mutations.discard(engine_id)

    def _require_asset(self, engine_id, kind, identity):
        if isinstance(identity, str) and identity.startswith("custom:"):
            if self.model_assets is None:
                raise OmniPrivateWorkerUnavailable("Custom model asset registry is unavailable")
            return self.model_assets.require(engine_id, kind, identity)
        return None

    def variant_content(self, engine_id: str, variant_id: str) -> Mapping[str, Any] | None:
        """Read selected loader content without importing model code or weights."""
        if engine_id == 'minicpm_o' and variant_id.startswith('5_5'):
            component = f'omni.minicpm-o-{variant_id}'
            weights_dirname = _STANDARD_VARIANT_DIRS['minicpm_o'].get(variant_id)
            view = self.state_root / 'component-pack-views' / 'components' / component
            is_gguf = '-gguf-' in variant_id
            gguf_main = {
                '5_5-gguf-q4': 'MiniCPM-o-5_5-Q4_K_M.gguf',
                '5_5-gguf-q3': 'MiniCPM-o-5_5-mix_q3gud_im.gguf',
                '5_5-gguf-q8': 'MiniCPM-o-5_5-Q8_0.gguf',
            }
            gguf_sidecars = (
                'vision/MiniCPM-o-5_5-vision-F16.gguf',
                'audio/MiniCPM-o-5_5-audio-F16.gguf',
                'tts/MiniCPM-o-5_5-tts-F16.gguf',
                'tts/MiniCPM-o-5_5-projector-F16.gguf',
                'token2wav-gguf/causal_hift.gguf',
                'token2wav-gguf/encoder.gguf',
                'token2wav-gguf/flow_extra.gguf',
                'token2wav-gguf/flow_matching.gguf',
                'token2wav-gguf/prompt_cache.gguf',
            )
            present = False
            if weights_dirname and not view.is_symlink() and (view / 'pack-manifest.json').is_file() and not (view / 'pack-manifest.json').is_symlink():
                try:
                    manifest = read_bounded_json(view / 'pack-manifest.json', max_bytes=524_288)
                    files = manifest.get('files') if isinstance(manifest, dict) else None
                    if isinstance(manifest, dict) and manifest.get('entry_id') == component and isinstance(files, list) and len(files) <= 512:
                        prefix = weights_dirname + '/'
                        selected = [
                            row for row in files
                            if isinstance(row, dict) and isinstance(row.get('relative_path'), str)
                            and row['relative_path'].startswith(prefix)
                        ]
                        names = [row['relative_path'] for row in selected]
                        name_set = set(names)
                        if len(names) == len(name_set) and selected:
                            if is_gguf:
                                main_file = gguf_main.get(variant_id)
                                required = {prefix + main_file, *(prefix + s for s in gguf_sidecars)} if main_file else set()
                                ok_shape = bool(required) and required <= name_set
                            else:
                                required = {prefix + 'config.json', prefix + 'model.safetensors.index.json'}
                                ok_shape = required <= name_set
                                if ok_shape:
                                    idx_path = view / prefix / 'model.safetensors.index.json'
                                    if idx_path.is_symlink() or not idx_path.is_file():
                                        ok_shape = False
                                    else:
                                        idx_doc = read_bounded_json(idx_path, max_bytes=2 * 1024 * 1024)
                                        wmap = idx_doc.get('weight_map') if isinstance(idx_doc, dict) else None
                                        shards = {str(v) for v in wmap.values()} if isinstance(wmap, dict) and wmap else set()
                                        ok_shape = bool(shards) and all(
                                            isinstance(s, str) and not Path(s).is_absolute() and '..' not in Path(s).parts
                                            and (prefix + s) in name_set
                                            for s in shards
                                        )
                        else:
                            ok_shape = False
                        present = ok_shape
                        if present:
                            for row in selected:
                                rel = Path(row['relative_path'])
                                target = view / rel
                                if (
                                    rel.is_absolute() or '..' in rel.parts
                                    or not target.resolve(strict=False).is_relative_to(view.resolve(strict=False))
                                    or target.is_symlink() or not target.is_file()
                                    or type(row.get('size_bytes')) is not int or row['size_bytes'] <= 0
                                    or target.stat().st_size != row['size_bytes']
                                ):
                                    present = False
                                    break
                except (OSError, ValueError) as error:
                    note_failure(
                        "omni.variant_content_unreadable",
                        "The MiniCPM-o 5.5 model files could not be read, so the variant is treated as not present.",
                        component="omni_private_worker", error=error, code="omni.minicpm_o_55_content_unreadable",
                        correlation={"engine_id": engine_id, "variant_id": variant_id}, log=self.operation_log,
                    )
                    present = False
            return {
                'content_present': present,
                'variant_id': variant_id,
                'loader_format': 'gguf' if is_gguf else 'native',
                'validation': 'loader_files_present',
            }
        if engine_id == 'groova_music':
            from .groova_music_worker import model_root as groova_model_root, verify_model_files
            try:
                root = groova_model_root(self.state_root, variant_id)
                present = verify_model_files(root)
            except FileNotFoundError:
                present = False  # No pack manifest: GroovaMusic is not installed, which is not a read failure.
            except (OSError, ValueError) as error:
                note_failure("omni.variant_content_unreadable",
                             "The GroovaMusic model files could not be read, so the variant is treated as not present.",
                             component="omni_private_worker", error=error, code="omni.groova_music_content_unreadable",
                             correlation={"engine_id": engine_id}, log=self.operation_log)
                present = False
            return {'content_present': present, 'variant_id': variant_id,
                    'loader_format': 'native', 'validation': 'loader_files_present'}
        if engine_id == 'yue2':
            from .yue2_native import VARIANTS, model_root
            try:
                root = model_root(self.state_root, variant_id)
                required = (VARIANTS[variant_id], 'yue2-vae-f16.gguf', 'sidecars/yue2-model-config.json',
                    'sidecars/yue2-generation-config.json', 'sidecars/yue2-qwen.tiktoken', 'sidecars/yue2-vae-config.json')
                present = all((root / name).is_file() and not (root / name).is_symlink() for name in required)
            except FileNotFoundError:
                present = False  # No pack manifest: YuE2 is not installed, which is not a read failure.
            except (OSError, ValueError) as error:
                note_failure("omni.variant_content_unreadable",
                             "The YuE2 model files could not be read, so the variant is treated as not present.",
                             component="omni_private_worker", error=error, code="omni.yue2_content_unreadable",
                             correlation={"engine_id": engine_id}, log=self.operation_log)
                present = False
            return {'content_present': present, 'variant_id': variant_id,
                    'loader_format': 'native', 'validation': 'loader_files_present'}
        standalone = {"anygpt", "qwen_omni_7b", "qwen3_omni", "nemotron_nano_omni"}
        if engine_id not in standalone | {"audio_lab"} or variant_id.startswith("custom:"):
            return None  # Custom identities retain the existing managed-asset checks.
        load_omni_engine_catalog().require(engine_id).variant(variant_id)
        with self._lock:
            if self._audio_lab_config is None:
                path = self.source_root / "engines" / "omni" / "server" / "config.py"
                if not path.is_file() or path.is_symlink():
                    raise OmniPrivateWorkerUnavailable("AudioLab loader configuration is unavailable")
                spec = importlib.util.spec_from_file_location("ar_omni_content_config", path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                self._audio_lab_config = module
            config = self._audio_lab_config
        if engine_id in standalone:
            info = config.get_variant(engine_id, variant_id)
            if not info:
                raise OmniPrivateWorkerUnavailable("Omni variant has no known loader directory")
            path = config.omni_weights_path(engine_id, info["weights_dir"], state_root=self.state_root)
            view = self.state_root / "component-pack-views" / "components" / config.OMNI_WEIGHT_COMPONENTS[engine_id]
            present = False
            if path.parent == view and (view / "pack-manifest.json").is_file():
                manifest = read_bounded_json(view / "pack-manifest.json", max_bytes=524_288)
                if not isinstance(manifest, dict) or manifest.get("entry_id") != view.name:
                    raise OmniPrivateWorkerUnavailable("Omni content publication identity is invalid")
                files = manifest.get("files")
                if not isinstance(files, list) or len(files) > 512:
                    raise OmniPrivateWorkerUnavailable("Omni content publication files are invalid")
                prefix = info["weights_dir"] + "/"
                selected = [row for row in files if isinstance(row, dict)
                            and isinstance(row.get("relative_path"), str)
                            and row["relative_path"].startswith(prefix)]
                names = [row["relative_path"] for row in selected]
                present = bool(selected) and len(names) == len(set(names)) and prefix + "config.json" in names
                present = present and any(Path(name).suffix in {".bin", ".safetensors", ".pt", ".pth"} for name in names)
                for row in selected:
                    relative = Path(row["relative_path"])
                    target = view / relative
                    if (relative.is_absolute() or ".." in relative.parts
                            or not target.resolve().is_relative_to(view.resolve())
                            or target.is_symlink() or not target.is_file()
                            or type(row.get("size_bytes")) is not int or row["size_bytes"] <= 0
                            or target.stat().st_size != row["size_bytes"]):
                        present = False
                        break
            elif path.is_dir() and not path.is_symlink():
                # Retained legacy files have no managed publication authority.
                # Check the bounded local directory, never a global model scan.
                files = []
                entries = 0
                for current, dirs, names in os.walk(path, followlinks=False):
                    entries += len(dirs) + len(names)
                    if entries > 512:
                        break
                    if any((Path(current) / name).is_symlink() for name in dirs + names):
                        break
                    files.extend(Path(current) / name for name in names)
                    if len(files) > 512:
                        break
                else:
                    present = (path / "config.json").is_file() and any(
                        item.suffix in {".bin", ".safetensors", ".pt", ".pth"} and item.stat().st_size > 0
                        for item in files)
            return {"variant_id": variant_id, "content_present": present,
                    "loader_format": "native", "validation": "loader_files_present"}
        info = config.get_audio_lab_model(variant_id)
        if not info or info.get("format") not in {"native", "diffusers"}:
            raise OmniPrivateWorkerUnavailable("AudioLab variant has no known loader format")
        try:
            present = config.is_audio_lab_variant_installed(variant_id, state_root=self.state_root)
        except OSError:
            raise OmniPrivateWorkerUnavailable(
                "AudioLab model files could not be checked; verify access to the configured model directories"
            ) from None
        return {
            "variant_id": variant_id,
            "content_present": present,
            "loader_format": info["format"],
            "validation": "loader_files_present",
        }

    def start(self, configuration: OmniWorkerLaunchConfiguration) -> Mapping[str, Any]:
        if not isinstance(configuration, OmniWorkerLaunchConfiguration):
            raise TypeError("configuration must be OmniWorkerLaunchConfiguration")
        with self._lock:
            if configuration.worker_id in self._retiring:
                raise OmniPrivateWorkerConflict("This worker is stopping; replacement is not admitted")
            if configuration.engine_id in self._asset_mutations:
                raise OmniPrivateWorkerConflict("This engine has an asset change in progress")
            self._require_asset(configuration.engine_id, "model", configuration.variant_id)
            self._require_asset(configuration.engine_id, "lora", configuration.lora_asset)
            current = self._workers.get(configuration.worker_id)
            if current is not None:
                if current.configuration != configuration:
                    raise OmniPrivateWorkerConflict(
                        "worker identity is already bound to another configuration"
                    )
                return current.status()
            if len(self._workers) + len(self._pending) >= MAX_OMNI_GENERIC_WORKERS:
                raise OmniPrivateWorkerConflict("generic Omni worker limit reached")
            if configuration.worker_id in self._pending:
                raise OmniPrivateWorkerConflict("generic Omni worker start is pending")
            occupied_ports = {
                worker.configuration.port for worker in self._workers.values()
            } | {item.port for item in self._pending.values()}
            if configuration.port in occupied_ports:
                raise OmniPrivateWorkerConflict(
                    "generic Omni private port is already assigned"
                )
            content = self.variant_content(configuration.engine_id, configuration.variant_id)
            if content is not None and not content["content_present"]:
                raise OmniPrivateWorkerUnavailable(
                    f"Omni variant {configuration.variant_id} has no loader-ready model files; "
                    "choose a present variant from the engine catalog before starting a worker"
                )
            blockers = omni_quantized_runtime_blockers(configuration.engine_id, configuration.variant_id)
            if blockers:
                raise OmniPrivateWorkerUnavailable(
                    "Quantized Omni backend is unavailable: " + "; ".join(blockers)
                    + ". Install the qualified shared AR dependency group before starting this variant."
                )
            self._pending[configuration.worker_id] = configuration
        supervisor = None
        try:
            supervisor = self._supervisor(configuration)
            result = supervisor.start()
            self._save_configuration(configuration)
            with self._lock:
                if self._pending.get(configuration.worker_id) != configuration:
                    raise OmniPrivateWorkerConflict(
                        "generic Omni pending identity changed during start"
                    )
                self._workers[configuration.worker_id] = supervisor
                self._pending.pop(configuration.worker_id, None)
            return result
        except BaseException:
            if supervisor is not None:
                try:
                    supervisor.stop(raise_on_survivors=False)
                except Exception as error:
                    note_failure("omni.manager_start_cleanup_failed",
                                 "Cleanup after a failed Omni worker start did not finish, so its process or "
                                 "memory claim may still be held.",
                                 component="omni_private_worker", error=error,
                                 code="omni.worker_start_cleanup_failed",
                                 correlation={"worker_id": configuration.worker_id,
                                              "engine_id": configuration.engine_id},
                                 log=self.operation_log)
                    pass
            with self._lock:
                self._pending.pop(configuration.worker_id, None)
            raise

    def list(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            workers = tuple(self._workers[key] for key in sorted(self._workers))
            pending = tuple(self._pending[key] for key in sorted(self._pending))
        if workers:
            with ThreadPoolExecutor(
                max_workers=min(8, len(workers)),
                thread_name_prefix="ar-omni-status",
            ) as pool:
                values = list(pool.map(self._worker_status, workers))
        else:
            values = []
        values.extend(
            {
                "schema_version": OMNI_GENERIC_WORKER_SCHEMA_VERSION,
                "worker_id": item.worker_id,
                "instance_id": item.instance_id,
                "engine_id": item.engine_id,
                "variant_id": item.variant_id,
                "port": item.port,
                "state": "starting",
                "weighted_runtime_qualified": False,
            }
            for item in pending
        )
        return tuple(values)

    def _worker_status(self, worker: OmniPrivateWorkerSupervisor) -> Mapping[str, Any]:
        with self._lock:
            retiring = self._retiring.get(worker.worker_id) is worker
        if retiring:
            c = worker.configuration
            return {"schema_version": OMNI_GENERIC_WORKER_SCHEMA_VERSION,
                    "worker_id": c.worker_id, "instance_id": c.instance_id,
                    "engine_id": c.engine_id, "variant_id": c.variant_id, "port": c.port,
                    "state": "stopping", "cleanup_verified": False,
                    "weighted_runtime_qualified": False}
        return worker.status()

    def status(self, worker_id: str) -> Mapping[str, Any]:
        normalized = _identifier(worker_id, "worker_id")
        with self._lock:
            worker = self._workers.get(normalized)
        if worker is None:
            raise KeyError("generic Omni worker is not managed in this process")
        return self._worker_status(worker)

    def validate_mode_prerequisites(self, worker_id: str, *, mode: str, timeout_seconds: float = 5.0) -> None:
        self._require_worker(worker_id).validate_mode_prerequisites(mode=mode, timeout_seconds=timeout_seconds)

    def audio_lab_state(
        self, worker_id: str, *, timeout_seconds: float = 10.0
    ) -> Mapping[str, Any]:
        return self._require_worker(worker_id).audio_lab_state(
            timeout_seconds=timeout_seconds
        )

    def audio_lab_ranked_session(
        self, worker_id: str, *, timeout_seconds: float
    ) -> AbstractContextManager[Mapping[str, Any]]:
        return self._require_worker(worker_id).audio_lab_ranked_session(
            timeout_seconds=timeout_seconds
        )

    @contextmanager
    def cross_audio_ranked_session(self, worker_id: str, score_worker_id: str, *, timeout_seconds: float):
        """Own both workers in a fixed order under one timeout; release on failure."""
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 0 < timeout_seconds <= 7200:
            raise ValueError("ranked session timeout must be within (0, 7200]")
        workers = {identity: self._require_worker(identity) for identity in {worker_id, score_worker_id}}
        if (workers[worker_id].configuration.engine_id != "ace_step"
                or workers[score_worker_id].configuration.engine_id != "audio_lab"):
            raise OmniPrivateWorkerUnsupported("ACE ranking requires an ACE-Step generator and Audio Lab scorer")
        deadline = time.monotonic() + timeout_seconds
        with ExitStack() as owned:
            for identity in sorted(workers):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise OmniPrivateWorkerConflict("Ranked audio session acquisition timed out")
                owned.enter_context(workers[identity].ranked_audio_session(timeout_seconds=remaining))
            yield {"worker_id": worker_id, "score_worker_id": score_worker_id, "exclusive": True}

    def load(
        self, worker_id: str, options: Mapping[str, Any] | None = None, *,
        cancelled: Callable[[], bool] | None = None, deadline_monotonic_ns: int | None = None
    ) -> Mapping[str, Any]:
        worker = self._require_worker(worker_id)
        engine = worker.configuration.engine_id
        for field, kind in (("vae_variant", "vae"), ("lm_variant", "lm"), ("clap_variant", "clap")):
            self._require_asset(engine, kind, (options or {}).get(field))
        try:
            return worker.load(options, cancelled=cancelled, deadline_monotonic_ns=deadline_monotonic_ns)
        except Exception as load_error:
            # A failed dispatch may still be allocating. Retire this exact
            # cached owner, retaining its handle and gate if cleanup fails.
            snapshot = worker.worker_lifecycle.get(worker.worker_id)
            if (snapshot is not None and snapshot.state == "degraded"
                    and snapshot.failure_code == "worker.load_failed"):
                try:
                    self._retire_worker(worker_id, expected=worker)
                except Exception as cleanup_error:
                    raise OmniPrivateWorkerConflict(
                        f"Omni load failed ({type(load_error).__name__}: {str(load_error)[:512]}); "
                        f"worker cleanup is incomplete ({type(cleanup_error).__name__}: "
                        f"{str(cleanup_error)[:512]}). Stop this worker before retrying."
                    ) from load_error
            raise

    def unload(self, worker_id: str) -> Mapping[str, Any]:
        return self._require_worker(worker_id).unload()

    def ace_step_loras(self, worker_id: str) -> Mapping[str, Any]:
        return self._require_worker(worker_id).ace_step_loras()

    def ace_step_lora_attach(
        self,
        worker_id: str,
        name: str,
        *,
        multiplier: float = 1.0,
        adapter_file: str | None = None,
    ) -> Mapping[str, Any]:
        self._require_asset("ace_step", "lora", name)
        return self._require_worker(worker_id).ace_step_lora_attach(
            name,
            multiplier=multiplier,
            adapter_file=adapter_file,
        )

    def ace_step_lora_detach(
        self, worker_id: str, name: str
    ) -> Mapping[str, Any]:
        return self._require_worker(worker_id).ace_step_lora_detach(name)

    def invoke(
        self,
        worker_id: str,
        *,
        invocation_id: str,
        mode: str,
        payload: Mapping[str, Any],
        streaming: bool = False,
        timeout_seconds: float = 7_200,
        cancel_check: Callable[[], bool] | None = None,
        result_sink: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> Mapping[str, Any]:
        return self._require_worker(worker_id).invoke(
            invocation_id=invocation_id,
            mode=mode,
            payload=payload,
            streaming=streaming,
            timeout_seconds=timeout_seconds,
            cancel_check=cancel_check,
            result_sink=result_sink,
        )

    def abort(self, worker_id: str, invocation_id: str) -> Mapping[str, Any]:
        return self._require_worker(worker_id).abort(invocation_id)

    def stop(self, worker_id: str) -> Mapping[str, Any]:
        return self._retire_worker(_identifier(worker_id, "worker_id"))

    def _retire_worker(self, normalized: str, *, expected=None) -> Mapping[str, Any]:
        with self._lock:
            worker = self._workers.get(normalized)
            if worker is None:
                remaining_lease_ids: list[str] = []
                if self.resource_broker is not None:
                    now_ns = max(time.time_ns(), 1)
                    prefix = f"{normalized}."
                    for view in self.resource_broker.active_leases():
                        workload_id = view.receipt.request.workload_id
                        if workload_id != normalized and not workload_id.startswith(prefix):
                            continue
                        recovered = False
                        try:
                            recovered = self.resource_broker.recover_stopped_local_requests(
                                view.receipt, now_ns=now_ns
                            )
                        except Exception:
                            recovered = False
                        if not recovered:
                            remaining_lease_ids.append(view.receipt.lease_id)
                clean = not remaining_lease_ids
                result_doc: dict[str, Any] = {
                    "worker_id": normalized,
                    "clean": clean,
                    "replayed": True,
                    "survivor_pids": [],
                    "resource_released": clean,
                }
                if remaining_lease_ids:
                    result_doc["remaining_lease_ids"] = remaining_lease_ids
                return result_doc
            if expected is not None and worker is not expected:
                raise OmniPrivateWorkerConflict("Worker incarnation changed; replacement was not stopped")
            if normalized in self._retiring:
                raise OmniPrivateWorkerConflict("This worker cleanup is already in progress")
            self._retiring[normalized] = worker
        try:
            result = worker.stop()
            with self._lock:
                if self._workers.get(normalized) is worker:
                    self._workers.pop(normalized, None)
            return {**dict(result), "replayed": False}
        finally:
            # A failed stop retains the real owner, port/assets and lease so a
            # later Stop can retry. Only the transient retirement marker ends.
            with self._lock:
                if self._retiring.get(normalized) is worker:
                    self._retiring.pop(normalized, None)

    def stop_all(self) -> Mapping[str, Any]:
        with self._lock:
            worker_ids = tuple(sorted(self._workers))
        receipts: list[Mapping[str, Any]] = []
        failures: list[str] = []
        for worker_id in worker_ids:
            try:
                receipts.append(self.stop(worker_id))
            except Exception as error:
                note_failure("omni.worker_stop_failed",
                             "An Omni private worker could not be stopped during shutdown, so it is reported "
                             "as still running.",
                             component="omni_private_worker", error=error, code="omni.worker_stop_failed",
                             correlation={"worker_id": worker_id}, log=self.operation_log)
                failures.append(worker_id)
        clean = not failures
        result = {
            "worker_receipts": receipts,
            "failed_worker_ids": failures,
            "clean": clean,
        }
        if not clean:
            raise DistroShutdownIncomplete(
                f"generic Omni private workers survived shutdown: {failures}"
            )
        return result


@dataclass(frozen=True)
class OmniPrivateWorkerShutdownParticipant:
    """Shutdown adapter over the shared manager; it owns no new authority."""

    manager: OmniPrivateWorkerManager
    participant_id: str = "omni-generic-private-workers"

    def __post_init__(self) -> None:
        if not isinstance(self.manager, OmniPrivateWorkerManager):
            raise TypeError("manager must be OmniPrivateWorkerManager")

    def stop(self) -> Mapping[str, Any]:
        return self.manager.stop_all()


__all__ = [
    "MAX_OMNI_GENERIC_WORKERS",
    "MAX_OMNI_STREAM_EVENT_BYTES",
    "MAX_OMNI_STREAM_EVENTS",
    "MAX_OMNI_WORKER_REQUEST_BYTES",
    "MAX_OMNI_WORKER_RESPONSE_BYTES",
    "OMNI_GENERIC_PORT_MAX",
    "OMNI_GENERIC_PORT_MIN",
    "OMNI_GENERIC_RUNTIME_DEFINITIONS",
    "OMNI_GENERIC_WORKER_HOST",
    "OMNI_GENERIC_WORKER_SCHEMA_VERSION",
    "OmniActiveInvocation",
    "OmniPrivateWorkerConflict",
    "OmniPrivateWorkerError",
    "OmniPrivateWorkerManager",
    "OmniPrivateWorkerProtocolError",
    "OmniPrivateWorkerShutdownParticipant",
    "OmniPrivateWorkerSupervisor",
    "OmniPrivateWorkerUnavailable",
    "OmniPrivateWorkerUnsupported",
    "OmniWorkerEngineRuntimeDefinition",
    "OmniWorkerLaunchConfiguration",
    "OmniWorkerOperationDefinition",
    "omni_generic_worker_definition",
    "require_omni_runtime_definition",
    "validate_omni_runtime_definitions",
]
