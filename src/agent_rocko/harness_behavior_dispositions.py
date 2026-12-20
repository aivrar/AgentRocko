"""Deterministic, non-executing decisions for all retained TQ behavior.

Every retained donor tool, profile, maintained skill, curated skill, and
associated prompt-metadata record has an item-specific semantic disposition.
The ledger records what AR unifies, adapts, keeps optional, retires, or rejects;
it never imports donor source, registers aliases, assembles donor prompts,
changes routing, or executes a retained recipe.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .bounded_json import read_bounded_json
from .harness_behavior_library import (
    HarnessBehaviorEntry,
    HarnessBehaviorLibrary,
    HarnessPromptMetadata,
)
from .harness_required_tool_source_library import HarnessRequiredToolSourceLibrary
from .harness_tool_source_library import (
    HarnessToolSourceEntry,
    HarnessToolSourceLibrary,
)


HARNESS_BEHAVIOR_DISPOSITION_SCHEMA_VERSION = 2
MAX_HARNESS_BEHAVIOR_DISPOSITION_BYTES = 2 * 1024 * 1024
MAX_HARNESS_BEHAVIOR_DISPOSITION_PAGE = 128
MAX_HARNESS_BEHAVIOR_DISPOSITION_QUERY_BYTES = 512
_LEDGER_FILE = "full-behavior-semantic-dispositions.json"
_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_KINDS = ("curated_skill", "maintained_skill", "profile", "tool")
_PRELIMINARY_DISPOSITIONS = (
    "adapt",
    "optional",
    "reject",
    "retire",
    "unify",
)
_PRODUCTION_EQUIVALENT_STATES = (
    "composed",
    "conditionally_composed",
    "implementation_only",
    "intentionally_rejected",
    "intentionally_retired",
    "missing",
    "partial",
)
_QUALIFICATION_STATES = (
    "adaptation_required",
    "conditionally_qualified",
    "implementation_present_uncomposed",
    "intentional_decision",
    "production_qualified",
)
_QUALIFICATION_BY_STATE = MappingProxyType(
    {
        "composed": "production_qualified",
        "conditionally_composed": "conditionally_qualified",
        "implementation_only": "implementation_present_uncomposed",
        "intentionally_rejected": "intentional_decision",
        "intentionally_retired": "intentional_decision",
        "missing": "adaptation_required",
        "partial": "adaptation_required",
    }
)
_INVARIANTS = MappingProxyType(
    {
        "donor_aliases_added": False,
        "donor_execution_enabled": False,
        "donor_prompt_assembly_enabled": False,
        "donor_routing_enabled": False,
        "production_composition_changed_by_ledger": False,
        "semantic_decisions_enable_behavior": False,
    }
)


class HarnessBehaviorDispositionError(RuntimeError):
    """The complete retained-behavior disposition ledger failed closed."""


def _object(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise HarnessBehaviorDispositionError(f"{field} must be an object")
    return value


def _array(value: Any, field: str, *, maximum: int) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise HarnessBehaviorDispositionError(f"{field} must be an array")
    result = tuple(value)
    if len(result) > maximum:
        raise HarnessBehaviorDispositionError(f"{field} exceeds its bound")
    return result


def _text(value: Any, field: str, *, maximum: int = 16 * 1024) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HarnessBehaviorDispositionError(f"{field} must be non-empty text")
    selected = value.strip()
    if len(selected.encode("utf-8")) > maximum:
        raise HarnessBehaviorDispositionError(f"{field} exceeds its byte limit")
    return selected


def _identifier(value: Any, field: str) -> str:
    selected = _text(value, field, maximum=256)
    if _ID.fullmatch(selected) is None:
        raise HarnessBehaviorDispositionError(f"{field} is not a safe identifier")
    return selected


def _exact_fields(value: Mapping[str, Any], expected: set[str], field: str) -> None:
    if set(value) != expected:
        raise HarnessBehaviorDispositionError(
            f"{field} fields differ from the disposition contract"
        )


def _relative_path(value: Any, field: str) -> str:
    selected = _text(value, field, maximum=4096)
    path = Path(selected)
    if (
        "\\" in selected
        or path.is_absolute()
        or ".." in path.parts
        or path.as_posix() != selected
    ):
        raise HarnessBehaviorDispositionError(
            f"{field} must be a normalized relative path"
        )
    return selected


def _sha256(value: Any, field: str) -> str:
    selected = _text(value, field, maximum=64)
    if _SHA256.fullmatch(selected) is None:
        raise HarnessBehaviorDispositionError(f"{field} must be lowercase SHA-256")
    return selected


def _nullable_sha256(value: Any, field: str) -> str | None:
    return None if value is None else _sha256(value, field)


def _nullable_text(value: Any, field: str, *, maximum: int = 4096) -> str | None:
    return None if value is None else _text(value, field, maximum=maximum)


@dataclass(frozen=True)
class HarnessBehaviorPromptSnapshot:
    source_path: str
    source_sha256: str
    display_name: str
    short_description: str
    default_prompt_sha256: str
    default_prompt_bytes: int

    @classmethod
    def from_library(
        cls, metadata: HarnessPromptMetadata
    ) -> HarnessBehaviorPromptSnapshot:
        return cls(
            source_path=metadata.source_path,
            source_sha256=metadata.source_sha256,
            display_name=metadata.display_name,
            short_description=metadata.short_description,
            default_prompt_sha256=metadata.default_prompt_sha256,
            default_prompt_bytes=metadata.default_prompt_bytes,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "display_name": self.display_name,
            "short_description": self.short_description,
            "default_prompt_sha256": self.default_prompt_sha256,
            "default_prompt_bytes": self.default_prompt_bytes,
        }


@dataclass(frozen=True)
class HarnessBehaviorSourceSnapshot:
    source_path: str
    source_sha256: str
    instruction_sha256: str | None
    required_tool_ids: tuple[str, ...]
    auto_route: bool | None
    category: str | None
    registration_gate: str | None
    prompt_metadata: HarnessBehaviorPromptSnapshot | None

    @classmethod
    def from_tool(
        cls, entry: HarnessToolSourceEntry
    ) -> HarnessBehaviorSourceSnapshot:
        return cls(
            source_path=entry.source_path,
            source_sha256=entry.source_sha256,
            instruction_sha256=None,
            required_tool_ids=(),
            auto_route=None,
            category=entry.category,
            registration_gate=entry.registration_gate,
            prompt_metadata=None,
        )

    @classmethod
    def from_behavior(
        cls, entry: HarnessBehaviorEntry
    ) -> HarnessBehaviorSourceSnapshot:
        return cls(
            source_path=entry.source_path,
            source_sha256=entry.source_sha256,
            instruction_sha256=entry.instruction_sha256,
            required_tool_ids=entry.required_tool_ids,
            auto_route=entry.auto_route,
            category=None,
            registration_gate=None,
            prompt_metadata=(
                None
                if entry.prompt_metadata is None
                else HarnessBehaviorPromptSnapshot.from_library(entry.prompt_metadata)
            ),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "instruction_sha256": self.instruction_sha256,
            "required_tool_ids": list(self.required_tool_ids),
            "auto_route": self.auto_route,
            "category": self.category,
            "registration_gate": self.registration_gate,
            "prompt_metadata": (
                None if self.prompt_metadata is None else self.prompt_metadata.as_dict()
            ),
        }


@dataclass(frozen=True)
class HarnessBehaviorDispositionEntry:
    record_id: str
    kind: str
    source_id: str
    description: str
    source: HarnessBehaviorSourceSnapshot
    preliminary_disposition: str
    semantic_target: str
    production_equivalent_state: str
    qualification_state: str
    production_composed_equivalent: bool
    authority_paths: tuple[str, ...]
    exact_gap: str | None
    decision_basis: str
    donor_execution_enabled: bool
    donor_routing_enabled: bool
    donor_alias_added: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": HARNESS_BEHAVIOR_DISPOSITION_SCHEMA_VERSION,
            "record_id": self.record_id,
            "kind": self.kind,
            "source_id": self.source_id,
            "description": self.description,
            "source": self.source.as_dict(),
            "preliminary_disposition": self.preliminary_disposition,
            "semantic_target": self.semantic_target,
            "production_equivalent_state": self.production_equivalent_state,
            "qualification_state": self.qualification_state,
            "production_composed_equivalent": self.production_composed_equivalent,
            "authority_paths": list(self.authority_paths),
            "exact_gap": self.exact_gap,
            "decision_basis": self.decision_basis,
            "donor_execution_enabled": self.donor_execution_enabled,
            "donor_routing_enabled": self.donor_routing_enabled,
            "donor_alias_added": self.donor_alias_added,
        }


class HarnessBehaviorDispositionLedger:
    """Validate all reviewed TQ decisions against the exact retained archives."""

    def __init__(
        self,
        library_root: str | Path,
        *,
        tool_library: HarnessToolSourceLibrary | None = None,
        behavior_library: HarnessBehaviorLibrary | None = None,
        required_tool_library: HarnessRequiredToolSourceLibrary | None = None,
    ) -> None:
        candidate = Path(library_root)
        if candidate.is_symlink() or not candidate.is_dir():
            raise HarnessBehaviorDispositionError(
                "library_root must be a real directory"
            )
        self.library_root = candidate.resolve(strict=True)
        if tool_library is not None and not isinstance(
            tool_library, HarnessToolSourceLibrary
        ):
            raise TypeError("tool_library must be HarnessToolSourceLibrary or null")
        if behavior_library is not None and not isinstance(
            behavior_library, HarnessBehaviorLibrary
        ):
            raise TypeError("behavior_library must be HarnessBehaviorLibrary or null")
        if required_tool_library is not None and not isinstance(
            required_tool_library, HarnessRequiredToolSourceLibrary
        ):
            raise TypeError(
                "required_tool_library must be HarnessRequiredToolSourceLibrary or null"
            )
        self.tool_library = tool_library or HarnessToolSourceLibrary(
            self.library_root
        )
        self.behavior_library = behavior_library or HarnessBehaviorLibrary(
            self.library_root
        )
        self.required_tool_library = (
            required_tool_library
            or HarnessRequiredToolSourceLibrary(self.library_root)
        )
        for source_library, field in (
            (self.tool_library, "tool_library"),
            (self.behavior_library, "behavior_library"),
            (self.required_tool_library, "required_tool_library"),
        ):
            if source_library.library_root != self.library_root:
                raise HarnessBehaviorDispositionError(
                    f"{field} belongs to a different library root"
                )
        raw = read_bounded_json(
            self.library_root / _LEDGER_FILE,
            max_bytes=MAX_HARNESS_BEHAVIOR_DISPOSITION_BYTES,
        )
        ledger = _object(raw, "ledger")
        self._validate_top_level(ledger)
        expected = self._expected_sources()
        descriptions = self._expected_descriptions()
        entries = tuple(
            self._parse_entry(item, index, expected, descriptions)
            for index, item in enumerate(
                _array(ledger.get("entries"), "ledger.entries", maximum=512)
            )
        )
        record_ids = tuple(entry.record_id for entry in entries)
        expected_ids = tuple(sorted(expected))
        if record_ids != expected_ids:
            raise HarnessBehaviorDispositionError(
                "ledger record IDs differ from the exact retained inventories"
            )
        self._validate_required_tool_coverage(entries)
        self.entries = entries
        self.entry_map = MappingProxyType(
            {entry.record_id: entry for entry in entries}
        )
        self.ledger_id = _text(ledger.get("ledger_id"), "ledger.ledger_id")

    def _validate_top_level(self, ledger: Mapping[str, Any]) -> None:
        _exact_fields(
            ledger,
            {
                "allowed_preliminary_dispositions",
                "allowed_production_equivalent_states",
                "allowed_qualification_states",
                "entries",
                "invariants",
                "ledger_id",
                "recorded_at",
                "schema_version",
                "source_inventories",
            },
            "ledger",
        )
        if ledger.get("schema_version") != HARNESS_BEHAVIOR_DISPOSITION_SCHEMA_VERSION:
            raise HarnessBehaviorDispositionError(
                "behavior disposition schema version is unsupported"
            )
        if tuple(
            _array(
                ledger.get("allowed_preliminary_dispositions"),
                "ledger.allowed_preliminary_dispositions",
                maximum=16,
            )
        ) != _PRELIMINARY_DISPOSITIONS:
            raise HarnessBehaviorDispositionError(
                "preliminary disposition vocabulary changed"
            )
        if tuple(
            _array(
                ledger.get("allowed_production_equivalent_states"),
                "ledger.allowed_production_equivalent_states",
                maximum=16,
            )
        ) != _PRODUCTION_EQUIVALENT_STATES:
            raise HarnessBehaviorDispositionError(
                "production-equivalent vocabulary changed"
            )
        if tuple(
            _array(
                ledger.get("allowed_qualification_states"),
                "ledger.allowed_qualification_states",
                maximum=16,
            )
        ) != _QUALIFICATION_STATES:
            raise HarnessBehaviorDispositionError(
                "qualification-state vocabulary changed"
            )
        if dict(_object(ledger.get("invariants"), "ledger.invariants")) != dict(
            _INVARIANTS
        ):
            raise HarnessBehaviorDispositionError(
                "ledger invariants cannot enable retained donor behavior"
            )
        inventories = _object(
            ledger.get("source_inventories"), "ledger.source_inventories"
        )
        _exact_fields(inventories, {"behaviors", "tools"}, "ledger.source_inventories")
        expected_tools = {
            "manifest_path": "config/product/harness-library/tool-source-manifest.json",
            "library_id": self.tool_library.manifest["library_id"],
            "aggregate_sha256": self.tool_library.aggregate_sha256,
            "item_count": len(self.tool_library.entries),
        }
        expected_behaviors = {
            "manifest_path": "config/product/harness-library/source-manifest.json",
            "library_id": self.behavior_library.manifest["library_id"],
            "aggregate_sha256": self.behavior_library.aggregate_sha256,
            "item_count": len(self.behavior_library.entries),
            "counts": self.behavior_library.summary()["counts"],
            "prompt_metadata_count": self.behavior_library.summary()[
                "prompt_metadata_count"
            ],
        }
        if dict(_object(inventories.get("tools"), "source_inventories.tools")) != (
            expected_tools
        ):
            raise HarnessBehaviorDispositionError(
                "tool source inventory identity differs"
            )
        if dict(
            _object(inventories.get("behaviors"), "source_inventories.behaviors")
        ) != expected_behaviors:
            raise HarnessBehaviorDispositionError(
                "behavior source inventory identity differs"
            )

    def _expected_sources(self) -> dict[str, HarnessBehaviorSourceSnapshot]:
        expected = {
            f"tool.{entry.tool_id}": HarnessBehaviorSourceSnapshot.from_tool(entry)
            for entry in self.tool_library.entries
        }
        for entry in self.behavior_library.entries:
            if entry.entry_id in expected:
                raise HarnessBehaviorDispositionError(
                    f"duplicate disposition record ID: {entry.entry_id}"
                )
            expected[entry.entry_id] = HarnessBehaviorSourceSnapshot.from_behavior(
                entry
            )
        return expected

    def _expected_descriptions(self) -> dict[str, str]:
        descriptions = {
            f"tool.{entry.tool_id}": entry.description
            for entry in self.tool_library.entries
        }
        descriptions.update(
            {entry.entry_id: entry.description for entry in self.behavior_library.entries}
        )
        return descriptions

    def _parse_entry(
        self,
        value: Any,
        index: int,
        expected: Mapping[str, HarnessBehaviorSourceSnapshot],
        descriptions: Mapping[str, str],
    ) -> HarnessBehaviorDispositionEntry:
        field = f"ledger.entries[{index}]"
        item = _object(value, field)
        _exact_fields(
            item,
            {
                "decision_basis",
                "donor_alias_added",
                "donor_execution_enabled",
                "donor_routing_enabled",
                "authority_paths",
                "exact_gap",
                "kind",
                "preliminary_disposition",
                "production_composed_equivalent",
                "production_equivalent_state",
                "qualification_state",
                "record_id",
                "semantic_target",
                "source",
                "source_id",
            },
            field,
        )
        record_id = _identifier(item.get("record_id"), f"{field}.record_id")
        source_id = _identifier(item.get("source_id"), f"{field}.source_id")
        kind = _text(item.get("kind"), f"{field}.kind", maximum=32)
        if kind not in _KINDS:
            raise HarnessBehaviorDispositionError(f"{field}.kind is unsupported")
        expected_record_id = (
            f"tool.{source_id}" if kind == "tool" else source_id
        )
        if record_id != expected_record_id or record_id not in expected:
            raise HarnessBehaviorDispositionError(
                f"{field} does not identify one exact retained source entry"
            )
        behavior_entry = self.behavior_library.entry_map.get(record_id)
        expected_kind = "tool" if behavior_entry is None else behavior_entry.kind
        if kind != expected_kind:
            raise HarnessBehaviorDispositionError(
                f"{field}.kind differs from the exact retained inventory"
            )
        source = self._parse_source(item.get("source"), f"{field}.source")
        if source != expected[record_id]:
            raise HarnessBehaviorDispositionError(
                f"{field}.source differs from the exact retained inventory"
            )
        disposition = _text(
            item.get("preliminary_disposition"),
            f"{field}.preliminary_disposition",
            maximum=64,
        )
        if disposition not in _PRELIMINARY_DISPOSITIONS:
            raise HarnessBehaviorDispositionError(
                f"{field}.preliminary_disposition is unsupported"
            )
        state = _text(
            item.get("production_equivalent_state"),
            f"{field}.production_equivalent_state",
            maximum=64,
        )
        if state not in _PRODUCTION_EQUIVALENT_STATES:
            raise HarnessBehaviorDispositionError(
                f"{field}.production_equivalent_state is unsupported"
            )
        qualification = _text(
            item.get("qualification_state"),
            f"{field}.qualification_state",
            maximum=64,
        )
        if qualification not in _QUALIFICATION_STATES:
            raise HarnessBehaviorDispositionError(
                f"{field}.qualification_state is unsupported"
            )
        if qualification != _QUALIFICATION_BY_STATE[state]:
            raise HarnessBehaviorDispositionError(
                f"{field}.qualification_state is inconsistent with equivalence"
            )
        composed = item.get("production_composed_equivalent")
        if not isinstance(composed, bool):
            raise HarnessBehaviorDispositionError(
                f"{field}.production_composed_equivalent must be boolean"
            )
        gap = _nullable_text(item.get("exact_gap"), f"{field}.exact_gap")
        authority_paths = tuple(
            _relative_path(path, f"{field}.authority_paths[]")
            for path in _array(
                item.get("authority_paths"),
                f"{field}.authority_paths",
                maximum=32,
            )
        )
        if authority_paths != tuple(sorted(set(authority_paths))):
            raise HarnessBehaviorDispositionError(
                f"{field}.authority_paths must be unique and sorted"
            )
        if composed:
            if state not in {"composed", "conditionally_composed"}:
                raise HarnessBehaviorDispositionError(
                    f"{field} overstates production composition"
                )
            if gap is not None or not authority_paths:
                raise HarnessBehaviorDispositionError(
                    f"{field} composed equivalence requires authority and no gap"
                )
        else:
            if state in {"composed", "conditionally_composed"} or gap is None:
                raise HarnessBehaviorDispositionError(
                    f"{field} must record its exact non-composed gap"
                )
            if state in {"partial", "implementation_only"} and not authority_paths:
                raise HarnessBehaviorDispositionError(
                    f"{field} partial implementation requires an authority path"
                )
        if (disposition == "reject") != (state == "intentionally_rejected"):
            raise HarnessBehaviorDispositionError(
                f"{field} reject disposition/state mismatch"
            )
        if (disposition == "retire") != (state == "intentionally_retired"):
            raise HarnessBehaviorDispositionError(
                f"{field} retire disposition/state mismatch"
            )
        for key in ("donor_alias_added", "donor_execution_enabled", "donor_routing_enabled"):
            if item.get(key) is not False:
                raise HarnessBehaviorDispositionError(
                    f"{field}.{key} must remain false in the decision ledger"
                )
        return HarnessBehaviorDispositionEntry(
            record_id=record_id,
            kind=kind,
            source_id=source_id,
            description=descriptions[record_id],
            source=source,
            preliminary_disposition=disposition,
            semantic_target=_text(
                item.get("semantic_target"), f"{field}.semantic_target"
            ),
            production_equivalent_state=state,
            qualification_state=qualification,
            production_composed_equivalent=composed,
            authority_paths=authority_paths,
            exact_gap=gap,
            decision_basis=_text(
                item.get("decision_basis"), f"{field}.decision_basis"
            ),
            donor_execution_enabled=False,
            donor_routing_enabled=False,
            donor_alias_added=False,
        )

    def _parse_source(self, value: Any, field: str) -> HarnessBehaviorSourceSnapshot:
        item = _object(value, field)
        _exact_fields(
            item,
            {
                "auto_route",
                "category",
                "instruction_sha256",
                "prompt_metadata",
                "registration_gate",
                "required_tool_ids",
                "source_path",
                "source_sha256",
            },
            field,
        )
        required_tool_ids = tuple(
            _identifier(tool_id, f"{field}.required_tool_ids[]")
            for tool_id in _array(
                item.get("required_tool_ids"),
                f"{field}.required_tool_ids",
                maximum=128,
            )
        )
        if required_tool_ids != tuple(sorted(set(required_tool_ids))):
            raise HarnessBehaviorDispositionError(
                f"{field}.required_tool_ids must be unique and sorted"
            )
        auto_route = item.get("auto_route")
        if auto_route is not None and not isinstance(auto_route, bool):
            raise HarnessBehaviorDispositionError(
                f"{field}.auto_route must be boolean or null"
            )
        prompt_value = item.get("prompt_metadata")
        prompt = (
            None
            if prompt_value is None
            else self._parse_prompt_metadata(prompt_value, f"{field}.prompt_metadata")
        )
        return HarnessBehaviorSourceSnapshot(
            source_path=_relative_path(item.get("source_path"), f"{field}.source_path"),
            source_sha256=_sha256(
                item.get("source_sha256"), f"{field}.source_sha256"
            ),
            instruction_sha256=_nullable_sha256(
                item.get("instruction_sha256"), f"{field}.instruction_sha256"
            ),
            required_tool_ids=required_tool_ids,
            auto_route=auto_route,
            category=_nullable_text(item.get("category"), f"{field}.category"),
            registration_gate=_nullable_text(
                item.get("registration_gate"), f"{field}.registration_gate"
            ),
            prompt_metadata=prompt,
        )

    @staticmethod
    def _parse_prompt_metadata(
        value: Any, field: str
    ) -> HarnessBehaviorPromptSnapshot:
        item = _object(value, field)
        _exact_fields(
            item,
            {
                "default_prompt_bytes",
                "default_prompt_sha256",
                "display_name",
                "short_description",
                "source_path",
                "source_sha256",
            },
            field,
        )
        byte_count = item.get("default_prompt_bytes")
        if (
            isinstance(byte_count, bool)
            or not isinstance(byte_count, int)
            or not 1 <= byte_count <= 4096
        ):
            raise HarnessBehaviorDispositionError(
                f"{field}.default_prompt_bytes is outside its bound"
            )
        return HarnessBehaviorPromptSnapshot(
            source_path=_relative_path(item.get("source_path"), f"{field}.source_path"),
            source_sha256=_sha256(
                item.get("source_sha256"), f"{field}.source_sha256"
            ),
            display_name=_text(
                item.get("display_name"), f"{field}.display_name", maximum=128
            ),
            short_description=_text(
                item.get("short_description"),
                f"{field}.short_description",
                maximum=512,
            ),
            default_prompt_sha256=_sha256(
                item.get("default_prompt_sha256"),
                f"{field}.default_prompt_sha256",
            ),
            default_prompt_bytes=byte_count,
        )

    def _validate_required_tool_coverage(
        self, entries: tuple[HarnessBehaviorDispositionEntry, ...]
    ) -> None:
        declared = {
            tool_id
            for entry in entries
            for tool_id in entry.source.required_tool_ids
        }
        inventoried = set(self.tool_library.entry_map) | set(
            self.required_tool_library.target_tool_ids
        )
        missing = sorted(declared - inventoried)
        if missing:
            raise HarnessBehaviorDispositionError(
                f"behavior requirements lack preserved tool evidence: {missing}"
            )

    def summary(self) -> dict[str, Any]:
        kinds = Counter(entry.kind for entry in self.entries)
        dispositions = Counter(
            entry.preliminary_disposition for entry in self.entries
        )
        states = Counter(entry.production_equivalent_state for entry in self.entries)
        qualifications = Counter(entry.qualification_state for entry in self.entries)
        required_tool_entries = tuple(
            entry for entry in self.entries if entry.source.required_tool_ids
        )
        return {
            "schema_version": HARNESS_BEHAVIOR_DISPOSITION_SCHEMA_VERSION,
            "ledger_id": self.ledger_id,
            "entry_count": len(self.entries),
            "kind_counts": dict(sorted(kinds.items())),
            "preliminary_disposition_counts": dict(sorted(dispositions.items())),
            "production_equivalent_state_counts": dict(sorted(states.items())),
            "qualification_state_counts": dict(sorted(qualifications.items())),
            "production_composed_equivalent_count": sum(
                entry.production_composed_equivalent for entry in self.entries
            ),
            "production_gap_count": sum(
                entry.exact_gap is not None for entry in self.entries
            ),
            "authority_bound_entry_count": sum(
                bool(entry.authority_paths) for entry in self.entries
            ),
            "semantic_decision_count": len(self.entries),
            "required_tool_entry_count": len(required_tool_entries),
            "required_tool_reference_count": sum(
                len(entry.source.required_tool_ids) for entry in required_tool_entries
            ),
            "unique_required_tool_count": len(
                {
                    tool_id
                    for entry in required_tool_entries
                    for tool_id in entry.source.required_tool_ids
                }
            ),
            "prompt_metadata_count": sum(
                entry.source.prompt_metadata is not None for entry in self.entries
            ),
            **dict(_INVARIANTS),
        }

    def page(
        self,
        *,
        kind: str | None = None,
        preliminary_disposition: str | None = None,
        query: str | None = None,
        offset: int = 0,
        limit: int = 64,
    ) -> dict[str, Any]:
        if kind is not None and kind not in _KINDS:
            raise ValueError("kind is unsupported")
        if (
            preliminary_disposition is not None
            and preliminary_disposition not in _PRELIMINARY_DISPOSITIONS
        ):
            raise ValueError("preliminary_disposition is unsupported")
        if query is None:
            query_tokens: tuple[str, ...] = ()
        else:
            if (
                not isinstance(query, str)
                or not query.strip()
                or len(query.encode("utf-8")) > MAX_HARNESS_BEHAVIOR_DISPOSITION_QUERY_BYTES
            ):
                raise ValueError("query must be bounded nonempty text")
            query_tokens = tuple(query.casefold().split())
            if len(query_tokens) > 16:
                raise ValueError("query contains too many terms")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_HARNESS_BEHAVIOR_DISPOSITION_PAGE
        ):
            raise ValueError("limit is outside its bound")

        def matches(entry: HarnessBehaviorDispositionEntry) -> bool:
            if kind is not None and entry.kind != kind:
                return False
            if (
                preliminary_disposition is not None
                and entry.preliminary_disposition != preliminary_disposition
            ):
                return False
            if query_tokens:
                haystack = " ".join(
                    (
                        entry.record_id,
                        entry.source_id,
                        entry.kind,
                        entry.description,
                        entry.semantic_target,
                        entry.exact_gap or "",
                        entry.source.category or "",
                        *entry.authority_paths,
                        *entry.source.required_tool_ids,
                    )
                ).casefold()
                if any(token not in haystack for token in query_tokens):
                    return False
            return True

        selected = tuple(entry for entry in self.entries if matches(entry))
        page = selected[offset : offset + limit]
        return {
            "schema_version": HARNESS_BEHAVIOR_DISPOSITION_SCHEMA_VERSION,
            "kind": kind,
            "preliminary_disposition": preliminary_disposition,
            "query": query,
            "offset": offset,
            "limit": limit,
            "total": len(selected),
            "has_more": offset + len(page) < len(selected),
            "entries": [entry.as_dict() for entry in page],
        }


__all__ = [
    "HARNESS_BEHAVIOR_DISPOSITION_SCHEMA_VERSION",
    "MAX_HARNESS_BEHAVIOR_DISPOSITION_BYTES",
    "MAX_HARNESS_BEHAVIOR_DISPOSITION_PAGE",
    "HarnessBehaviorDispositionEntry",
    "HarnessBehaviorDispositionError",
    "HarnessBehaviorDispositionLedger",
    "HarnessBehaviorPromptSnapshot",
    "HarnessBehaviorSourceSnapshot",
]
