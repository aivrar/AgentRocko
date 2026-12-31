"""Strict contracts and pure command compilation for private model workers.

The inference fleet accepts no raw command fragments.  A reviewed launch is
represented by closed, engine-specific fields and compiled to an exact argv
for ``shell=False`` execution through :mod:`agent_rocko.distro_containment`.
This keeps the useful TQ fleet semantics without carrying its WSL shell-string
architecture into the native Agent Rocko distro.

This module is deliberately effect free: it validates already-resolved
runtimes, models, and cache roots, but never installs, downloads, creates a
directory, reserves a resource, or starts a process.
"""

from __future__ import annotations

import hashlib
import json
import math
import platform
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Literal, TypeAlias

from .contract_spine.json_value import freeze_json_value, thaw_json_value
from .inference_team_specs import INFERENCE_TEAM_ROLE_KINDS
from .resource_contracts import ResourceVector


INFERENCE_MODEL_CONTRACT_SCHEMA_VERSION = "1.0.0"
INFERENCE_PRIVATE_HOST = "127.0.0.1"
INFERENCE_PRIVATE_PORT_MIN = 18_500
INFERENCE_PRIVATE_PORT_MAX = 18_563
MAX_INFERENCE_MODEL_CAPACITY = 64
RUNTIME_CONTEXT_READBACK_ENGINES = frozenset({"llama_cpp", "sglang", "strata", "magnitude"})
MIN_INFERENCE_CONTEXT_TOKENS = 512
MAX_INFERENCE_CONTEXT_TOKENS = 2_097_152

InferenceEngine: TypeAlias = Literal["vllm", "llama_cpp", "sglang", "exllamav3", "ninfer", "strata", "tqllm", "magnitude"]
InferenceRuntimeBuild: TypeAlias = Literal[
    "vllm", "stock", "buun", "rotor", "prism", "sglang", "llamampere", "beellama", "ik", "expert-cache", "exllamav3", "ninfer", "hyperqwen", "strata", "tqllm", "magnitude"
]

_IDENTIFIER = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,95}\Z")
_PRESET_REF = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_SERVED_MODEL_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_HF_REPOSITORY_ID = re.compile(
    r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,95}/"
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}\Z"
)
_COMMIT_REVISION = re.compile(r"\A[0-9a-f]{40}\Z")
_ARTIFACT_ID = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_HF_FILENAME_SEGMENT = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._+@-]{0,254}\Z")
_STABLE_GPU_ID = re.compile(r"\A(?:GPU|MIG)-[A-Za-z0-9._:-]{4,120}\Z")
_SAFE_OPTION_VALUE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_VERSION_REF = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9.+_:/-]{0,127}\Z")

_PRESET_RUNTIME = MappingProxyType(
    {
        "local.vllm-throughput": ("vllm", "vllm", "inference.vllm"),
        "local.vllm-isolated": ("vllm", "vllm", "inference.vllm-isolated"),
        "local.sglang-throughput": ("sglang", "sglang", "inference.sglang"),
        "local.llama-cpp-stock-next": ("llama_cpp", "stock", "inference.llama-cpp.stock-next"),
        "local.exllamav3": ("exllamav3", "exllamav3", "inference.exllamav3"),
        "local.ninfer-3090": ("ninfer", "ninfer", "inference.ninfer-3090"),
        "local.hyperqwen": ("vllm", "hyperqwen", "inference.hyperqwen"),
        "local.strata": ("strata", "strata", "inference.strata"),
        "local.strata-qwen36": ("strata", "strata", "inference.strata"),
        "local.tqllm": ("tqllm", "tqllm", "inference.tqllm"),
        "local.magnitude": ("magnitude", "magnitude", "inference.magnitude"),
        "local.llamampere": ("llama_cpp", "llamampere", "inference.llamampere"),
        "local.beellama": ("llama_cpp", "beellama", "inference.beellama"),
        "local.ik-llama": ("llama_cpp", "ik", "inference.ik-llama"),
        "local.llama-cpp-expert-cache": ("llama_cpp", "expert-cache", "inference.llama-cpp.expert-cache"),
        "local.llama-cpp-stock": (
            "llama_cpp",
            "stock",
            "inference.llama-cpp.stock",
        ),
        "local.llama-cpp-stock-cuda": (
            "llama_cpp", "stock", "inference.llama-cpp.stock-cuda",
        ),
        "local.llama-cpp-buun": (
            "llama_cpp",
            "buun",
            "inference.llama-cpp.buun",
        ),
        "local.llama-cpp-rotor": (
            "llama_cpp",
            "rotor",
            "inference.llama-cpp.rotor",
        ),
        "local.llama-cpp-prism": (
            "llama_cpp",
            "prism",
            "inference.llama-cpp.prism",
        ),
    }
)

# The qualified stock archive is deliberately the lean upstream CPU build.
# GPU-backed llama.cpp remains a distinct optional runtime qualification; do
# not let a caller reserve VRAM or compile GPU flags for this CPU-only binary.
_CPU_ONLY_PRESET_REFS = frozenset({"local.llama-cpp-stock"})

VLLM_DTYPES = frozenset(
    {"auto", "half", "float16", "bfloat16", "float", "float32"}
)
VLLM_QUANTIZATIONS = frozenset(
    {
        "aqlm",
        "awq",
        "awq_marlin",
        "bitsandbytes",
        "compressed-tensors",
        "deepspeedfp",
        "experts_int8",
        "fp8",
        "fp8_e4m3",
        "fp8_e5m2",
        "gptq",
        "gptq_marlin",
        "gptq_marlin_24",
        "hqq",
        "modelopt",
        "modelopt_fp4",
    }
)
# Native spellings from the qualified vLLM 0.28 runtime. Legacy TQ-local
# turboquant25/35 recipes are not registered backends and remain excluded.
VLLM_TURBOQUANT_KV_DTYPES = frozenset({
    "turboquant_k8v4", "turboquant_4bit_nc",
    "turboquant_k3v4_nc", "turboquant_3bit_nc",
})
VLLM_KV_CACHE_DTYPES = VLLM_TURBOQUANT_KV_DTYPES | frozenset(
    {
        "auto",
        "float16",
        "bfloat16",
        "fp8",
        "fp8_ds_mla",
        "fp8_e4m3",
        "fp8_e5m2",
        "fp8_inc",
        "fp8_per_token_head",
        "int8_per_token_head",
        "nvfp4",
    }
)
LLAMA_KV_CACHE_DTYPES = frozenset({"f16", "q8_0", "q4_0", "iq4_nl"})
BUUN_KV_CACHE_DTYPES = LLAMA_KV_CACHE_DTYPES | frozenset({
    "turbo8", "turbo4", "turbo3", "turbo2",
    "turbo3_tcq", "turbo2_tcq", "turbo1_tcq", "vbr",
})
ROTOR_KV_CACHE_DTYPES = LLAMA_KV_CACHE_DTYPES | frozenset({
    "turbo4", "turbo3", "turbo2", "planar3", "planar4", "iso3", "iso4",
})
# Only the cache formats exercised in the finite qualification wave are offered.
LLAMAMPERE_KV_CACHE_DTYPES = LLAMA_KV_CACHE_DTYPES | frozenset({"sjkvarn4"})
BEELLAMA_KV_CACHE_DTYPES = LLAMA_KV_CACHE_DTYPES | frozenset({"kvarn4", "kvarn5"})
LLAMA_REASONING_MODES = frozenset({"auto", "off", "on"})
LLAMA_REASONING_EFFORTS = frozenset({"minimal", "low", "medium", "high", "xhigh", "max"})


class InferenceModelContractError(ValueError):
    """A model worker contract is malformed or internally inconsistent."""


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _strict_fields(
    value: Any,
    *,
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
    path: str,
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise InferenceModelContractError(f"{path} must be an object")
    missing = sorted(required - set(value))
    unknown = sorted(set(value) - required - optional)
    if missing:
        raise InferenceModelContractError(
            f"{path} is missing required field {missing[0]!r}"
        )
    if unknown:
        raise InferenceModelContractError(
            f"{path} contains unknown field {unknown[0]!r}"
        )
    return value


def _matching_text(value: Any, pattern: re.Pattern[str], path: str) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise InferenceModelContractError(f"{path} has an invalid value")
    return value


def _integer(value: Any, path: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InferenceModelContractError(f"{path} must be an integer")
    if not minimum <= value <= maximum:
        raise InferenceModelContractError(
            f"{path} must be between {minimum} and {maximum}"
        )
    return value


def _boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise InferenceModelContractError(f"{path} must be boolean")
    return value


def _choice(value: Any, choices: frozenset[str], path: str) -> str:
    if not isinstance(value, str) or value not in choices:
        raise InferenceModelContractError(f"{path} is unsupported")
    return value


def _optional_choice(value: Any, choices: frozenset[str], path: str) -> str | None:
    if value is None:
        return None
    return _choice(value, choices, path)


def _real_path(value: str | Path, path: str, *, directory: bool) -> Path:
    if not isinstance(value, (str, Path)):
        raise TypeError(f"{path} must be a path")
    try:
        resolved = Path(value).resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise InferenceModelContractError(f"{path} does not resolve") from error
    expected = resolved.is_dir() if directory else resolved.is_file()
    if not expected:
        kind = "directory" if directory else "file"
        raise InferenceModelContractError(f"{path} must be a real {kind}")
    return resolved


@dataclass(frozen=True)
class HuggingFaceSnapshotBinding:
    """One immutable, already-local Hugging Face repository snapshot."""

    repository_id: str
    revision: str
    kind: Literal["huggingface_snapshot"] = "huggingface_snapshot"

    def __post_init__(self) -> None:
        if self.kind != "huggingface_snapshot":
            raise InferenceModelContractError("model binding kind is invalid")
        _matching_text(
            self.repository_id,
            _HF_REPOSITORY_ID,
            "model_binding.repository_id",
        )
        _matching_text(self.revision, _COMMIT_REVISION, "model_binding.revision")

    @property
    def identity_sha256(self) -> str:
        return _digest(self.as_dict())

    def as_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "repository_id": self.repository_id,
            "revision": self.revision,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "HuggingFaceSnapshotBinding":
        fields = _strict_fields(
            value,
            required=frozenset({"kind", "repository_id", "revision"}),
            path="model_binding",
        )
        return cls(
            kind=fields["kind"],
            repository_id=fields["repository_id"],
            revision=fields["revision"],
        )


@dataclass(frozen=True)
class ProductArtifactBinding:
    """One immutable GGUF blob already verified by the product CAS."""

    artifact_id: str
    kind: Literal["product_artifact"] = "product_artifact"

    def __post_init__(self) -> None:
        if self.kind != "product_artifact":
            raise InferenceModelContractError("model binding kind is invalid")
        _matching_text(self.artifact_id, _ARTIFACT_ID, "model_binding.artifact_id")

    @property
    def identity_sha256(self) -> str:
        return _digest(self.as_dict())

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "artifact_id": self.artifact_id}

    @classmethod
    def from_dict(cls, value: Any) -> "ProductArtifactBinding":
        fields = _strict_fields(
            value,
            required=frozenset({"kind", "artifact_id"}),
            path="model_binding",
        )
        return cls(kind=fields["kind"], artifact_id=fields["artifact_id"])


@dataclass(frozen=True)
class HuggingFaceFileBinding:
    """One immutable GGUF file in AR's shared Hugging Face snapshot root."""

    repository_id: str
    revision: str
    filename: str
    sha256: str
    kind: Literal["huggingface_file"] = "huggingface_file"

    def __post_init__(self) -> None:
        if self.kind != "huggingface_file":
            raise InferenceModelContractError("model binding kind is invalid")
        _matching_text(
            self.repository_id, _HF_REPOSITORY_ID, "model_binding.repository_id"
        )
        _matching_text(self.revision, _COMMIT_REVISION, "model_binding.revision")
        _matching_text(self.sha256, _SHA256, "model_binding.sha256")
        if not isinstance(self.filename, str) or not self.filename or len(self.filename) > 1024:
            raise InferenceModelContractError("model_binding.filename is invalid")
        path = PurePosixPath(self.filename)
        if (
            path.is_absolute()
            or not path.parts
            or any(
                part in {"", ".", ".."}
                or part.startswith(".")
                or _HF_FILENAME_SEGMENT.fullmatch(part) is None
                for part in path.parts
            )
        ):
            raise InferenceModelContractError(
                "model_binding.filename is not a safe repository-relative path"
            )
        object.__setattr__(self, "filename", path.as_posix())

    @property
    def identity_sha256(self) -> str:
        return _digest(self.as_dict())

    def as_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "repository_id": self.repository_id,
            "revision": self.revision,
            "filename": self.filename,
            "sha256": self.sha256,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "HuggingFaceFileBinding":
        fields = _strict_fields(
            value,
            required=frozenset(
                {"kind", "repository_id", "revision", "filename", "sha256"}
            ),
            path="model_binding",
        )
        return cls(
            kind=fields["kind"],
            repository_id=fields["repository_id"],
            revision=fields["revision"],
            filename=fields["filename"],
            sha256=fields["sha256"],
        )


InferenceModelBinding: TypeAlias = (
    HuggingFaceSnapshotBinding | HuggingFaceFileBinding | ProductArtifactBinding
)


def model_binding_from_dict(value: Any) -> InferenceModelBinding:
    if not isinstance(value, Mapping):
        raise InferenceModelContractError("model_binding must be an object")
    kind = value.get("kind")
    if kind == "huggingface_snapshot":
        return HuggingFaceSnapshotBinding.from_dict(value)
    if kind == "huggingface_file":
        return HuggingFaceFileBinding.from_dict(value)
    if kind == "product_artifact":
        return ProductArtifactBinding.from_dict(value)
    raise InferenceModelContractError("model_binding.kind is unsupported")


def _multimodal_processor_options(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or len(value) > 32:
        raise InferenceModelContractError("mm_processor_kwargs must be an object with at most 32 fields")
    pending = [(value, 0)]
    visited = 0
    while pending:
        item, depth = pending.pop()
        visited += 1
        if depth > 4 or visited > 256:
            raise InferenceModelContractError("mm_processor_kwargs exceeds its nesting or value bound")
        if isinstance(item, Mapping):
            if len(item) > 32 or any(not isinstance(k, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", k) for k in item):
                raise InferenceModelContractError("mm_processor_kwargs has invalid field names")
            if set(item) & {"trust_remote_code", "token", "cache_dir", "revision", "code_revision", "local_files_only"}:
                raise InferenceModelContractError("mm_processor_kwargs cannot override model acquisition or code review")
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, (list, tuple)):
            if len(item) > 64:
                raise InferenceModelContractError("mm_processor_kwargs array is too long")
            pending.extend((child, depth + 1) for child in item)
        elif isinstance(item, str):
            if len(item) > 256 or any(ord(c) < 32 for c in item):
                raise InferenceModelContractError("mm_processor_kwargs string is invalid")
        elif item is not None and not isinstance(item, (bool, int, float)):
            raise InferenceModelContractError("mm_processor_kwargs must contain JSON values")
    try:
        frozen = freeze_json_value(value)
        if len(json.dumps(thaw_json_value(frozen), allow_nan=False).encode("utf-8")) > 8192:
            raise ValueError("processor options exceed 8192 bytes")
        return frozen
    except (ValueError, OverflowError) as exc:
        raise InferenceModelContractError(str(exc)) from exc


@dataclass(frozen=True)
class VllmEngineOptions:
    """Closed vLLM option surface; arbitrary flags are intentionally absent."""

    dtype: str = "bfloat16"
    quantization: str | None = None
    kv_cache_dtype: str | None = None
    tool_parser: str | None = None
    trust_remote_code: bool = False
    trust_remote_code_review_sha256: str | None = None
    enforce_eager: bool = False
    prefix_caching: bool = True
    gpu_memory_utilization_basis_points: int = 9_000
    mm_processor_kwargs: Mapping[str, Any] | None = None
    limit_mm_per_prompt: Mapping[str, int] | None = None
    reasoning_parser: str | None = None
    dflash_tokens: int | None = None
    wsl_pin_memory: bool = False

    def __post_init__(self) -> None:
        if self.mm_processor_kwargs is not None:
            object.__setattr__(self, "mm_processor_kwargs", _multimodal_processor_options(self.mm_processor_kwargs) or None)
        if self.limit_mm_per_prompt is not None:
            limits = self.limit_mm_per_prompt
            if not isinstance(limits, Mapping) or set(limits) - {"image", "audio", "video"}:
                raise InferenceModelContractError("limit_mm_per_prompt accepts image, audio and video counts")
            for modality, count in limits.items():
                _integer(count, f"limit_mm_per_prompt.{modality}", minimum=0, maximum=64)
            object.__setattr__(self, "limit_mm_per_prompt", MappingProxyType(dict(limits)) if limits else None)
        _choice(self.dtype, VLLM_DTYPES, "engine_options.dtype")
        _optional_choice(
            self.quantization,
            VLLM_QUANTIZATIONS,
            "engine_options.quantization",
        )
        _optional_choice(
            self.kv_cache_dtype,
            VLLM_KV_CACHE_DTYPES,
            "engine_options.kv_cache_dtype",
        )
        if self.tool_parser is not None:
            _matching_text(
                self.tool_parser,
                _SAFE_OPTION_VALUE,
                "engine_options.tool_parser",
            )
        if self.reasoning_parser is not None:
            _matching_text(self.reasoning_parser, _SAFE_OPTION_VALUE,
                           "engine_options.reasoning_parser")
        if self.dflash_tokens is not None:
            _integer(self.dflash_tokens, "engine_options.dflash_tokens", minimum=1, maximum=16)
            if self.trust_remote_code:
                raise InferenceModelContractError("DFlash uses native engine support; remote code is not enabled")
        _boolean(self.wsl_pin_memory, "engine_options.wsl_pin_memory")
        if self.wsl_pin_memory and self.dflash_tokens is None:
            raise InferenceModelContractError("WSL pinned memory requires DFlash")
        _boolean(self.trust_remote_code, "engine_options.trust_remote_code")
        if self.trust_remote_code_review_sha256 is not None:
            _matching_text(
                self.trust_remote_code_review_sha256,
                _SHA256,
                "engine_options.trust_remote_code_review_sha256",
            )
        if self.trust_remote_code != (
            self.trust_remote_code_review_sha256 is not None
        ):
            raise InferenceModelContractError(
                "trust_remote_code requires one exact review SHA and vice versa"
            )
        _boolean(self.enforce_eager, "engine_options.enforce_eager")
        _boolean(self.prefix_caching, "engine_options.prefix_caching")
        _integer(
            self.gpu_memory_utilization_basis_points,
            "engine_options.gpu_memory_utilization_basis_points",
            minimum=1,
            maximum=9_500,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "dtype": self.dtype,
            "quantization": self.quantization,
            "kv_cache_dtype": self.kv_cache_dtype,
            "tool_parser": self.tool_parser,
            "trust_remote_code": self.trust_remote_code,
            "trust_remote_code_review_sha256": (
                self.trust_remote_code_review_sha256
            ),
            "enforce_eager": self.enforce_eager,
            "prefix_caching": self.prefix_caching,
            "gpu_memory_utilization_basis_points": (
                self.gpu_memory_utilization_basis_points
            ),
            # Omission preserves exact saved configurations from older runs.
            **({"reasoning_parser": self.reasoning_parser} if self.reasoning_parser is not None else {}),
            **({"dflash_tokens": self.dflash_tokens} if self.dflash_tokens is not None else {}),
            **({"wsl_pin_memory": True} if self.wsl_pin_memory else {}),
            **({"mm_processor_kwargs": thaw_json_value(self.mm_processor_kwargs)} if self.mm_processor_kwargs else {}),
            **({"limit_mm_per_prompt": dict(self.limit_mm_per_prompt)} if self.limit_mm_per_prompt else {}),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "VllmEngineOptions":
        fields = _strict_fields(
            value,
            required=frozenset(
                {
                    "dtype",
                    "quantization",
                    "kv_cache_dtype",
                    "tool_parser",
                    "trust_remote_code",
                    "trust_remote_code_review_sha256",
                    "enforce_eager",
                    "prefix_caching",
                    "gpu_memory_utilization_basis_points",
                }
            ),
            optional=frozenset({"mm_processor_kwargs", "limit_mm_per_prompt", "reasoning_parser", "dflash_tokens", "wsl_pin_memory"}),
            path="engine_options",
        )
        return cls(**dict(fields))


@dataclass(frozen=True)
class SglangEngineOptions:
    """Typed SGLang controls, independent of the vLLM option contract.

    Model files must already be local. Remote code, plugins, arbitrary model
    overrides and cross-host launch addresses are not part of this surface.
    Hardware-specific kernels remain subject to runtime/model qualification.
    """

    dtype: str = "bfloat16"
    quantization: str | None = None
    kv_cache_dtype: str = "auto"
    tool_parser: str | None = None
    reasoning_parser: str | None = None
    attention_backend: str | None = None
    linear_attention_backend: str | None = None
    prefix_caching: bool = True
    enforce_eager: bool = False
    gpu_memory_utilization_basis_points: int = 8_000
    chunked_prefill_size: int = 2048
    max_total_tokens: int | None = None
    watchdog_timeout_seconds: int | None = None
    skip_server_warmup: bool = False

    def __post_init__(self) -> None:
        _choice(self.dtype, frozenset({"auto", "half", "float16", "bfloat16", "float", "float32"}), "engine_options.dtype")
        _optional_choice(self.quantization, frozenset({
            "awq", "fp8", "mxfp8", "gptq", "gptq_marlin", "awq_marlin",
            "bitsandbytes", "modelopt", "modelopt_fp8", "modelopt_fp4",
            "nvfp4_online", "modelopt_mixed", "petit_nvfp4", "w8a8_int8",
            "w8a8_fp8", "moe_wna16", "w4afp8", "mxfp4", "auto-round",
            "auto-round-int8", "compressed-tensors", "modelslim", "mxfp_w4a8",
            "quark", "quark_int4fp8_moe", "quark_mxfp4", "unquant", "humming",
        }), "engine_options.quantization")
        _choice(self.kv_cache_dtype, frozenset({
            "auto", "fp8_e5m2", "fp8_e4m3", "mxfp8", "bf16", "bfloat16",
            "nvfp4", "fp4_mx_block16",
        }), "engine_options.kv_cache_dtype")
        for name in ("tool_parser", "reasoning_parser", "attention_backend", "linear_attention_backend"):
            value = getattr(self, name)
            if value is not None:
                _matching_text(value, _SAFE_OPTION_VALUE, f"engine_options.{name}")
        _boolean(self.prefix_caching, "engine_options.prefix_caching")
        _boolean(self.enforce_eager, "engine_options.enforce_eager")
        _boolean(self.skip_server_warmup, "engine_options.skip_server_warmup")
        _integer(self.gpu_memory_utilization_basis_points, "engine_options.gpu_memory_utilization_basis_points", minimum=1, maximum=9_500)
        _integer(self.chunked_prefill_size, "engine_options.chunked_prefill_size", minimum=128, maximum=131_072)
        if self.chunked_prefill_size % 128:
            raise InferenceModelContractError("SGLang chunked prefill size must be a multiple of 128")
        if self.watchdog_timeout_seconds is not None:
            _integer(self.watchdog_timeout_seconds, "engine_options.watchdog_timeout_seconds", minimum=30, maximum=1800)
        if self.max_total_tokens is not None:
            _integer(self.max_total_tokens, "engine_options.max_total_tokens", minimum=512, maximum=MAX_INFERENCE_CONTEXT_TOKENS * MAX_INFERENCE_MODEL_CAPACITY)

    def as_dict(self) -> dict[str, Any]:
        return {
            name: getattr(self, name)
            for name in self.__dataclass_fields__
            if (name != "watchdog_timeout_seconds" or self.watchdog_timeout_seconds is not None)
            and (name != "skip_server_warmup" or self.skip_server_warmup is not False)
        }

    @classmethod
    def from_dict(cls, value: Any) -> "SglangEngineOptions":
        optional = frozenset({"watchdog_timeout_seconds", "skip_server_warmup"})
        fields = _strict_fields(value, required=frozenset(cls.__dataclass_fields__) - optional, optional=optional, path="engine_options")
        return cls(**dict(fields))


@dataclass(frozen=True)
class BuunVbrOptions:
    """Explicit KV memory and quality limits supported by the qualified Buun build."""

    vram_mib: int
    floor_bpv: float = 4.125
    reclaim_floor_bpv: float = 8.125
    reset_keep_fraction: float = 0.25
    codec: str | None = None
    entry: str | None = None

    def __post_init__(self) -> None:
        _optional_choice(self.codec, frozenset({"auto", "turbo", "classic"}), "buun_vbr.codec")
        _optional_choice(self.entry, frozenset({"f16", "turbo8", "turbo4", "turbo3_tcq", "turbo2_tcq", "turbo1_tcq", "q8_0", "q4_0"}), "buun_vbr.entry")
        if self.entry in {"q8_0", "q4_0"} and self.codec != "classic":
            raise InferenceModelContractError("classic VBR entry requires the classic codec")
        if self.codec == "classic" and self.entry not in {None, "f16", "q8_0", "q4_0"}:
            raise InferenceModelContractError("classic VBR codec requires an F16, Q8 or Q4 entry")
        _integer(self.vram_mib, "buun_vbr.vram_mib", minimum=64, maximum=1_048_576)
        for name, low, high in (
            ("floor_bpv", 1.25, 16),
            ("reclaim_floor_bpv", 0, 16),
            ("reset_keep_fraction", 0, 1),
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high or not math.isfinite(value):
                raise InferenceModelContractError(f"buun_vbr.{name} must be within {low}..{high}")
            object.__setattr__(self, name, float(value))

    def as_dict(self) -> dict[str, Any]:
        value = {"vram_mib": self.vram_mib, "floor_bpv": self.floor_bpv,
                 "reclaim_floor_bpv": self.reclaim_floor_bpv,
                 "reset_keep_fraction": self.reset_keep_fraction}
        for name in ("codec", "entry"):
            if getattr(self, name) is not None:
                value[name] = getattr(self, name)
        return value

    @classmethod
    def from_dict(cls, value: Any) -> "BuunVbrOptions":
        fields = _strict_fields(value, required=frozenset({
            "vram_mib", "floor_bpv", "reclaim_floor_bpv", "reset_keep_fraction",
        }), optional=frozenset({"codec", "entry"}), path="engine_options.buun_vbr")
        return cls(**dict(fields))


@dataclass(frozen=True)
class LlamaCppEngineOptions:
    """Closed llama-server option surface with TQ-proven stable defaults."""

    kv_cache_dtype: str | None = None
    tool_template: bool = False
    reasoning: str = "auto"
    reasoning_budget: int | None = None
    threads: int | None = None
    batch_size: int = 2_048
    gpu_layers: int | Literal["all"] = "all"
    tensor_split: tuple[int, ...] = ()
    kv_cache_dtype_v: str | None = None
    buun_vbr: BuunVbrOptions | None = None
    flash_attention: str = "auto"
    ubatch_size: int | None = None
    mmap: bool = True
    mlock: bool = False
    split_mode: str = "layer"
    main_gpu_uuid: str | None = None
    kv_tail_tokens: int | None = None
    speculation: str | None = None
    cpu_expert_cache: int | None = None
    reasoning_effort: str | None = None

    def __post_init__(self) -> None:
        _optional_choice(self.speculation, frozenset({"none", "mtp", "prompt_lookup"}), "engine_options.speculation")
        if self.kv_tail_tokens is not None:
            _integer(self.kv_tail_tokens, "engine_options.kv_tail_tokens", minimum=128, maximum=131_072)
            if self.kv_tail_tokens % 128:
                raise InferenceModelContractError("exact KV tail must be a multiple of 128 tokens")
        if self.cpu_expert_cache is not None:
            _integer(self.cpu_expert_cache, "engine_options.cpu_expert_cache", minimum=1, maximum=256)
        _choice(self.flash_attention, frozenset({"auto", "on", "off"}), "engine_options.flash_attention")
        _choice(self.split_mode, frozenset({"none", "layer", "row"}), "engine_options.split_mode")
        _boolean(self.mmap, "engine_options.mmap")
        _boolean(self.mlock, "engine_options.mlock")
        if self.main_gpu_uuid is not None:
            _matching_text(self.main_gpu_uuid, _STABLE_GPU_ID, "engine_options.main_gpu_uuid")
            if self.split_mode == "layer":
                raise InferenceModelContractError("main GPU applies only to none or row split mode")
        _optional_choice(
            self.kv_cache_dtype,
            BUUN_KV_CACHE_DTYPES | ROTOR_KV_CACHE_DTYPES | LLAMAMPERE_KV_CACHE_DTYPES | BEELLAMA_KV_CACHE_DTYPES,
            "engine_options.kv_cache_dtype",
        )
        _optional_choice(self.kv_cache_dtype_v, BUUN_KV_CACHE_DTYPES | ROTOR_KV_CACHE_DTYPES | LLAMAMPERE_KV_CACHE_DTYPES | BEELLAMA_KV_CACHE_DTYPES, "engine_options.kv_cache_dtype_v")
        if self.buun_vbr is not None and not isinstance(self.buun_vbr, BuunVbrOptions):
            raise InferenceModelContractError("engine_options.buun_vbr must be BuunVbrOptions")
        uses_vbr = "vbr" in {self.kv_cache_dtype, self.kv_cache_dtype_v}
        if uses_vbr != (self.buun_vbr is not None):
            raise InferenceModelContractError("VBR cache requires explicit buun_vbr limits, and limits require VBR")
        _boolean(self.tool_template, "engine_options.tool_template")
        _choice(self.reasoning, LLAMA_REASONING_MODES, "engine_options.reasoning")
        _optional_choice(self.reasoning_effort, LLAMA_REASONING_EFFORTS, "engine_options.reasoning_effort")
        if self.reasoning_effort is not None and self.reasoning == "off":
            raise InferenceModelContractError("native reasoning effort requires thinking enabled or auto")
        if self.reasoning_budget is not None:
            _integer(
                self.reasoning_budget,
                "engine_options.reasoning_budget",
                minimum=-1,
                maximum=MAX_INFERENCE_CONTEXT_TOKENS,
            )
        if not self.tool_template and (
            self.reasoning != "auto" or self.reasoning_budget is not None or self.reasoning_effort is not None
        ):
            raise InferenceModelContractError(
                "reasoning controls require engine_options.tool_template"
            )
        if self.threads is not None:
            _integer(
                self.threads,
                "engine_options.threads",
                minimum=1,
                maximum=4_096,
            )
        _integer(
            self.batch_size,
            "engine_options.batch_size",
            minimum=1,
            maximum=MAX_INFERENCE_CONTEXT_TOKENS,
        )
        if self.ubatch_size is not None:
            _integer(self.ubatch_size, "engine_options.ubatch_size", minimum=1, maximum=self.batch_size)
        if self.flash_attention == "off" and {self.kv_cache_dtype, self.kv_cache_dtype_v} - {None, "f16"}:
            raise InferenceModelContractError("quantized KV cache requires Flash Attention; choose Auto or On")
        if self.gpu_layers != "all":
            _integer(
                self.gpu_layers,
                "engine_options.gpu_layers",
                minimum=0,
                maximum=1_000_000,
            )
        if not isinstance(self.tensor_split, tuple):
            raise InferenceModelContractError(
                "engine_options.tensor_split must be a tuple"
            )
        for index, amount in enumerate(self.tensor_split):
            _integer(
                amount,
                f"engine_options.tensor_split[{index}]",
                minimum=1,
                maximum=2**63 - 1,
            )

    def as_dict(self) -> dict[str, Any]:
        value = {
            "kv_cache_dtype": self.kv_cache_dtype,
            "tool_template": self.tool_template,
            "reasoning": self.reasoning,
            "reasoning_budget": self.reasoning_budget,
            "threads": self.threads,
            "batch_size": self.batch_size,
            "gpu_layers": self.gpu_layers,
            "tensor_split": list(self.tensor_split),
        }
        # Preserve the canonical identity of existing saved configurations.
        if self.kv_cache_dtype_v is not None:
            value["kv_cache_dtype_v"] = self.kv_cache_dtype_v
        if self.buun_vbr is not None:
            value["buun_vbr"] = self.buun_vbr.as_dict()
        for name, default in (("flash_attention", "auto"), ("ubatch_size", None),
                              ("mmap", True), ("mlock", False), ("split_mode", "layer"),
                              ("main_gpu_uuid", None), ("kv_tail_tokens", None), ("speculation", None),
                              ("cpu_expert_cache", None), ("reasoning_effort", None)):
            if getattr(self, name) != default:
                value[name] = getattr(self, name)
        return value

    @classmethod
    def from_dict(cls, value: Any) -> "LlamaCppEngineOptions":
        fields = _strict_fields(
            value,
            required=frozenset(
                {
                    "kv_cache_dtype",
                    "tool_template",
                    "reasoning",
                    "reasoning_budget",
                    "threads",
                    "batch_size",
                    "gpu_layers",
                    "tensor_split",
                }
            ),
            optional=frozenset({"kv_cache_dtype_v", "buun_vbr", "flash_attention", "ubatch_size",
                                "mmap", "mlock", "split_mode", "main_gpu_uuid", "kv_tail_tokens", "speculation", "cpu_expert_cache", "reasoning_effort"}),
            path="engine_options",
        )
        split = fields["tensor_split"]
        if isinstance(split, (str, bytes, bytearray)) or not isinstance(
            split, Sequence
        ):
            raise InferenceModelContractError(
                "engine_options.tensor_split must be an array"
            )
        return cls(
            kv_cache_dtype=fields["kv_cache_dtype"],
            tool_template=fields["tool_template"],
            reasoning=fields["reasoning"],
            reasoning_budget=fields["reasoning_budget"],
            threads=fields["threads"],
            batch_size=fields["batch_size"],
            gpu_layers=fields["gpu_layers"],
            tensor_split=tuple(split),
            kv_cache_dtype_v=fields.get("kv_cache_dtype_v"),
            buun_vbr=None if fields.get("buun_vbr") is None else BuunVbrOptions.from_dict(fields["buun_vbr"]),
            flash_attention=fields.get("flash_attention", "auto"),
            ubatch_size=fields.get("ubatch_size"),
            kv_tail_tokens=fields.get("kv_tail_tokens"), speculation=fields.get("speculation"),
            cpu_expert_cache=fields.get("cpu_expert_cache"), reasoning_effort=fields.get("reasoning_effort"),
            mmap=fields.get("mmap", True), mlock=fields.get("mlock", False),
            split_mode=fields.get("split_mode", "layer"), main_gpu_uuid=fields.get("main_gpu_uuid"),
        )


@dataclass(frozen=True)
class ExllamaV3EngineOptions:
    kv_cache_dtype: str = "Q8"
    chunk_size: int = 512
    gpu_reserve_mib: int = 2048

    def __post_init__(self):
        _choice(self.kv_cache_dtype, frozenset({"Q8"}), "engine_options.kv_cache_dtype")
        _integer(self.chunk_size, "engine_options.chunk_size", minimum=128, maximum=8192)
        if self.chunk_size % 128:
            raise InferenceModelContractError("ExL3 chunk size must be a multiple of 128")
        _integer(self.gpu_reserve_mib, "engine_options.gpu_reserve_mib", minimum=256, maximum=32768)

    def as_dict(self):
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, value):
        return cls(**_strict_fields(value, required=frozenset(cls.__dataclass_fields__), path="engine_options"))


@dataclass(frozen=True)
class NinferEngineOptions:
    kv_cache_dtype: str = "int8"
    prefill_chunk: int = 256
    host_kv_mib: int = 256
    greedy: bool = True

    def __post_init__(self):
        _choice(self.kv_cache_dtype, frozenset({"int8"}), "engine_options.kv_cache_dtype")
        _integer(self.prefill_chunk, "engine_options.prefill_chunk", minimum=128, maximum=4096)
        if self.prefill_chunk % 128:
            raise InferenceModelContractError("NInfer prefill chunk must be a multiple of 128")
        _integer(self.host_kv_mib, "engine_options.host_kv_mib", minimum=64, maximum=4096)
        _boolean(self.greedy, "engine_options.greedy")
        if not self.greedy:
            raise InferenceModelContractError("NInfer currently supports the tested greedy profile")

    def as_dict(self):
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, value):
        return cls(**_strict_fields(value, required=frozenset(cls.__dataclass_fields__), path="engine_options"))


@dataclass(frozen=True)
class TqllmEngineOptions:
    """Explicit native tqLLM controls; total context is split across slots."""
    kv_cache_dtype: str = "q8"
    gpu_reserve_mib: int = 2048
    prefill_chunk: int = 256
    gemm_rows: int = 2048
    graph_cache: int = 32
    prompt_caching: bool = True
    reasoning: str = "off"
    reasoning_budget: int = 512
    max_output_tokens: int = 4096

    def __post_init__(self):
        _choice(self.kv_cache_dtype, frozenset({"q8"}), "engine_options.kv_cache_dtype")
        _integer(self.gpu_reserve_mib, "engine_options.gpu_reserve_mib", minimum=512, maximum=1048576)
        for name, low, high in (("prefill_chunk", 128, 2048), ("gemm_rows", 256, 8192),
                                ("graph_cache", 0, 128), ("reasoning_budget", 0, 32768),
                                ("max_output_tokens", 1, 32768)):
            _integer(getattr(self, name), "engine_options." + name, minimum=low, maximum=high)
        if self.prefill_chunk % 128 or self.gemm_rows % 128:
            raise InferenceModelContractError("tqLLM prefill and GEMM sizes must be multiples of 128")
        _boolean(self.prompt_caching, "engine_options.prompt_caching")
        _choice(self.reasoning, frozenset({"on", "off"}), "engine_options.reasoning")

    def as_dict(self):
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, value):
        return cls(**_strict_fields(value, required=frozenset(), optional=frozenset(cls.__dataclass_fields__), path="engine_options"))


@dataclass(frozen=True)
class MagnitudeEngineOptions:
    """Released ICN policy; no boot service, updater or automatic model downloads."""
    load_timeout_seconds: int = 900

    def __post_init__(self):
        _integer(self.load_timeout_seconds, "engine_options.load_timeout_seconds", minimum=30, maximum=1800)

    def as_dict(self):
        return {"load_timeout_seconds": self.load_timeout_seconds}

    @classmethod
    def from_dict(cls, value):
        return cls(**_strict_fields(value, required=frozenset(), optional=frozenset(cls.__dataclass_fields__), path="engine_options"))


@dataclass(frozen=True)
class StrataEngineOptions:
    """Bounded controls for the qualified single-sequence Strata runtime."""
    kv_cache_dtype: str = "int8"
    gpu_reserve_mib: int = 2048
    prefill_tokens: int = 0
    speculation_tokens: int = 4
    reasoning_effort: str = "medium"
    reasoning_budget: int = 1024
    ple_io: str = "direct"

    def __post_init__(self):
        _choice(self.ple_io, frozenset({"direct", "mmap", "ram"}), "engine_options.ple_io")
        _choice(self.kv_cache_dtype, frozenset({"int8"}), "engine_options.kv_cache_dtype")
        _integer(self.gpu_reserve_mib, "engine_options.gpu_reserve_mib", minimum=512, maximum=131072)
        _integer(self.prefill_tokens, "engine_options.prefill_tokens", minimum=0, maximum=8192)
        if self.prefill_tokens and (self.prefill_tokens < 128 or self.prefill_tokens % 128):
            raise InferenceModelContractError("Strata prefill must be auto (0) or a multiple of 128")
        _integer(self.speculation_tokens, "engine_options.speculation_tokens", minimum=0, maximum=4)
        _choice(self.reasoning_effort, frozenset({"none", "low", "medium", "high"}), "engine_options.reasoning_effort")
        _integer(self.reasoning_budget, "engine_options.reasoning_budget", minimum=0, maximum=32768)

    def as_dict(self):
        # Keep existing saved default profiles and their configuration hashes.
        return {name: getattr(self, name) for name in self.__dataclass_fields__
                if name != "ple_io" or self.ple_io != "direct"}

    @classmethod
    def from_dict(cls, value):
        return cls(**_strict_fields(value, required=frozenset(),
            optional=frozenset(cls.__dataclass_fields__), path="engine_options"))


@dataclass(frozen=True)
class StrataQwen36EngineOptions:
    """Single-file hybrid CPU/GPU family; MTP is inside the selected GGUF."""
    gpu_reserve_mib: int = 2048
    prefill_tokens: int = 0
    speculation_tokens: int = 0
    reasoning_effort: str = "none"
    reasoning_budget: int = 0

    def __post_init__(self):
        _integer(self.gpu_reserve_mib, "engine_options.gpu_reserve_mib", minimum=512, maximum=131072)
        _integer(self.prefill_tokens, "engine_options.prefill_tokens", minimum=0, maximum=4096)
        if self.prefill_tokens % 128:
            raise InferenceModelContractError("Strata Qwen3.6 prefill must be auto (0) or a multiple of 128")
        _integer(self.speculation_tokens, "engine_options.speculation_tokens", minimum=0, maximum=4)
        _choice(self.reasoning_effort, frozenset({"none", "low", "medium", "high"}), "engine_options.reasoning_effort")
        _integer(self.reasoning_budget, "engine_options.reasoning_budget", minimum=0, maximum=32768)

    def as_dict(self):
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, value):
        return cls(**_strict_fields(value, required=frozenset(),
            optional=frozenset(cls.__dataclass_fields__), path="engine_options"))


InferenceEngineOptions: TypeAlias = VllmEngineOptions | LlamaCppEngineOptions | SglangEngineOptions | ExllamaV3EngineOptions | NinferEngineOptions | StrataEngineOptions | StrataQwen36EngineOptions | TqllmEngineOptions | MagnitudeEngineOptions


@dataclass(frozen=True)
class InferenceModelLaunchConfiguration:
    """One immutable request to own a local model-serving process."""

    instance_id: str
    preset_ref: str
    engine: InferenceEngine
    runtime_build: InferenceRuntimeBuild
    port: int
    served_model_id: str
    model_binding: InferenceModelBinding
    supported_roles: tuple[str, ...]
    capacity: int
    context_tokens: int
    resource_request: ResourceVector
    gpu_uuids: tuple[str, ...]
    engine_options: InferenceEngineOptions
    schema_version: str = INFERENCE_MODEL_CONTRACT_SCHEMA_VERSION
    projector_binding: ProductArtifactBinding | HuggingFaceFileBinding | None = None
    draft_model_binding: HuggingFaceSnapshotBinding | HuggingFaceFileBinding | None = None
    companion_model_binding: HuggingFaceFileBinding | None = None

    def __post_init__(self) -> None:
        if self.schema_version != INFERENCE_MODEL_CONTRACT_SCHEMA_VERSION:
            raise InferenceModelContractError(
                "inference model contract schema_version is unsupported"
            )
        instance_id = _matching_text(self.instance_id, _IDENTIFIER, "instance_id")
        if isinstance(self.preset_ref, str) and "@" in self.preset_ref:
            raise InferenceModelContractError(
                "preset_ref has an invalid value: use the catalog preset_id or launch.preset_ref, not its versioned preset_ref")
        preset_ref = _matching_text(self.preset_ref, _PRESET_REF, "preset_ref")
        expected = _PRESET_RUNTIME.get(preset_ref)
        if expected is None:
            raise InferenceModelContractError("preset_ref is not a known local preset")
        expected_engine, expected_build, _ = expected
        if self.engine != expected_engine or self.runtime_build != expected_build:
            raise InferenceModelContractError(
                "engine/runtime_build differ from the selected preset: "
                f"expected engine={expected_engine}, runtime_build={expected_build}"
            )
        _integer(
            self.port,
            "port",
            minimum=INFERENCE_PRIVATE_PORT_MIN,
            maximum=INFERENCE_PRIVATE_PORT_MAX,
        )
        served_model_id = _matching_text(
            self.served_model_id,
            _SERVED_MODEL_ID,
            "served_model_id",
        )
        if ".." in served_model_id or served_model_id.startswith(("/", "\\")):
            raise InferenceModelContractError("served_model_id must not be a path")
        if not isinstance(self.model_binding, (
            HuggingFaceSnapshotBinding,
            HuggingFaceFileBinding,
            ProductArtifactBinding,
        )):
            raise TypeError("model_binding has an unsupported type")
        if self.engine in {"vllm", "sglang", "exllamav3"}:
            if not isinstance(self.model_binding, HuggingFaceSnapshotBinding):
                raise InferenceModelContractError(
                    f"{self.engine} requires a Hugging Face snapshot binding"
                )
            expected_options = {"vllm": VllmEngineOptions, "sglang": SglangEngineOptions, "exllamav3": ExllamaV3EngineOptions}[self.engine]
            if not isinstance(self.engine_options, expected_options):
                raise InferenceModelContractError(f"{self.engine} requires {expected_options.__name__}")
        elif self.engine in {"tqllm", "magnitude"}:
            expected_options = TqllmEngineOptions if self.engine == "tqllm" else MagnitudeEngineOptions
            if (not isinstance(self.model_binding, HuggingFaceFileBinding)
                    or not self.model_binding.filename.endswith(".gguf")
                    or not isinstance(self.engine_options, expected_options)):
                raise InferenceModelContractError("native inference engines require an exact GGUF file and matching options")
            if self.engine == "magnitude":
                native_id = "hf:" + self.model_binding.repository_id + "/" + self.model_binding.filename
                if self.served_model_id != native_id:
                    raise InferenceModelContractError("Magnitude served_model_id must match the selected hf:repository/file identity")
                if self.capacity > 2:
                    raise InferenceModelContractError("Magnitude currently qualifies at most two managed concurrent requests")
            else:
                if self.draft_model_binding == self.model_binding:
                    raise InferenceModelContractError("tqLLM draft must differ from its target")
                if self.capacity > 1 and self.engine_options.prompt_caching:
                    raise InferenceModelContractError("tqLLM persistent prompt cache requires one slot; disable it for concurrency")
                if (self.draft_model_binding is None) != (self.companion_model_binding is None):
                    raise InferenceModelContractError("tqLLM DFlash needs both a GGUF draft and its vocabulary file")
                if self.draft_model_binding is not None and (
                        not isinstance(self.draft_model_binding, HuggingFaceFileBinding)
                        or not self.draft_model_binding.filename.endswith(".gguf")
                        or not isinstance(self.companion_model_binding, HuggingFaceFileBinding)
                        or not self.companion_model_binding.filename.endswith(".txt")):
                    raise InferenceModelContractError("tqLLM draft/vocabulary must be exact downloaded files")
        elif self.preset_ref == "local.strata-qwen36":
            if (not isinstance(self.model_binding, HuggingFaceFileBinding)
                    or not self.model_binding.filename.endswith(".gguf")
                    or re.search(r"-\d{5}-of-\d{5}\.gguf$", self.model_binding.filename)
                    or self.companion_model_binding is not None or self.draft_model_binding is not None
                    or not isinstance(self.engine_options, StrataQwen36EngineOptions)):
                raise InferenceModelContractError("Strata Qwen3.6 requires one complete GGUF with embedded MTP, no companion or draft, and its own options")
            if self.context_tokens > 131072:
                raise InferenceModelContractError("Strata Qwen3.6 currently supports at most 131072 context tokens")
        elif self.engine == "strata":
            first, second = self.model_binding, self.companion_model_binding
            if not isinstance(first, HuggingFaceFileBinding) or not isinstance(second, HuggingFaceFileBinding):
                raise InferenceModelContractError("Strata requires two exact downloaded GGUF shard bindings")
            match = re.fullmatch(r"(.+)-00001-of-00002\.gguf", first.filename)
            if (match is None or second.repository_id != first.repository_id or second.revision != first.revision
                    or second.filename != match[1] + "-00002-of-00002.gguf" or second.sha256 == first.sha256):
                raise InferenceModelContractError("Strata shards must be the ordered pair from the same repository and revision")
            if not isinstance(self.engine_options, StrataEngineOptions):
                raise InferenceModelContractError("Strata requires StrataEngineOptions")
            if bool(self.engine_options.speculation_tokens) != (self.draft_model_binding is not None):
                raise InferenceModelContractError("Strata MTP requires a downloaded draft; select zero speculation without a draft")
            if self.draft_model_binding is not None and not isinstance(self.draft_model_binding, HuggingFaceFileBinding):
                raise InferenceModelContractError("Strata draft must be an exact downloaded GGUF file")
        elif self.engine == "ninfer":
            if not isinstance(self.model_binding, HuggingFaceFileBinding) or not self.model_binding.filename.endswith(".ninfer"):
                raise InferenceModelContractError("NInfer requires an exact .ninfer Model Hub file")
            if not isinstance(self.engine_options, NinferEngineOptions):
                raise InferenceModelContractError("NInfer requires NinferEngineOptions")
        else:
            if not isinstance(
                self.model_binding, (ProductArtifactBinding, HuggingFaceFileBinding)
            ):
                raise InferenceModelContractError(
                    "llama.cpp requires a product artifact or shared Hugging Face file binding"
                )
            if not isinstance(self.engine_options, LlamaCppEngineOptions):
                raise InferenceModelContractError(
                    "llama.cpp requires LlamaCppEngineOptions"
                )
        if self.companion_model_binding is not None and self.engine not in {"strata", "tqllm"}:
            raise InferenceModelContractError("companion_model_binding is only supported by Strata shards or tqLLM vocabulary")
        if self.draft_model_binding is not None and self.engine not in {"strata", "tqllm"}:
            if (self.engine != "vllm" or not isinstance(self.draft_model_binding, HuggingFaceSnapshotBinding)
                    or self.draft_model_binding == self.model_binding):
                raise InferenceModelContractError("DFlash requires a distinct exact Hugging Face draft snapshot on vLLM")
        if isinstance(self.engine_options, VllmEngineOptions):
            if (self.draft_model_binding is not None) != (self.engine_options.dflash_tokens is not None):
                raise InferenceModelContractError("DFlash tokens and a draft snapshot must be selected together")
        if self.projector_binding is not None:
            if self.engine != "llama_cpp" or not isinstance(self.projector_binding, (ProductArtifactBinding, HuggingFaceFileBinding)):
                raise InferenceModelContractError("projector_binding requires a managed llama.cpp GGUF file")
            if self.projector_binding == self.model_binding:
                raise InferenceModelContractError("projector must differ from the language model")
        if not isinstance(self.supported_roles, tuple) or not self.supported_roles:
            raise InferenceModelContractError("supported_roles must be a non-empty tuple")
        roles: list[str] = []
        for index, role in enumerate(self.supported_roles):
            if not isinstance(role, str) or role not in INFERENCE_TEAM_ROLE_KINDS:
                raise InferenceModelContractError(
                    f"supported_roles[{index}] is unsupported"
                )
            roles.append(role)
        if len(set(roles)) != len(roles):
            raise InferenceModelContractError("supported_roles must be unique")
        _integer(
            self.capacity,
            "capacity",
            minimum=1,
            maximum=MAX_INFERENCE_MODEL_CAPACITY,
        )
        _integer(
            self.context_tokens,
            "context_tokens",
            minimum=MIN_INFERENCE_CONTEXT_TOKENS,
            maximum=MAX_INFERENCE_CONTEXT_TOKENS,
        )
        if isinstance(self.engine_options, SglangEngineOptions):
            pool = self.engine_options.max_total_tokens
            if pool is not None and not self.context_tokens <= pool <= self.context_tokens * self.capacity:
                raise InferenceModelContractError("SGLang token pool must cover one request and cannot exceed context times capacity")
        if not isinstance(self.resource_request, ResourceVector):
            raise TypeError("resource_request must be ResourceVector")
        if (
            self.resource_request.cpu_millicores < 1
            or self.resource_request.ram_bytes < 1
            or self.resource_request.process_slots < 1
        ):
            raise InferenceModelContractError(
                "resource_request requires CPU, RAM, and a process slot"
            )
        if self.resource_request.provider_slots_by_provider:
            raise InferenceModelContractError(
                "local model workers cannot reserve remote provider slots"
            )
        if not isinstance(self.gpu_uuids, tuple):
            raise InferenceModelContractError("gpu_uuids must be a tuple")
        gpu_uuids = []
        for index, gpu_uuid in enumerate(self.gpu_uuids):
            gpu_uuids.append(
                _matching_text(gpu_uuid, _STABLE_GPU_ID, f"gpu_uuids[{index}]")
            )
        if len(gpu_uuids) != len(set(gpu_uuids)):
            raise InferenceModelContractError("gpu_uuids must be unique")
        if set(self.resource_request.vram_bytes_by_device) != set(gpu_uuids):
            raise InferenceModelContractError(
                "resource_request VRAM devices must exactly match gpu_uuids"
            )
        if any(
            amount < 1
            for amount in self.resource_request.vram_bytes_by_device.values()
        ):
            raise InferenceModelContractError(
                "selected GPU VRAM reservations must be positive"
            )
        if self.engine in {"vllm", "sglang", "exllamav3", "ninfer", "strata", "tqllm", "magnitude"} and not gpu_uuids:
            raise InferenceModelContractError(f"{self.engine} requires at least one GPU")
        if self.engine in {"exllamav3", "ninfer", "strata", "tqllm", "magnitude"} or self.runtime_build == "hyperqwen":
            if len(gpu_uuids) != 1:
                raise InferenceModelContractError("this specialized runtime currently supports one selected GPU")
        if self.engine in {"tqllm", "magnitude"} and self.resource_request.process_slots < 2:
            raise InferenceModelContractError("native inference engines require at least two process slots for supervised startup")
        if self.engine == "strata" and self.context_tokens > 262144:
            raise InferenceModelContractError("Strata context cannot exceed the model's native 262144-token window")
        if self.engine == "strata" and not 1 <= self.capacity <= 8:
            raise InferenceModelContractError("Strata supports between 1 and 8 managed sequences per instance")
        if isinstance(self.engine_options, ExllamaV3EngineOptions):
            if (self.context_tokens * self.capacity) % 256 != 0:
                raise InferenceModelContractError(
                    "ExL3 cache size (context_tokens * capacity) must be a multiple of 256"
                )
        if isinstance(self.engine_options, NinferEngineOptions):
            if self.context_tokens < 2048:
                raise InferenceModelContractError("NInfer requires at least 2048 context tokens")
            if self.engine_options.host_kv_mib * 1024**2 >= self.resource_request.ram_bytes:
                raise InferenceModelContractError("NInfer host cache must leave reserved RAM for working memory")
        if self.runtime_build == "hyperqwen":
            options = self.engine_options
            if (not options.enforce_eager or options.kv_cache_dtype != "bfloat16"
                    or options.trust_remote_code or options.dflash_tokens is not None
                    or options.quantization is not None or options.dtype != "bfloat16"
                    or options.tool_parser != "qwen3_coder" or options.reasoning_parser != "qwen3"
                    or not options.prefix_caching or options.mm_processor_kwargs or options.limit_mm_per_prompt):
                raise InferenceModelContractError("HyperQwen requires the conservative eager BF16, text-only Qwen tool/reasoning profile")
        if isinstance(self.engine_options, LlamaCppEngineOptions):
            split = self.engine_options.tensor_split
            if self.engine_options.split_mode == "none" and len(gpu_uuids) > 1:
                raise InferenceModelContractError("none split mode requires selecting only the one GPU to use")
            if self.engine_options.split_mode == "row" and (len(gpu_uuids) < 2 or self.engine_options.gpu_layers == 0):
                raise InferenceModelContractError("row split mode requires at least two selected GPUs with offload")
            if self.engine_options.main_gpu_uuid is not None and self.engine_options.main_gpu_uuid not in gpu_uuids:
                raise InferenceModelContractError("main GPU must be one of the selected stable GPU identities")
            cache_types = {self.engine_options.kv_cache_dtype, self.engine_options.kv_cache_dtype_v} - {None}
            allowed_cache_types = (BUUN_KV_CACHE_DTYPES if self.runtime_build == "buun" else
                                   ROTOR_KV_CACHE_DTYPES if self.runtime_build == "rotor" else
                                   LLAMAMPERE_KV_CACHE_DTYPES if self.runtime_build == "llamampere" else
                                   BEELLAMA_KV_CACHE_DTYPES if self.runtime_build == "beellama" else LLAMA_KV_CACHE_DTYPES)
            if cache_types - allowed_cache_types:
                raise InferenceModelContractError("selected cache types require the qualified Buun or Rotor runtime that implements them")
            options = self.engine_options
            compressed_tail = bool(cache_types & {"sjkvarn4", "kvarn4", "kvarn5"})
            if options.kv_tail_tokens is not None and not compressed_tail:
                raise InferenceModelContractError("exact KV tail requires an SJ-KVaRN or KVarN cache")
            if compressed_tail and options.kv_tail_tokens is None:
                raise InferenceModelContractError("compressed cache requires an explicit exact KV tail")
            if options.kv_tail_tokens is not None and options.kv_tail_tokens >= self.request_context_tokens:
                raise InferenceModelContractError("exact KV tail must be smaller than each slot context")
            if options.reasoning_effort is not None and self.preset_ref != "local.llama-cpp-stock-next":
                raise InferenceModelContractError("native reasoning effort requires the qualified stock-next runtime; accepted levels depend on the model template")
            if options.speculation is not None and self.preset_ref != "local.llama-cpp-stock-next":
                raise InferenceModelContractError("speculation requires the optional qualified stock-next runtime")
            if options.cpu_expert_cache is not None and self.runtime_build != "expert-cache":
                raise InferenceModelContractError("CPU expert cache requires its separate optional runtime")
            if self.runtime_build == "expert-cache" and options.cpu_expert_cache is None:
                raise InferenceModelContractError("expert-cache runtime requires an explicit expert-slot count")
            if self.runtime_build in {"llamampere", "beellama", "ik", "expert-cache"} and (len(gpu_uuids) != 1 or options.gpu_layers == 0):
                raise InferenceModelContractError("this optional runtime is currently qualified for one GPU with offload")
            # The exact installed lock is checked by the runtime resolver.
            # Two-device fixed TurboQuant is distinct from TCQ and dynamic VBR.
            two_gpu_fixed_turbo4 = (
                self.runtime_build == "buun" and len(gpu_uuids) == 2
                and self.engine_options.kv_cache_dtype == "turbo4"
                and self.engine_options.kv_cache_dtype_v in {None, "turbo4"}
                and self.engine_options.split_mode == "layer"
                and self.engine_options.gpu_layers != 0
                and self.engine_options.buun_vbr is None
            )
            if cache_types - LLAMA_KV_CACHE_DTYPES and not two_gpu_fixed_turbo4 and (
                len(gpu_uuids) != 1 or self.engine_options.gpu_layers == 0
            ):
                raise InferenceModelContractError("TurboQuant/TCQ/VBR requires one selected GPU with offload, except qualified Buun TurboQuant 4 on two GPUs in layer mode")
            vbr = self.engine_options.buun_vbr
            if vbr is not None and vbr.vram_mib * 1024**2 >= self.resource_request.vram_bytes_by_device[gpu_uuids[0]]:
                raise InferenceModelContractError("VBR KV memory must leave reserved VRAM for model weights and compute")
            if self.preset_ref in _CPU_ONLY_PRESET_REFS and (
                gpu_uuids or self.engine_options.gpu_layers != 0 or split
            ):
                raise InferenceModelContractError(
                    "the qualified stock llama.cpp runtime is CPU-only; "
                    "GPU reservations, GPU layers, and tensor split are unavailable"
                )
            if len(gpu_uuids) > 1 and len(split) != len(gpu_uuids):
                raise InferenceModelContractError(
                    "multi-GPU llama.cpp requires one tensor split per GPU"
                )
            if len(gpu_uuids) <= 1 and split:
                raise InferenceModelContractError(
                    "tensor_split is only valid for multi-GPU llama.cpp"
                )
            if not gpu_uuids and self.engine_options.gpu_layers != 0:
                raise InferenceModelContractError(
                    "CPU-only llama.cpp requires gpu_layers=0"
                )
        object.__setattr__(self, "instance_id", instance_id)
        object.__setattr__(self, "preset_ref", preset_ref)
        object.__setattr__(self, "served_model_id", served_model_id)
        object.__setattr__(self, "supported_roles", tuple(sorted(roles)))
        object.__setattr__(self, "gpu_uuids", tuple(gpu_uuids))

    @property
    def component_id(self) -> str:
        return f"inference.model.{self.instance_id}"

    @property
    def operation_id(self) -> str:
        return f"runtime-{self.component_id}"

    @property
    def route_ref(self) -> str:
        return f"local.{self.instance_id}"

    @property
    def required_component_id(self) -> str:
        return _PRESET_RUNTIME[self.preset_ref][2]

    @property
    def request_context_tokens(self) -> int:
        # llama.cpp --ctx-size is the shared arena with explicit --parallel.
        # Budget conservatively before runtime padding; never multiply memory
        # behind an existing resource reservation. vLLM uses --max-model-len.
        if self.engine in {"llama_cpp", "tqllm"}:
            return self.context_tokens // self.capacity
        return self.context_tokens

    @property
    def semantic_sha256(self) -> str:
        return _digest(self.as_dict())

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "instance_id": self.instance_id,
            "preset_ref": self.preset_ref,
            "engine": self.engine,
            "runtime_build": self.runtime_build,
            "port": self.port,
            "served_model_id": self.served_model_id,
            "model_binding": self.model_binding.as_dict(),
            **({"projector_binding": self.projector_binding.as_dict()} if self.projector_binding is not None else {}),
            **({"draft_model_binding": self.draft_model_binding.as_dict()} if self.draft_model_binding is not None else {}),
            **({"companion_model_binding": self.companion_model_binding.as_dict()} if self.companion_model_binding is not None else {}),
            "supported_roles": list(self.supported_roles),
            "capacity": self.capacity,
            "context_tokens": self.context_tokens,
            "resource_request": self.resource_request.as_dict(),
            "gpu_uuids": list(self.gpu_uuids),
            "engine_options": self.engine_options.as_dict(),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "InferenceModelLaunchConfiguration":
        fields = _strict_fields(
            value,
            required=frozenset(
                {
                    "schema_version",
                    "instance_id",
                    "preset_ref",
                    "engine",
                    "runtime_build",
                    "port",
                    "served_model_id",
                    "model_binding",
                    "supported_roles",
                    "capacity",
                    "context_tokens",
                    "resource_request",
                    "gpu_uuids",
                    "engine_options",
                }
            ),
            optional=frozenset({"projector_binding", "draft_model_binding", "companion_model_binding"}),
            path="inference_model_launch",
        )
        roles = fields["supported_roles"]
        gpu_uuids = fields["gpu_uuids"]
        if isinstance(roles, (str, bytes, bytearray)) or not isinstance(
            roles, Sequence
        ):
            raise InferenceModelContractError("supported_roles must be an array")
        if isinstance(gpu_uuids, (str, bytes, bytearray)) or not isinstance(
            gpu_uuids, Sequence
        ):
            raise InferenceModelContractError("gpu_uuids must be an array")
        engine = fields["engine"]
        options: InferenceEngineOptions
        if engine == "vllm":
            options = VllmEngineOptions.from_dict(fields["engine_options"])
        elif engine == "sglang":
            options = SglangEngineOptions.from_dict(fields["engine_options"])
        elif engine == "exllamav3":
            options = ExllamaV3EngineOptions.from_dict(fields["engine_options"])
        elif engine == "strata":
            options = (StrataQwen36EngineOptions if fields["preset_ref"] == "local.strata-qwen36"
                       else StrataEngineOptions).from_dict(fields["engine_options"])
        elif engine == "tqllm":
            options = TqllmEngineOptions.from_dict(fields["engine_options"])
        elif engine == "magnitude":
            options = MagnitudeEngineOptions.from_dict(fields["engine_options"])
        elif engine == "ninfer":
            options = NinferEngineOptions.from_dict(fields["engine_options"])
        elif engine == "llama_cpp":
            options = LlamaCppEngineOptions.from_dict(fields["engine_options"])
        else:
            raise InferenceModelContractError("engine is unsupported")
        return cls(
            schema_version=fields["schema_version"],
            instance_id=fields["instance_id"],
            preset_ref=fields["preset_ref"],
            engine=engine,
            runtime_build=fields["runtime_build"],
            port=fields["port"],
            served_model_id=fields["served_model_id"],
            model_binding=model_binding_from_dict(fields["model_binding"]),
            projector_binding=model_binding_from_dict(fields["projector_binding"]) if fields.get("projector_binding") is not None else None,
            draft_model_binding=model_binding_from_dict(fields["draft_model_binding"]) if fields.get("draft_model_binding") is not None else None,
            companion_model_binding=model_binding_from_dict(fields["companion_model_binding"]) if fields.get("companion_model_binding") is not None else None,
            supported_roles=tuple(roles),
            capacity=fields["capacity"],
            context_tokens=fields["context_tokens"],
            resource_request=ResourceVector.from_dict(fields["resource_request"]),
            gpu_uuids=tuple(gpu_uuids),
            engine_options=options,
        )


@dataclass(frozen=True)
class InferenceResolvedRuntime:
    """A qualified installed runtime resolved before command compilation."""

    component_id: str
    engine: InferenceEngine
    runtime_build: InferenceRuntimeBuild
    executable: Path
    version_ref: str
    runtime_identity_sha256: str
    working_directory: Path
    native_component_root: Path | None = None
    llama_load_mode: bool = False
    strata_qwen36_support: bytes | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        _matching_text(self.component_id, _IDENTIFIER, "runtime.component_id")
        _boolean(self.llama_load_mode, "runtime.llama_load_mode")
        if self.strata_qwen36_support is not None and (
                self.engine != "strata" or type(self.strata_qwen36_support) is not bytes
                or not 1 <= len(self.strata_qwen36_support) <= 128 * 1024):
            raise InferenceModelContractError("Strata Qwen3.6 support must be bounded trusted source bytes")
        if self.llama_load_mode and self.engine != "llama_cpp":
            raise InferenceModelContractError("load-mode capability requires llama.cpp")
        if self.engine not in {"vllm", "llama_cpp", "sglang", "exllamav3", "ninfer", "strata", "tqllm", "magnitude"}:
            raise InferenceModelContractError("runtime.engine is unsupported")
        if self.runtime_build not in {"vllm", "stock", "buun", "rotor", "prism", "sglang", "llamampere", "beellama", "ik", "expert-cache", "exllamav3", "ninfer", "hyperqwen", "strata", "tqllm", "magnitude"}:
            raise InferenceModelContractError("runtime.runtime_build is unsupported")
        if not any(self.engine == engine and self.runtime_build == build
                   for engine, build, _ in _PRESET_RUNTIME.values()):
            raise InferenceModelContractError("runtime engine/build pair is invalid")
        executable = _real_path(self.executable, "runtime.executable", directory=False)
        working_directory = _real_path(
            self.working_directory,
            "runtime.working_directory",
            directory=True,
        )
        _matching_text(self.version_ref, _VERSION_REF, "runtime.version_ref")
        _matching_text(
            self.runtime_identity_sha256,
            _SHA256,
            "runtime.runtime_identity_sha256",
        )
        object.__setattr__(self, "executable", executable)
        object.__setattr__(self, "working_directory", working_directory)
        if self.native_component_root is not None:
            root = _real_path(self.native_component_root, "runtime.native_component_root", directory=True)
            target = root / "components" / self.component_id
            if target not in executable.parents:
                raise InferenceModelContractError("native runtime executable must belong to its component tree")
            object.__setattr__(self, "native_component_root", root)


@dataclass(frozen=True)
class InferenceResolvedModel:
    """An immutable local model path resolved from an exact model binding."""

    binding: InferenceModelBinding
    private_path: Path
    size_bytes: int
    content_identity_sha256: str

    projector: InferenceResolvedModel | None = None
    draft: InferenceResolvedModel | None = None
    companion: InferenceResolvedModel | None = None
    companion_role: str = "shard"

    @property
    def total_size_bytes(self) -> int:
        return (self.size_bytes + (self.projector.size_bytes if self.projector is not None else 0)
                + (self.draft.size_bytes if self.draft is not None else 0)
                + (self.companion.size_bytes if self.companion is not None else 0))

    def __post_init__(self) -> None:
        if not isinstance(self.binding, (
            HuggingFaceSnapshotBinding,
            HuggingFaceFileBinding,
            ProductArtifactBinding,
        )):
            raise TypeError("resolved model binding has an unsupported type")
        if self.companion_role not in {"shard", "vocabulary"}:
            raise InferenceModelContractError("resolved companion role is unsupported")
        if self.companion_role == "vocabulary" and (
                self.companion is None or self.draft is None
                or not isinstance(self.companion.binding, HuggingFaceFileBinding)
                or not self.companion.binding.filename.endswith(".txt")):
            raise InferenceModelContractError("resolved vocabulary needs a distinct exact vocabulary file and draft")
        if self.draft is not None and self.companion is None:
            if (not isinstance(self.draft, InferenceResolvedModel) or self.draft.draft is not None
                    or self.draft.projector is not None or self.projector is not None
                    or not isinstance(self.binding, HuggingFaceSnapshotBinding)
                    or not isinstance(self.draft.binding, HuggingFaceSnapshotBinding)
                    or self.draft.binding == self.binding
                    or self.draft.content_identity_sha256 == self.content_identity_sha256):
                raise InferenceModelContractError("resolved draft must be a distinct single snapshot")
        if self.projector is not None:
            if (not isinstance(self.projector, InferenceResolvedModel) or self.projector.projector is not None or self.projector.draft is not None
                    or isinstance(self.binding, HuggingFaceSnapshotBinding)
                    or isinstance(self.projector.binding, HuggingFaceSnapshotBinding)
                    or self.projector.content_identity_sha256 == self.content_identity_sha256):
                raise InferenceModelContractError("resolved projector must be a distinct single GGUF file")
        private_path = _real_path(
            self.private_path,
            "resolved_model.private_path",
            directory=isinstance(self.binding, HuggingFaceSnapshotBinding),
        )
        _integer(
            self.size_bytes,
            "resolved_model.size_bytes",
            minimum=1,
            maximum=2**63 - 1,
        )
        _matching_text(
            self.content_identity_sha256,
            _SHA256,
            "resolved_model.content_identity_sha256",
        )
        if isinstance(self.binding, ProductArtifactBinding):
            expected = self.binding.artifact_id.removeprefix("sha256:")
            if self.content_identity_sha256 != expected:
                raise InferenceModelContractError(
                    "resolved artifact content identity differs from artifact_id"
                )
        if self.companion is not None:
            if (not isinstance(self.binding, HuggingFaceFileBinding)
                    or not isinstance(self.companion.binding, HuggingFaceFileBinding)
                    or any(getattr(self.companion, part) is not None for part in ("companion", "draft", "projector"))
                    or self.projector is not None or (self.draft is not None and
                        (not isinstance(self.draft.binding, HuggingFaceFileBinding) or any(
                            getattr(self.draft, part) is not None for part in ("companion", "draft", "projector"))))):
                raise InferenceModelContractError("resolved Strata inputs must be distinct single GGUF files")
            paths = [private_path, self.companion.private_path] + ([self.draft.private_path] if self.draft else [])
            if len(paths) != len(set(paths)):
                raise InferenceModelContractError("resolved Strata inputs must not alias each other")
        if isinstance(self.binding, HuggingFaceFileBinding):
            expected = (_digest({"shards": [self.binding.sha256, self.companion.content_identity_sha256]})
                        if self.companion is not None and self.companion_role == "shard" else self.binding.sha256)
            if self.content_identity_sha256 != expected:
                raise InferenceModelContractError(
                    "resolved Hugging Face file content identity differs from binding"
                )
        object.__setattr__(self, "private_path", private_path)


@dataclass(frozen=True)
class InferenceEngineLaunch:
    """Internal exact launch material; execute only with ``shell=False``."""

    engine: InferenceEngine
    runtime_build: InferenceRuntimeBuild
    component_id: str
    instance_id: str
    served_model_id: str
    port: int
    argv: tuple[str, ...]
    environment: Mapping[str, str]
    cwd: Path
    support_script: Path | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.argv, tuple) or not self.argv:
            raise InferenceModelContractError("launch argv must be a non-empty tuple")
        if len(self.argv) > 256:
            raise InferenceModelContractError("launch argv exceeds its bound")
        if any(
            not isinstance(item, str)
            or not item
            or "\0" in item
            or len(item.encode("utf-8")) > 16_384
            for item in self.argv
        ):
            raise InferenceModelContractError("launch argv contains an invalid token")
        if not isinstance(self.environment, Mapping) or any(
            not isinstance(key, str)
            or not key
            or "\0" in key
            or not isinstance(value, str)
            or "\0" in value
            for key, value in self.environment.items()
        ):
            raise InferenceModelContractError(
                "launch environment must be a string mapping"
            )
        cwd = _real_path(self.cwd, "launch.cwd", directory=True)
        if self.support_script is not None and (
                not isinstance(self.support_script, Path) or not self.support_script.is_absolute()
                or str(self.support_script) not in self.argv):
            raise InferenceModelContractError("launch support script must be an exact absolute argv path")
        object.__setattr__(
            self,
            "environment",
            MappingProxyType(dict(sorted(self.environment.items()))),
        )
        object.__setattr__(self, "cwd", cwd)

    @property
    def argv_sha256(self) -> str:
        return _digest(list(self.argv))

    @property
    def contract_sha256(self) -> str:
        """Versioned compiled engine material, excluding host wrappers."""
        return _digest({"schema_version": 1, "argv": list(self.argv),
                        "environment": dict(self.environment), "cwd": str(self.cwd)})

    def audit_projection(self) -> dict[str, Any]:
        """Return content-free launch evidence without paths or env values."""

        return {
            "schema_version": INFERENCE_MODEL_CONTRACT_SCHEMA_VERSION,
            "engine": self.engine,
            "runtime_build": self.runtime_build,
            "component_id": self.component_id,
            "instance_id": self.instance_id,
            "served_model_id": self.served_model_id,
            "host": INFERENCE_PRIVATE_HOST,
            "port": self.port,
            "argv_token_count": len(self.argv),
            "argv_sha256": self.argv_sha256,
            "environment_keys": sorted(self.environment),
            "shell": False,
        }


def validate_inference_memory_request(
    configuration: InferenceModelLaunchConfiguration, model: InferenceResolvedModel,
) -> None:
    options = configuration.engine_options
    if isinstance(options, StrataQwen36EngineOptions):
        from .strata_qwen36_runtime_support import required_process_ram_bytes
        # Upstream's 32 GiB guideline is total system memory. This process
        # reserves the actual model bytes plus its working headroom, in bytes.
        if configuration.resource_request.ram_bytes < required_process_ram_bytes(model.total_size_bytes):
            raise InferenceModelContractError("Strata Qwen3.6 reserved RAM must cover mapped weights, the resident arena and working headroom (twice the model size plus 4 GiB)")
        if configuration.resource_request.process_slots < 4:
            raise InferenceModelContractError("Strata Qwen3.6 requires at least four process slots")
        if next(iter(configuration.resource_request.vram_bytes_by_device.values())) < 8 * 1024**3:
            raise InferenceModelContractError("Strata Qwen3.6 requires at least 8 GiB reserved VRAM")
    if isinstance(options, NinferEngineOptions):
        # This binary has no byte-budget control. Admit only the measured model
        # envelope, with headroom above its 16.5 GiB observed peak, until a new
        # profile has its own memory qualification. Do not extrapolate by size.
        if (model.content_identity_sha256 != "7f2a0086a071ee932c66106e1552d118a85cfec8ddef13c67a54cd64abb39706"
                or configuration.context_tokens > 16384 or configuration.capacity > 2
                or options.prefill_chunk > 256):
            raise InferenceModelContractError(
                "NInfer currently requires the qualified Qwen3.8-27B RTX 3090 model, "
                "at most two 16K slots and a prefill chunk no larger than 256")
        if next(iter(configuration.resource_request.vram_bytes_by_device.values())) < 20 * 1024**3:
            raise InferenceModelContractError("NInfer requires at least 20 GiB of reserved VRAM for this qualified profile")
        if configuration.resource_request.ram_bytes < 8 * 1024**3 + options.host_kv_mib * 1024**2:
            raise InferenceModelContractError("NInfer requires 8 GiB of reserved working RAM plus its host KV cache")
    if (isinstance(options, VllmEngineOptions) and options.dflash_tokens is not None
            and not options.wsl_pin_memory and platform.system() == "Linux"
            and "microsoft" in (platform.release() + platform.version()).lower()):
        raise InferenceModelContractError(
            "DFlash on WSL requires explicit pinned-memory opt-in and sufficient host RAM")
    if configuration.runtime_build == "hyperqwen" and configuration.resource_request.ram_bytes < model.total_size_bytes + 8 * 1024**3:
        raise InferenceModelContractError("HyperQwen preparation requires reserved RAM for the full model plus 8 GiB of working memory")
    if isinstance(options, StrataEngineOptions):
        if configuration.resource_request.ram_bytes < 8 * 1024**3:
            raise InferenceModelContractError("Strata requires at least 8 GiB reserved working RAM; larger resident budgets improve speed")
        if configuration.resource_request.process_slots < 4:
            raise InferenceModelContractError("Strata requires at least four process slots for preparation and serving")
        if next(iter(configuration.resource_request.vram_bytes_by_device.values())) < 6 * 1024**3:
            raise InferenceModelContractError("Strata requires at least 6 GiB reserved VRAM plus the selected free reserve")
    if model.draft is not None and configuration.engine not in {"strata", "tqllm"} and configuration.resource_request.ram_bytes <= model.total_size_bytes:
        raise InferenceModelContractError(
            "DFlash loading requires reserved RAM above the combined target and draft file sizes, "
            "plus context and working memory")
    if model.projector is not None and configuration.resource_request.ram_bytes <= model.projector.size_bytes:
        raise InferenceModelContractError("Projector loading requires reserved RAM above the projector file size, plus context and working memory")
    if isinstance(options, LlamaCppEngineOptions) and (options.mlock or not options.mmap or options.cpu_expert_cache is not None):
        if configuration.resource_request.ram_bytes <= model.total_size_bytes:
            raise InferenceModelContractError(
                "Locked or unmapped model loading requires reserving more RAM than the full model file "
                "size, with additional room for context and working memory"
            )


def compile_inference_engine_launch(
    configuration: InferenceModelLaunchConfiguration,
    runtime: InferenceResolvedRuntime,
    model: InferenceResolvedModel,
    *,
    cache_root: str | Path,
    require_provisioned_cache: bool = True,
) -> InferenceEngineLaunch:
    """Compile one reviewed configuration to an exact private-engine argv."""

    if not isinstance(configuration, InferenceModelLaunchConfiguration):
        raise TypeError("configuration must be InferenceModelLaunchConfiguration")
    if not isinstance(runtime, InferenceResolvedRuntime):
        raise TypeError("runtime must be InferenceResolvedRuntime")
    if not isinstance(model, InferenceResolvedModel):
        raise TypeError("model must be InferenceResolvedModel")
    if runtime.component_id != configuration.required_component_id:
        raise InferenceModelContractError(
            "resolved runtime component differs from the selected preset"
        )
    if (
        runtime.engine != configuration.engine
        or runtime.runtime_build != configuration.runtime_build
    ):
        raise InferenceModelContractError(
            "resolved runtime differs from launch configuration"
        )
    if model.binding != configuration.model_binding:
        raise InferenceModelContractError(
            "resolved model differs from launch configuration"
        )
    if (model.projector.binding if model.projector is not None else None) != configuration.projector_binding:
        raise InferenceModelContractError("resolved projector differs from launch configuration")
    if (model.draft.binding if model.draft is not None else None) != configuration.draft_model_binding:
        raise InferenceModelContractError("resolved draft differs from launch configuration")
    if (model.companion.binding if model.companion is not None else None) != configuration.companion_model_binding:
        raise InferenceModelContractError("resolved companion differs from launch configuration")
    validate_inference_memory_request(configuration, model)
    if configuration.request_context_tokens < MIN_INFERENCE_CONTEXT_TOKENS:
        raise InferenceModelContractError(
            "shared context must provide at least 512 tokens per concurrent slot"
        )
    if type(require_provisioned_cache) is not bool:
        raise TypeError("require_provisioned_cache must be boolean")
    # A pure load preview must not create cache directories. Startup retains
    # the strict provisioning check before any subprocess can be launched.
    if require_provisioned_cache:
        cache = _real_path(cache_root, "cache_root", directory=True)
    else:
        cache = Path(cache_root).resolve(strict=False)
        if cache.exists() and not cache.is_dir():
            raise InferenceModelContractError("cache_root must be a directory")
    engine_cache = cache / "inference" / configuration.engine
    if require_provisioned_cache and not engine_cache.is_dir():
        raise InferenceModelContractError(
            "engine cache directory must be provisioned before compilation"
        )
    engine_cache = engine_cache.resolve(strict=require_provisioned_cache)
    support_script = None

    # Automatic CPU pools follow the reviewed reservation, rather than every
    # host core. Kernel process limits remain the enforcement boundary.
    cpu_threads = max(1, min(4096, configuration.resource_request.cpu_millicores // 1000))
    environment = {
        "OMP_NUM_THREADS": str(cpu_threads),
        "MKL_NUM_THREADS": str(cpu_threads),
        "OPENBLAS_NUM_THREADS": str(cpu_threads),
        "NUMEXPR_NUM_THREADS": str(min(64, cpu_threads)),
        "NUMEXPR_MAX_THREADS": str(min(64, cpu_threads)),
        "MAX_JOBS": str(min(4, cpu_threads)),
        "TORCHINDUCTOR_COMPILE_THREADS": str(min(4, cpu_threads)),
        "CUDA_VISIBLE_DEVICES": ",".join(configuration.gpu_uuids),
        "DO_NOT_TRACK": "1",
        "HF_DATASETS_OFFLINE": "1",
        "HF_HOME": str(engine_cache / "huggingface"),
        "HF_HUB_CACHE": str(engine_cache / "huggingface" / "hub"),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_HUB_OFFLINE": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "TRANSFORMERS_OFFLINE": "1",
    }
    if configuration.engine == "vllm":
        if not isinstance(configuration.engine_options, VllmEngineOptions):
            raise InferenceModelContractError(
                "vLLM launch requires vLLM engine options"
            )
        environment.update(
            {
                "CUDA_MODULE_LOADING": "LAZY",
                "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
                "TORCHINDUCTOR_CACHE_DIR": str(engine_cache / "torchinductor"),
                "TRITON_CACHE_DIR": str(engine_cache / "triton"),
                "VLLM_NO_USAGE_STATS": "1",
                # Isolate inference from creative/speech and third-party plugins.
                "VLLM_PLUGINS": "",
            }
        )
        # WSL disables pinned/UVA memory by default. Older vLLM releases (< 0.34)
        # require forcing the V1 runner on WSL2; vLLM >= 0.34 removed Model Runner
        # V1 (raising ValueError if VLLM_USE_V2_MODEL_RUNNER=0 is set) and falls
        # back to NonUvaBuffer natively on WSL2.
        vllm_ver_match = re.match(r"^v?(\d+)\.(\d+)(?:\.(\d+))?", runtime.version_ref.strip())
        vllm_semver = (
            (int(vllm_ver_match.group(1)), int(vllm_ver_match.group(2)), int(vllm_ver_match.group(3) or 0))
            if vllm_ver_match is not None
            else None
        )
        if (
            platform.system() == "Linux"
            and "microsoft" in (platform.release() + platform.version()).lower()
            and (vllm_semver is None or vllm_semver < (0, 34, 0))
        ):
            environment["VLLM_USE_V2_MODEL_RUNNER"] = "0"
        # FlashInfer sampling can JIT-compile even with eager inference.
        # Its supported native sampler avoids requiring a CUDA toolkit.
        if (platform.system() == "Linux" and shutil.which("nvcc") is None
                and not Path("/usr/local/cuda/bin/nvcc").is_file()):
            environment["VLLM_USE_FLASHINFER_SAMPLER"] = "0"
        options = configuration.engine_options
        if options.dflash_tokens is not None:
            environment["VLLM_USE_V2_MODEL_RUNNER"] = "1"
            if options.wsl_pin_memory:
                environment["VLLM_WSL2_ENABLE_PIN_MEMORY"] = "1"
        utilization = (
            f"{options.gpu_memory_utilization_basis_points / 10_000:.4f}"
        ).rstrip("0").rstrip(".")
        argv = [
            str(runtime.executable),
            "serve",
            str(model.private_path),
            "--host",
            INFERENCE_PRIVATE_HOST,
            "--port",
            str(configuration.port),
            "--served-model-name",
            configuration.served_model_id,
            "--dtype",
            options.dtype,
            "--gpu-memory-utilization",
            utilization,
            "--max-model-len",
            str(configuration.context_tokens),
            "--max-num-seqs",
            str(configuration.capacity),
            "--tensor-parallel-size",
            str(len(configuration.gpu_uuids)),
        ]
        if configuration.runtime_build == "hyperqwen":
            environment.update({"VLLM_MARLIN_INPUT_DTYPE": "int8", "VLLM_MARLIN_INT8_INCLUDE_RE": "mlp",
                                "VLLM_USE_FLASHINFER_SAMPLER": "0", "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:False"})
            argv.extend(("--prepared-cache", str(engine_cache / "hyperqwen-prepared"),
                         "--source-identity", model.content_identity_sha256,
                         "--max-num-batched-tokens", "512", "--language-model-only",
                         "--attention-backend", "FLASH_ATTN", "--mamba-ssm-cache-dtype", "float16",
                         "--tool-strict-level", "parameter", "--mamba-cache-mode", "align"))
        if options.kv_cache_dtype is not None:
            argv.extend(("--kv-cache-dtype", options.kv_cache_dtype))
        if options.quantization is not None:
            argv.extend(("--quantization", options.quantization))
        if options.trust_remote_code:
            argv.append("--trust-remote-code")
        if options.enforce_eager:
            argv.append("--enforce-eager")
        argv.append("--enable-prefix-caching" if options.prefix_caching
                    else "--no-enable-prefix-caching")
        if options.tool_parser is not None:
            argv.extend(
                ("--enable-auto-tool-choice", "--tool-call-parser", options.tool_parser)
            )
        if options.reasoning_parser is not None:
            argv.extend(("--reasoning-parser", options.reasoning_parser))
        if model.draft is not None:
            argv.extend(("--speculative-config", json.dumps({
                "method": "dflash", "model": str(model.draft.private_path),
                "num_speculative_tokens": options.dflash_tokens,
            }, sort_keys=True, separators=(",", ":"))))
        if options.mm_processor_kwargs:
            argv.extend(("--mm-processor-kwargs", json.dumps(thaw_json_value(options.mm_processor_kwargs), sort_keys=True, separators=(",", ":"))))
        if options.limit_mm_per_prompt:
            argv.extend(("--limit-mm-per-prompt", json.dumps(dict(options.limit_mm_per_prompt), sort_keys=True, separators=(",", ":"))))
    elif configuration.engine == "exllamav3":
        options = configuration.engine_options
        if not isinstance(options, ExllamaV3EngineOptions):
            raise InferenceModelContractError(
                "ExL3 launch requires ExllamaV3EngineOptions"
            )
        environment.update(
            {
                "CUDA_MODULE_LOADING": "LAZY",
                "TORCH_EXTENSIONS_DIR": str(engine_cache / "torch-extensions"),
                "TRITON_CACHE_DIR": str(engine_cache / "triton"),
                "TORCHINDUCTOR_CACHE_DIR": str(engine_cache / "torchinductor"),
                "XDG_CACHE_HOME": str(engine_cache / "xdg"),
            }
        )
        argv = [str(runtime.executable), "--model", str(model.private_path),
                "--host", INFERENCE_PRIVATE_HOST, "--port", str(configuration.port),
                "--model-id", configuration.served_model_id,
                "--context", str(configuration.context_tokens), "--capacity", str(configuration.capacity),
                "--cache-dtype", options.kv_cache_dtype, "--chunk-size", str(options.chunk_size),
                "--gpu-reserve-mib", str(options.gpu_reserve_mib),
                "--vram-budget-mib", str(configuration.resource_request.vram_bytes_by_device[configuration.gpu_uuids[0]] // 1024**2),
                "--state", str(engine_cache / configuration.instance_id)]
    elif configuration.engine in {"tqllm", "magnitude"}:
        options = configuration.engine_options
        argv = [str(runtime.executable), "--model", str(model.private_path),
                "--model-id", configuration.served_model_id, "--port", str(configuration.port),
                "--context", str(configuration.context_tokens), "--capacity", str(configuration.capacity),
                "--gpu", configuration.gpu_uuids[0],
                "--vram-budget-mib", str(configuration.resource_request.vram_bytes_by_device[configuration.gpu_uuids[0]] // 1024**2),
                "--state", str(engine_cache / configuration.instance_id)]
        if configuration.engine == "tqllm":
            argv.extend(("--kv", options.kv_cache_dtype, "--gpu-reserve-mib", str(options.gpu_reserve_mib),
                         "--prefill-chunk", str(options.prefill_chunk), "--gemm-rows", str(options.gemm_rows),
                         "--graph-cache", str(options.graph_cache), "--max-output-tokens", str(options.max_output_tokens),
                         "--prompt-cache", "on" if options.prompt_caching else "off",
                         "--reasoning", options.reasoning, "--reasoning-budget", str(options.reasoning_budget)))
            if model.draft is not None:
                argv.extend(("--draft", str(model.draft.private_path), "--vocabulary", str(model.companion.private_path)))
        else:
            environment["AR_HOST_RAM_BUDGET_BYTES"] = str(configuration.resource_request.ram_bytes)
            argv.extend(("--load-timeout", str(options.load_timeout_seconds),
                         "--repository", configuration.model_binding.repository_id,
                         "--revision", configuration.model_binding.revision,
                         "--filename", configuration.model_binding.filename,
                         "--model-view-root", str(cache / "inference" / "vllm" / "huggingface" / "agent-rocko-views" / "magnitude" / configuration.instance_id)))
    elif configuration.preset_ref == "local.strata-qwen36":
        options = configuration.engine_options
        support = runtime.strata_qwen36_support
        if support is None:
            raise InferenceModelContractError("Strata Qwen3.6 has no verified launcher support")
        helper_sha256 = hashlib.sha256(support).hexdigest()
        state = engine_cache / configuration.instance_id
        support_script = state / "launch-support" / (helper_sha256 + ".py")
        argv = [str(runtime.executable), "-I", "-B", str(support_script),
                "--runtime-root", str(runtime.working_directory),
                "--helper-sha256", helper_sha256, "--native", str(model.private_path),
                "--source-identity", model.content_identity_sha256,
                "--prepared-cache", str(cache / "inference" / "vllm" / "huggingface" / "agent-rocko-prepared" / "strata-qwen36"),
                "--state", str(state), "--host", INFERENCE_PRIVATE_HOST, "--port", str(configuration.port),
                "--model-id", configuration.served_model_id, "--context", str(configuration.context_tokens),
                "--parallel", str(configuration.capacity),
                "--ram-budget-bytes", str(configuration.resource_request.ram_bytes),
                "--vram-budget-mib", str(configuration.resource_request.vram_bytes_by_device[configuration.gpu_uuids[0]] // 1024**2),
                "--threads", str(cpu_threads), "--gpu-reserve-mib", str(options.gpu_reserve_mib),
                "--prefill", str(options.prefill_tokens), "--mtp", str(options.speculation_tokens),
                "--reasoning-effort", options.reasoning_effort, "--reasoning-budget", str(options.reasoning_budget)]
        environment.update(PYTHONPATH="", STRATA_RESIDENT_PIN="0", STRATA_KEEP_LEFTOVERS="1")
    elif configuration.engine == "strata":
        options = configuration.engine_options
        argv = [str(runtime.executable), "--native", str(model.private_path),
                "--companion", str(model.companion.private_path),
                "--native-name", Path(configuration.model_binding.filename).name,
                "--source-identity", model.content_identity_sha256,
                "--prepared-cache", str(cache / "inference" / "vllm" / "huggingface" / "agent-rocko-prepared" / "strata"),
                "--state", str(engine_cache / configuration.instance_id),
                "--host", INFERENCE_PRIVATE_HOST, "--port", str(configuration.port),
                "--model-id", configuration.served_model_id, "--context", str(configuration.context_tokens),
                "--ram-budget-mib", str(configuration.resource_request.ram_bytes // 1024**2),
                "--vram-budget-mib", str(configuration.resource_request.vram_bytes_by_device[configuration.gpu_uuids[0]] // 1024**2),
                "--threads", str(cpu_threads), "--gpu-reserve-mib", str(options.gpu_reserve_mib),
                "--prefill", str(options.prefill_tokens), "--speculation", str(options.speculation_tokens),
                "--reasoning-effort", options.reasoning_effort, "--reasoning-budget", str(options.reasoning_budget)]
        if configuration.capacity > 1:
            argv.extend(("--parallel", str(configuration.capacity)))
        if options.ple_io != "direct":
            argv.extend(("--ple-io", options.ple_io))
        if model.draft is not None:
            argv.extend(("--draft", str(model.draft.private_path), "--draft-identity", model.draft.content_identity_sha256))
        environment.update(STRATA_ROUTE_TAIL_SKIP="0",
                           STRATA_UNBUFFERED_LOAD="0" if options.ple_io in {"mmap", "ram"} else "1",
                           STRATA_EVICT_VRAM_PAGE_CACHE="1",
                           STRATA_RESIDENT_PIN="0", STRATA_DROP_CACHE_ON_EXIT="1")
    elif configuration.engine == "ninfer":
        options = configuration.engine_options
        argv = [str(runtime.executable), str(model.private_path), "--host", INFERENCE_PRIVATE_HOST,
                "--port", str(configuration.port), "--model-id", configuration.served_model_id,
                "--max-context", str(configuration.context_tokens),
                "--kv-capacity", str(configuration.context_tokens * configuration.capacity),
                "--max-concurrency", str(configuration.capacity),
                "--max-pending-requests", str(configuration.capacity * 2),
                "--prefill-chunk", str(options.prefill_chunk), "--max-prefill-lanes", "1",
                "--device", "0", "--host-kv-mib", str(options.host_kv_mib),
                "--host-state-slots", str(configuration.capacity), "--device-state-slots", str(configuration.capacity),
                "--max-request-mib", "4", "--media-cache-mib", "0", "--media-live-mib", "32",
                "--media-preprocess-threads", str(max(1, configuration.resource_request.cpu_millicores // 1000)),
                "--response-store-max-records", "16", "--response-store-max-mib", "8",
                "--default-max-tokens", "1024", "--max-output-tokens", str(configuration.context_tokens - 1),
                "--output-reservation-tokens", "0", "--kv-dtype", options.kv_cache_dtype]
        if options.greedy:
            argv.append("--greedy")
    elif configuration.engine == "sglang":
        options = configuration.engine_options
        if not isinstance(options, SglangEngineOptions):
            raise InferenceModelContractError("SGLang launch requires SGLang engine options")
        environment.update({
            "CUDA_MODULE_LOADING": "LAZY",
            "PYTHONPATH": "",
            "VLLM_PLUGINS": "",
            "TORCHINDUCTOR_CACHE_DIR": str(engine_cache / "torchinductor"),
            "TRITON_CACHE_DIR": str(engine_cache / "triton"),
            "TORCH_EXTENSIONS_DIR": str(engine_cache / "torch-extensions"),
            "SGLANG_JIT_CACHE_DIR": str(engine_cache / "sglang-jit"),
            "FLASHINFER_WORKSPACE_BASE": str(engine_cache / "flashinfer"),
            # Readiness observes completed engine warmup without generating
            # an extra token for every subsequent status/heartbeat request.
            "SGLANG_ENABLE_HEALTH_ENDPOINT_GENERATION": "0",
            "XDG_CACHE_HOME": str(engine_cache / "xdg"),
            "MAX_JOBS": str(max(1, min(4, configuration.resource_request.cpu_millicores // 1000))),
        })
        if platform.system() == "Linux" and Path("/usr/lib/wsl/lib/libcuda.so").is_file():
            # WSL2 exposes libcuda.so under /usr/lib/wsl/lib (not in CUDA stubs),
            # which FlashInfer/ninja JIT links via `-lcuda` using LIBRARY_PATH.
            environment["LIBRARY_PATH"] = "/usr/lib/wsl/lib"
        if options.watchdog_timeout_seconds is not None:
            # SGLang also has an independent warmup HTTP timeout (600s).
            # Apply the reviewed bound to both; omitted options retain defaults.
            environment["SGLANG_WARMUP_TIMEOUT"] = str(options.watchdog_timeout_seconds)
        utilization = f"{options.gpu_memory_utilization_basis_points / 10_000:.4f}".rstrip("0").rstrip(".")
        argv = [
            str(runtime.executable), "--model-path", str(model.private_path),
            "--host", INFERENCE_PRIVATE_HOST, "--port", str(configuration.port),
            "--served-model-name", configuration.served_model_id,
            "--dtype", options.dtype, "--kv-cache-dtype", options.kv_cache_dtype,
            "--mem-fraction-static", utilization,
            "--context-length", str(configuration.context_tokens),
            "--max-running-requests", str(configuration.capacity),
            "--max-queued-requests", str(configuration.capacity),
            "--tp-size", str(len(configuration.gpu_uuids)),
            "--chunked-prefill-size", str(options.chunked_prefill_size),
        ]
        for name, flag in (
            ("quantization", "--quantization"), ("tool_parser", "--tool-call-parser"),
            ("reasoning_parser", "--reasoning-parser"),
            ("attention_backend", "--attention-backend"),
            ("linear_attention_backend", "--linear-attn-backend"),
            ("max_total_tokens", "--max-total-tokens"),
            ("watchdog_timeout_seconds", "--watchdog-timeout"),
        ):
            value = getattr(options, name)
            if value is not None:
                argv.extend((flag, str(value)))
        if not options.prefix_caching:
            argv.append("--disable-radix-cache")
        if options.enforce_eager:
            argv.extend(("--cuda-graph-backend-decode", "disabled", "--cuda-graph-backend-prefill", "disabled"))
        if options.skip_server_warmup:
            argv.append("--skip-server-warmup")
    else:
        if not isinstance(configuration.engine_options, LlamaCppEngineOptions):
            raise InferenceModelContractError(
                "llama.cpp launch requires llama.cpp engine options"
            )
        options = configuration.engine_options
        argv = [
            str(runtime.executable),
            "--model",
            str(model.private_path),
            "--host",
            INFERENCE_PRIVATE_HOST,
            "--port",
            str(configuration.port),
            "--alias",
            configuration.served_model_id,
            "--n-gpu-layers",
            str(999 if configuration.runtime_build == "ik" and options.gpu_layers == "all" else options.gpu_layers),
            "--ctx-size",
            str(configuration.context_tokens),
            "--parallel",
            str(configuration.capacity),
            "--batch-size",
            str(options.batch_size),
            # Rotor does not expose the newer idle-cache switch. Its
            # supported cache-ram=0 below still disables the host cache.
            *(("--no-cache-idle-slots",) if configuration.runtime_build not in {"rotor", "ik", "llamampere", "beellama", "expert-cache"} else ()),
            "--cache-ram",
            "0",
            *(("-fit", "off") if configuration.runtime_build != "ik" else ()),
        ]
        if configuration.runtime_build == "ik":
            argv.append("--log-disable")
        if configuration.runtime_build == "llamampere":
            argv.extend(("--no-cache-disk", "--spec-type", "none"))
        if options.kv_tail_tokens is not None:
            if configuration.runtime_build == "llamampere":
                argv.extend(("--sjkvarn-tail", str(options.kv_tail_tokens), "--sjkvarn-tail-max", str(options.kv_tail_tokens)))
            else:
                argv.extend(("--kv-tail-tokens", str(options.kv_tail_tokens)))
        if options.cpu_expert_cache is not None:
            argv.extend(("--cpu-moe", "--moe-expert-cache", str(options.cpu_expert_cache), "--moe-expert-cache-inserts", "4", "--spec-type", "none"))
        if configuration.preset_ref == "local.llama-cpp-stock-next":
            argv.extend(("--spec-type", {None: "none", "none": "none", "mtp": "draft-mtp", "prompt_lookup": "ngram-simple"}[options.speculation]))
            if options.speculation == "mtp":
                argv.extend(("--spec-draft-n-max", "3"))
            elif options.speculation == "prompt_lookup":
                argv.extend(("--spec-ngram-simple-size-n", "8", "--spec-ngram-simple-size-m", "32", "--spec-ngram-simple-min-hits", "1"))
        if model.projector is not None:
            argv.extend(("--mmproj", str(model.projector.private_path)))
            if not configuration.gpu_uuids or options.gpu_layers == 0:
                argv.append("--no-mmproj-offload")
        threads = options.threads if options.threads is not None else cpu_threads
        argv.extend(("--threads", str(threads), "--threads-batch", str(threads)))
        if options.ubatch_size is not None:
            argv.extend(("--ubatch-size", str(options.ubatch_size)))
        if runtime.llama_load_mode and (not options.mmap or options.mlock):
            mode = "mmap+mlock" if options.mmap else ("mlock" if options.mlock else "none")
            argv.extend(("--load-mode", mode))
        else:
            if not options.mmap:
                argv.append("--no-mmap")
            if options.mlock:
                argv.append("--mlock")
        if options.tool_template:
            argv.extend(("--jinja", "--reasoning", options.reasoning))
            if options.reasoning_budget is not None:
                argv.extend(("--reasoning-budget", str(options.reasoning_budget)))
            if options.reasoning_effort is not None:
                argv.extend(("--reasoning-effort", options.reasoning_effort))
        if len(configuration.gpu_uuids) > 1 or options.split_mode != "layer":
            argv.extend(("--split-mode", options.split_mode))
        if options.main_gpu_uuid is not None:
            argv.extend(("--main-gpu", str(configuration.gpu_uuids.index(options.main_gpu_uuid))))
        if len(configuration.gpu_uuids) > 1:
            argv.extend(
                (
                    "--tensor-split",
                    ",".join(str(item) for item in options.tensor_split),
                )
            )
        cache_k = options.kv_cache_dtype
        if configuration.runtime_build in {"buun", "llamampere", "beellama"} and cache_k is None:
            # Buun defaults to automatic VBR; an unspecified AR cache must not
            # consume unreviewed VRAM or silently choose a lower quality floor.
            cache_k = "f16"
        cache_v = options.kv_cache_dtype_v or cache_k
        if cache_k is not None or cache_v is not None:
            argv.extend(
                (
                    "--cache-type-k",
                    cache_k or "f16",
                    "--cache-type-v",
                    cache_v or "f16",
                )
            )
        flash_attention = "on" if {cache_k, cache_v} - {None, "f16"} else options.flash_attention
        if flash_attention != "auto":
            argv.extend(("--flash-attn", flash_attention))
        if options.buun_vbr is not None:
            vbr = options.buun_vbr
            if vbr.codec is not None:
                argv.extend(("--vbr-codec", vbr.codec))
            if vbr.entry is not None:
                argv.extend(("--vbr-entry", vbr.entry))
            argv.extend((
                "--vbr-vram", f"{vbr.vram_mib}M",
                "--vbr-floor", format(vbr.floor_bpv, ".15g"),
                "--vbr-reclaim-floor", format(vbr.reclaim_floor_bpv, ".15g"),
                "--vbr-reset-keep-frac", format(vbr.reset_keep_fraction, ".15g"),
                "--no-context-shift",
            ))

    return InferenceEngineLaunch(
        engine=configuration.engine,
        runtime_build=configuration.runtime_build,
        component_id=configuration.component_id,
        instance_id=configuration.instance_id,
        served_model_id=configuration.served_model_id,
        port=configuration.port,
        argv=tuple(argv),
        environment=environment,
        cwd=engine_cache if configuration.runtime_build == "ik" else runtime.working_directory,
        support_script=support_script,
    )


__all__ = [
    "INFERENCE_MODEL_CONTRACT_SCHEMA_VERSION",
    "INFERENCE_PRIVATE_HOST",
    "INFERENCE_PRIVATE_PORT_MAX",
    "INFERENCE_PRIVATE_PORT_MIN",
    "InferenceEngineLaunch",
    "InferenceModelContractError",
    "InferenceModelLaunchConfiguration",
    "InferenceResolvedModel",
    "InferenceResolvedRuntime",
    "HuggingFaceFileBinding",
    "HuggingFaceSnapshotBinding",
    "LlamaCppEngineOptions",
    "BuunVbrOptions",
    "ProductArtifactBinding",
    "VllmEngineOptions",
    "SglangEngineOptions",
    "ExllamaV3EngineOptions",
    "NinferEngineOptions",
    "StrataEngineOptions",
    "StrataQwen36EngineOptions",
    "compile_inference_engine_launch",
    "model_binding_from_dict",
]
