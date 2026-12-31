"""Strict AR-owned catalog for distinct Omni engine and placement contracts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, files, version as package_version
from pathlib import Path
from sysconfig import get_path
from typing import Any, Mapping, Sequence

from packaging.version import InvalidVersion, Version

from .bounded_json import read_bounded_json


def omni_quantized_runtime_blockers(engine_id: str, variant_id: str) -> tuple[str, ...]:
    """Check optional backend metadata without importing ML code or starting work.

    These are prerequisites of the qualified Transformers 5 runtime, not proof
    of native-kernel compatibility or a successful weighted model load.
    """
    if engine_id == "minicpm_o" and variant_id.startswith("5_5"):
        if "-gguf-" in variant_id:
            return (f"omni.loader_unsupported_for_gguf_variant:{variant_id}",)
        return ("omni.loader_deferred_for_standalone_pack:omni.minicpm-o-5_5",)
    if engine_id != "qwen_omni_7b" or variant_id not in {"gptq-int4", "awq"}:
        return ()
    requirements = (("gptqmodel", "1.4.3"), ("optimum", "1.24.0")) if variant_id == "gptq-int4" else (
        ("gptqmodel", None), ("accelerate", None),
    )
    blockers = []
    versions = {}
    for name, minimum in requirements:
        requirement = f"{name}>={minimum}" if minimum is not None else name
        try:
            installed = package_version(name)
        except PackageNotFoundError:
            blockers.append(f"omni.runtime_dependency_missing:{requirement}")
            continue
        try:
            compatible = minimum is None or Version(installed) >= Version(minimum)
        except InvalidVersion:
            compatible = False
        if not compatible:
            blockers.append(f"omni.runtime_dependency_incompatible:{requirement}")
        else:
            versions[name] = installed
    if variant_id == "gptq-int4" and not blockers:
        # Optimum 2.3.0 enforces this at import, outside Requires-Dist. Keep
        # the rule scoped to the verified release, not unknown future APIs.
        optimum_release = Version(Version(versions["optimum"]).public)
        gptq_release = Version(Version(versions["gptqmodel"]).public)
        if optimum_release == Version("2.3.0") and gptq_release < Version("7.0.0"):
            blockers.append(
                "omni.runtime_dependency_incompatible_pair:optimum==2.3.0 requires gptqmodel>=7.0.0"
            )
        elif optimum_release in {Version("2.1.0"), Version("2.2.0")} and gptq_release == Version("4.2.5"):
            # These verified releases import METHOD/the v2 selector,
            # interfaces absent from this specific GPTQModel release.
            blockers.append(
                f"omni.runtime_dependency_incompatible_pair:optimum=={optimum_release} "
                "requires interfaces absent from gptqmodel==4.2.5"
            )
    return tuple(blockers)


OMNI_ENGINE_CATALOG_SCHEMA_VERSION = 1
MAX_OMNI_ENGINES = 64
MAX_OMNI_VARIANTS_PER_ENGINE = 128
OMNI_PLACEMENT_FAMILIES = frozenset(
    {"dedicated_single_device", "standalone_sharding", "component_split"}
)
OMNI_PLACEMENT_MODES = frozenset({"single", "auto", "manual"})
OMNI_CONFIDENCE_STATES = frozenset(
    {"verified", "qualified_with_limits", "blocked", "deferred"}
)
OMNI_TRANSFER_STATES = frozenset(
    {"verified", "source_transferred", "contract_mapped", "deferred"}
)
OMNI_DEPENDENCY_POLICIES = frozenset(
    {"shared_python", "shared_native", "compatibility_exception_review_required"}
)
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_VARIANT_IDENTIFIER = re.compile(r"^[a-z0-9][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_SOURCE_PATH = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "product"
    / "omni-engines.json"
)


def _default_path() -> Path:
    relative = Path("agent_rocko_config/product/omni-engines.json")
    candidates = (
        _SOURCE_PATH,
        Path(__file__).resolve().parent.parent / relative,
        Path(get_path("data")) / relative,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    try:
        distribution_files = files("agent-rocko") or ()
    except PackageNotFoundError:
        distribution_files = ()
    suffix = "agent_rocko_config/product/omni-engines.json"
    for item in distribution_files:
        if str(item).replace("\\", "/").endswith(suffix):
            candidate = Path(item.locate())
            if candidate.is_file():
                return candidate
    return _SOURCE_PATH


DEFAULT_OMNI_ENGINE_CATALOG_PATH = _default_path()


def _id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field} must be a stable identifier")
    return value


def _text(value: Any, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.encode("utf-8")) > 1024
    ):
        raise ValueError(f"{field} must be bounded non-empty text")
    return value


def _variant_id(value: Any) -> str:
    if not isinstance(value, str) or _VARIANT_IDENTIFIER.fullmatch(value) is None:
        raise ValueError("variant_id must be a stable variant identifier")
    return value


def _ids(value: Any, field: str, *, limit: int = 64) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(_id(item, field) for item in value)
    if not result or len(result) > limit or len(result) != len(set(result)):
        raise ValueError(f"{field} is empty, duplicated, or exceeds its limit")
    return result


@dataclass(frozen=True, slots=True)
class OmniEngineVariant:
    variant_id: str
    display_name: str
    estimated_vram_mb: int | None
    confidence: str
    default: bool

    def __post_init__(self) -> None:
        _variant_id(self.variant_id)
        _text(self.display_name, "display_name")
        if self.estimated_vram_mb is not None and (
            isinstance(self.estimated_vram_mb, bool)
            or not isinstance(self.estimated_vram_mb, int)
            or self.estimated_vram_mb < 0
        ):
            raise ValueError("estimated_vram_mb must be nonnegative or null")
        if self.confidence not in OMNI_CONFIDENCE_STATES:
            raise ValueError("variant confidence is unsupported")
        if not isinstance(self.default, bool):
            raise TypeError("variant default must be boolean")

    def as_dict(self) -> dict[str, Any]:
        return {
            "variant_id": self.variant_id,
            "display_name": self.display_name,
            "estimated_vram_mb": self.estimated_vram_mb,
            "confidence": self.confidence,
            "default": self.default,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OmniEngineVariant":
        fields = set(cls.__dataclass_fields__)
        if not isinstance(value, Mapping) or set(value) != fields:
            raise ValueError("Omni variant fields differ")
        return cls(**dict(value))


@dataclass(frozen=True, slots=True)
class OmniEngineDefinition:
    schema_version: int
    engine_id: str
    display_name: str
    donor_family: str
    optional_component_id: str
    runtime_capability_id: str
    transfer_state: str
    confidence: str
    placement_family: str
    placement_modes: tuple[str, ...]
    modalities: tuple[str, ...]
    operation_modes: tuple[str, ...]
    dependency_policy: str
    supports_cancellation: bool
    supports_streaming: bool
    supports_replicas: bool
    supports_cpu_offload: bool
    variants: tuple[OmniEngineVariant, ...]

    def __post_init__(self) -> None:
        if self.schema_version != OMNI_ENGINE_CATALOG_SCHEMA_VERSION:
            raise ValueError("Omni engine schema_version is unsupported")
        for field in (
            "engine_id",
            "donor_family",
            "optional_component_id",
            "runtime_capability_id",
        ):
            _id(getattr(self, field), field)
        _text(self.display_name, "display_name")
        if self.transfer_state not in OMNI_TRANSFER_STATES:
            raise ValueError("Omni transfer_state is unsupported")
        if self.confidence not in OMNI_CONFIDENCE_STATES:
            raise ValueError("Omni confidence is unsupported")
        if self.placement_family not in OMNI_PLACEMENT_FAMILIES:
            raise ValueError("Omni placement_family is unsupported")
        placement_modes = _ids(self.placement_modes, "placement_modes")
        if not set(placement_modes) <= OMNI_PLACEMENT_MODES:
            raise ValueError("Omni placement_modes contains an unsupported mode")
        if placement_modes != tuple(sorted(placement_modes)):
            raise ValueError("Omni placement_modes must be sorted")
        if self.placement_family == "dedicated_single_device" and placement_modes != (
            "single",
        ):
            raise ValueError("dedicated engines support only single placement")
        modalities = _ids(self.modalities, "modalities")
        operation_modes = _ids(self.operation_modes, "operation_modes")
        if modalities != tuple(sorted(modalities)) or operation_modes != tuple(
            sorted(operation_modes)
        ):
            raise ValueError("Omni modalities and operation_modes must be sorted")
        if self.dependency_policy not in OMNI_DEPENDENCY_POLICIES:
            raise ValueError("Omni dependency_policy is unsupported")
        for field in (
            "supports_cancellation",
            "supports_streaming",
            "supports_replicas",
            "supports_cpu_offload",
        ):
            if not isinstance(getattr(self, field), bool):
                raise TypeError(f"{field} must be boolean")
        variants = tuple(self.variants)
        if (
            not variants
            or len(variants) > MAX_OMNI_VARIANTS_PER_ENGINE
            or any(not isinstance(item, OmniEngineVariant) for item in variants)
            or len({item.variant_id for item in variants}) != len(variants)
            or sum(item.default for item in variants) != 1
        ):
            raise ValueError("Omni variants are invalid, duplicated, or lack one default")
        object.__setattr__(self, "placement_modes", placement_modes)
        object.__setattr__(self, "modalities", modalities)
        object.__setattr__(self, "operation_modes", operation_modes)
        object.__setattr__(self, "variants", variants)

    @property
    def default_variant(self) -> OmniEngineVariant:
        return next(item for item in self.variants if item.default)

    def variant(self, variant_id: str | None) -> OmniEngineVariant:
        if variant_id is None:
            return self.default_variant
        normalized = _variant_id(variant_id)
        try:
            return next(item for item in self.variants if item.variant_id == normalized)
        except StopIteration:
            raise KeyError(f"Omni variant is unknown: {normalized}") from None

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "engine_id": self.engine_id,
            "display_name": self.display_name,
            "donor_family": self.donor_family,
            "optional_component_id": self.optional_component_id,
            "runtime_capability_id": self.runtime_capability_id,
            "transfer_state": self.transfer_state,
            "confidence": self.confidence,
            "placement_family": self.placement_family,
            "placement_modes": list(self.placement_modes),
            "modalities": list(self.modalities),
            "operation_modes": list(self.operation_modes),
            "dependency_policy": self.dependency_policy,
            "supports_cancellation": self.supports_cancellation,
            "supports_streaming": self.supports_streaming,
            "supports_replicas": self.supports_replicas,
            "supports_cpu_offload": self.supports_cpu_offload,
            "variants": [item.as_dict() for item in self.variants],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OmniEngineDefinition":
        fields = set(cls.__dataclass_fields__)
        if not isinstance(value, Mapping) or set(value) != fields:
            raise ValueError("Omni engine fields differ")
        parsed = dict(value)
        for field in ("placement_modes", "modalities", "operation_modes"):
            parsed[field] = tuple(parsed[field])
        parsed["variants"] = tuple(
            OmniEngineVariant.from_dict(item) for item in parsed["variants"]
        )
        return cls(**parsed)


class OmniEngineCatalog:
    """Immutable bounded catalog; runtime and installation truth stay elsewhere."""

    def __init__(self, engines: Sequence[OmniEngineDefinition]) -> None:
        if isinstance(engines, (str, bytes, bytearray)) or not isinstance(
            engines, Sequence
        ):
            raise TypeError("engines must be a sequence")
        values = tuple(engines)
        if (
            not values
            or len(values) > MAX_OMNI_ENGINES
            or any(not isinstance(item, OmniEngineDefinition) for item in values)
            or len({item.engine_id for item in values}) != len(values)
        ):
            raise ValueError("Omni engine catalog is empty, invalid, or duplicated")
        self._engines = tuple(sorted(values, key=lambda item: item.engine_id))
        self._by_id = {item.engine_id: item for item in self._engines}

    def list(self) -> tuple[OmniEngineDefinition, ...]:
        return self._engines

    def require(self, engine_id: str) -> OmniEngineDefinition:
        normalized = _id(engine_id, "engine_id")
        try:
            return self._by_id[normalized]
        except KeyError:
            raise KeyError(f"Omni engine is unknown: {normalized}") from None

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": OMNI_ENGINE_CATALOG_SCHEMA_VERSION,
            "engines": [item.as_dict() for item in self._engines],
        }


def load_omni_engine_catalog(
    path: str | Path | None = None,
) -> OmniEngineCatalog:
    source = DEFAULT_OMNI_ENGINE_CATALOG_PATH if path is None else Path(path)
    value = read_bounded_json(source, max_bytes=2 * 1024 * 1024)
    if not isinstance(value, Mapping) or set(value) != {"schema_version", "engines"}:
        raise ValueError("Omni engine catalog fields differ")
    if value["schema_version"] != OMNI_ENGINE_CATALOG_SCHEMA_VERSION:
        raise ValueError("Omni engine catalog schema_version is unsupported")
    engines = value["engines"]
    if isinstance(engines, (str, bytes, bytearray)) or not isinstance(
        engines, Sequence
    ):
        raise TypeError("Omni engine catalog engines must be an array")
    if path is None:
        engines = list(engines)
        additions = Path(__file__).with_name('creator_data') / 'omni-engines-additions.json'
        if additions.exists():
            if additions.is_symlink() or additions.parent.is_symlink():
                raise ValueError('Source-owned creator catalog must be a regular package resource')
            extra = read_bounded_json(additions, max_bytes=256 * 1024)
            if (not isinstance(extra, Mapping) or set(extra) != {'schema_version', 'engines'}
                    or extra['schema_version'] != OMNI_ENGINE_CATALOG_SCHEMA_VERSION
                    or not isinstance(extra['engines'], list) or len(extra['engines']) > MAX_OMNI_ENGINES
                    or any(not isinstance(item, Mapping) for item in extra['engines'])
                    or len({item.get('engine_id') for item in extra['engines']}) != len(extra['engines'])):
                raise ValueError('Source-owned creator catalog is invalid')
            existing = {item['engine_id']: item for item in engines}
            for item in extra['engines']:
                identity = item.get('engine_id')
                if identity in existing:
                    if existing[identity] != item:
                        raise ValueError('Source-owned creator catalog conflicts with installed data')
                else:
                    engines.append(item)
                    existing[identity] = item
        # Additive source-owned mode & variant updates so older base images gain new modes/variants via pure src/ transactions.
        source_mode_additions = {"ace_step": ("train_lora",)}
        source_variant_additions = {
            "minicpm_o": (
                {
                    "variant_id": "5_5",
                    "display_name": "MiniCPM-o 5.5 BF16 (35B-A3B MoE)",
                    "estimated_vram_mb": 73728,
                    "confidence": "deferred",
                    "default": False,
                },
                {
                    "variant_id": "5_5-gguf-q4",
                    "display_name": "MiniCPM-o 5.5 GGUF Q4_K_M (RTX 3090 24 GB)",
                    "estimated_vram_mb": 22528,
                    "confidence": "deferred",
                    "default": False,
                },
                {
                    "variant_id": "5_5-gguf-q3",
                    "display_name": "MiniCPM-o 5.5 GGUF Q3 Mixed (Low-VRAM)",
                    "estimated_vram_mb": 16384,
                    "confidence": "deferred",
                    "default": False,
                },
                {
                    "variant_id": "5_5-gguf-q8",
                    "display_name": "MiniCPM-o 5.5 GGUF Q8_0 (Dual-GPU)",
                    "estimated_vram_mb": 38912,
                    "confidence": "deferred",
                    "default": False,
                },
            ),
        }
        merged_engines = []
        for item in engines:
            extra_modes = source_mode_additions.get(item.get("engine_id"))
            if extra_modes and isinstance(item.get("operation_modes"), Sequence):
                current_modes = list(item["operation_modes"])
                missing = [m for m in extra_modes if m not in current_modes]
                if missing:
                    item = {**item, "operation_modes": sorted({*current_modes, *missing})}
            extra_variants = source_variant_additions.get(item.get("engine_id"))
            if extra_variants and isinstance(item.get("variants"), Sequence):
                current_variants = list(item["variants"])
                existing_ids = {
                    v.get("variant_id") for v in current_variants if isinstance(v, Mapping)
                }
                missing_variants = [
                    dict(v) for v in extra_variants if v["variant_id"] not in existing_ids
                ]
                if missing_variants:
                    item = {**item, "variants": [*current_variants, *missing_variants]}
            merged_engines.append(item)
        engines = merged_engines
    return OmniEngineCatalog(
        tuple(OmniEngineDefinition.from_dict(item) for item in engines)
    )


__all__ = [
    "DEFAULT_OMNI_ENGINE_CATALOG_PATH",
    "MAX_OMNI_ENGINES",
    "MAX_OMNI_VARIANTS_PER_ENGINE",
    "OMNI_CONFIDENCE_STATES",
    "OMNI_DEPENDENCY_POLICIES",
    "OMNI_ENGINE_CATALOG_SCHEMA_VERSION",
    "OMNI_PLACEMENT_FAMILIES",
    "OMNI_PLACEMENT_MODES",
    "OMNI_TRANSFER_STATES",
    "OmniEngineCatalog",
    "OmniEngineDefinition",
    "OmniEngineVariant",
    "load_omni_engine_catalog",
]
