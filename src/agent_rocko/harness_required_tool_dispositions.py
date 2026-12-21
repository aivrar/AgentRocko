"""Machine-readable semantic dispositions for required retained TQ tools.

The ledger records a product decision, not a tool registration.  It is kept
separate from the orchestrator, CLI, and mediated catalogs so reading it can
never import donor source, add aliases, or change production composition.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .bounded_json import read_bounded_json


HARNESS_REQUIRED_TOOL_DISPOSITION_SCHEMA_VERSION = 1
MAX_HARNESS_REQUIRED_TOOL_DISPOSITION_BYTES = 256 * 1024
MAX_HARNESS_REQUIRED_TOOL_DISPOSITION_PAGE = 64
_LEDGER_FILE = "required-tool-semantic-dispositions.json"
_SOURCE_MANIFEST_FILE = "required-tool-source-manifest.json"
_APPLICATION_CATALOG = Path("config/product/application-services.json")
_TOOL_ID = re.compile(r"\A[a-z][a-z0-9_.-]{0,127}\Z")
_ACTION = re.compile(r"\A[a-z][a-z0-9_.-]{0,127}\Z")
_ALLOWED_DISPOSITIONS = (
    "adapt",
    "optional",
    "reject",
    "retire",
    "unify",
)
_ALLOWED_EQUIVALENCE_STATES = (
    "composed",
    "conditionally_composed",
    "implementation_only",
    "intentionally_rejected",
    "intentionally_retired",
    "missing",
    "partial",
)
_CAPABILITY_RELATIONSHIPS = frozenset(
    {"building_block", "equivalent", "related_only"}
)
_TOOL_RELATIONSHIPS = frozenset({"equivalent", "implementation_only"})
_AUTHORITY_RELATIONSHIPS = frozenset(
    {
        "building_block",
        "equivalent",
        "implementation_only",
        "policy_boundary",
        "related_only",
    }
)


class HarnessRequiredToolDispositionError(RuntimeError):
    """The required-tool semantic disposition ledger failed closed."""


def _object(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise HarnessRequiredToolDispositionError(f"{field} must be an object")
    return value


def _array(value: Any, field: str, *, maximum: int) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise HarnessRequiredToolDispositionError(f"{field} must be an array")
    result = tuple(value)
    if len(result) > maximum:
        raise HarnessRequiredToolDispositionError(f"{field} exceeds its bound")
    return result


def _text(value: Any, field: str, *, maximum: int = 16 * 1024) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HarnessRequiredToolDispositionError(
            f"{field} must be non-empty text"
        )
    selected = value.strip()
    if len(selected.encode("utf-8")) > maximum:
        raise HarnessRequiredToolDispositionError(f"{field} exceeds its byte limit")
    return selected


def _nullable_text(value: Any, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _exact_fields(value: Mapping[str, Any], expected: set[str], field: str) -> None:
    if set(value) != expected:
        raise HarnessRequiredToolDispositionError(
            f"{field} fields differ from the semantic ledger contract"
        )


def _relative_path(value: Any, field: str) -> str:
    selected = _text(value, field, maximum=4096)
    if "\\" in selected:
        raise HarnessRequiredToolDispositionError(
            f"{field} must be a normalized relative path"
        )
    path = Path(selected)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != selected:
        raise HarnessRequiredToolDispositionError(
            f"{field} must be a normalized relative path"
        )
    return selected


@dataclass(frozen=True)
class RequiredToolCapabilityPath:
    """One concrete AR application-capability relationship."""

    capability_id: str
    actions: tuple[str, ...]
    relationship: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "actions": list(self.actions),
            "relationship": self.relationship,
        }


@dataclass(frozen=True)
class RequiredToolToolPath:
    """One concrete AR mediated-tool relationship."""

    tool_id: str
    relationship: str

    def as_dict(self) -> dict[str, str]:
        return {"tool_id": self.tool_id, "relationship": self.relationship}


@dataclass(frozen=True)
class RequiredToolAuthorityPath:
    """One concrete AR source authority or policy boundary."""

    path: str
    relationship: str

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "relationship": self.relationship}


@dataclass(frozen=True)
class RequiredToolSemanticDisposition:
    """One bounded semantic decision for a required retained donor tool."""

    tool_id: str
    disposition: str
    semantic_target: str
    production_equivalent_state: str
    production_composed_equivalent: bool
    availability_condition: str | None
    capabilities: tuple[RequiredToolCapabilityPath, ...]
    tools: tuple[RequiredToolToolPath, ...]
    authorities: tuple[RequiredToolAuthorityPath, ...]
    exact_gap: str | None
    decision: str
    source_evidence_state: str
    alias_added: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": HARNESS_REQUIRED_TOOL_DISPOSITION_SCHEMA_VERSION,
            "tool_id": self.tool_id,
            "disposition": self.disposition,
            "semantic_target": self.semantic_target,
            "production_equivalent_state": self.production_equivalent_state,
            "production_composed_equivalent": self.production_composed_equivalent,
            "availability_condition": self.availability_condition,
            "ar_paths": {
                "capabilities": [item.as_dict() for item in self.capabilities],
                "tools": [item.as_dict() for item in self.tools],
                "authorities": [item.as_dict() for item in self.authorities],
            },
            "exact_gap": self.exact_gap,
            "decision": self.decision,
            "source_evidence_state": self.source_evidence_state,
            "alias_added": self.alias_added,
        }


class HarnessRequiredToolDispositionLedger:
    """Verify the 21-way ledger without importing or executing donor code."""

    def __init__(
        self,
        library_root: str | Path,
        *,
        repository_root: str | Path,
    ) -> None:
        self.library_root = self._real_directory(library_root, "library_root")
        self.repository_root = self._real_directory(
            repository_root, "repository_root"
        )
        ledger = read_bounded_json(
            self.library_root / _LEDGER_FILE,
            max_bytes=MAX_HARNESS_REQUIRED_TOOL_DISPOSITION_BYTES,
        )
        source = read_bounded_json(
            self.library_root / _SOURCE_MANIFEST_FILE,
            max_bytes=128 * 1024,
        )
        self._validate_top_level(ledger, source)
        ledger_object = _object(ledger, "ledger")
        source_object = _object(source, "source_manifest")
        source_payload = _object(source_object.get("payload"), "source_manifest.payload")
        source_tool_ids = tuple(
            _text(item, "source_manifest.payload.target_tool_ids[]", maximum=128)
            for item in _array(
                source_payload.get("target_tool_ids"),
                "source_manifest.payload.target_tool_ids",
                maximum=64,
            )
        )
        if source_tool_ids != tuple(sorted(set(source_tool_ids))):
            raise HarnessRequiredToolDispositionError(
                "source target tool IDs must be unique and sorted"
            )
        entries = tuple(
            self._parse_entry(item, index)
            for index, item in enumerate(
                _array(ledger_object.get("entries"), "ledger.entries", maximum=64)
            )
        )
        tool_ids = tuple(item.tool_id for item in entries)
        if tool_ids != source_tool_ids:
            raise HarnessRequiredToolDispositionError(
                "semantic ledger tool IDs differ from the required-tool inventory"
            )
        if len(entries) != source_payload.get("target_tool_count"):
            raise HarnessRequiredToolDispositionError(
                "semantic ledger entry count differs from the source inventory"
            )
        self._validate_ar_paths(entries)
        self.entries = entries
        self.tool_ids = tool_ids
        self.entry_map = MappingProxyType({item.tool_id: item for item in entries})
        self.ledger_id = _text(ledger_object.get("ledger_id"), "ledger.ledger_id")

    @staticmethod
    def _real_directory(value: str | Path, field: str) -> Path:
        candidate = Path(os.path.abspath(os.fspath(value)))
        if candidate.is_symlink() or not candidate.is_dir():
            raise HarnessRequiredToolDispositionError(
                f"{field} must be a real directory"
            )
        return candidate.resolve(strict=True)

    @staticmethod
    def _validate_top_level(ledger: Any, source: Any) -> None:
        ledger_object = _object(ledger, "ledger")
        source_object = _object(source, "source_manifest")
        _exact_fields(
            ledger_object,
            {
                "allowed_dispositions",
                "allowed_equivalence_states",
                "entries",
                "invariants",
                "ledger_id",
                "recorded_at",
                "schema_version",
                "source_inventory",
            },
            "ledger",
        )
        if (
            type(ledger_object.get("schema_version")) is not int
            or ledger_object.get("schema_version") != 1
        ):
            raise HarnessRequiredToolDispositionError(
                "semantic ledger schema version is unsupported"
            )
        if tuple(
            _array(
                ledger_object.get("allowed_dispositions"),
                "ledger.allowed_dispositions",
                maximum=16,
            )
        ) != _ALLOWED_DISPOSITIONS:
            raise HarnessRequiredToolDispositionError(
                "semantic ledger disposition vocabulary changed"
            )
        if tuple(
            _array(
                ledger_object.get("allowed_equivalence_states"),
                "ledger.allowed_equivalence_states",
                maximum=16,
            )
        ) != _ALLOWED_EQUIVALENCE_STATES:
            raise HarnessRequiredToolDispositionError(
                "semantic ledger equivalence vocabulary changed"
            )
        invariants = _object(ledger_object.get("invariants"), "ledger.invariants")
        expected_invariants = {
            "source_preservation_is_production_parity": False,
            "preserved_source_execution_enabled": False,
            "donor_aliases_added": False,
            "production_composition_changed_by_ledger": False,
        }
        if set(invariants) != set(expected_invariants) or any(
            invariants[key] is not expected
            for key, expected in expected_invariants.items()
        ):
            raise HarnessRequiredToolDispositionError(
                "semantic ledger cannot change execution or production composition"
            )
        inventory = _object(
            ledger_object.get("source_inventory"), "ledger.source_inventory"
        )
        _exact_fields(
            inventory,
            {"library_id", "manifest_path", "target_tool_count"},
            "ledger.source_inventory",
        )
        if inventory.get("manifest_path") != (
            "config/product/harness-library/required-tool-source-manifest.json"
        ):
            raise HarnessRequiredToolDispositionError(
                "semantic ledger source manifest path is not canonical"
            )
        if inventory.get("target_tool_count") != 21:
            raise HarnessRequiredToolDispositionError(
                "semantic ledger must cover exactly 21 required tools"
            )
        source_payload = _object(source_object.get("payload"), "source_manifest.payload")
        qualification = _object(
            source_object.get("qualification"), "source_manifest.qualification"
        )
        if (
            inventory.get("library_id") != source_object.get("library_id")
            or source_payload.get("target_tool_count") != 21
        ):
            raise HarnessRequiredToolDispositionError(
                "semantic ledger source inventory identity differs"
            )
        if (
            qualification.get("source_preserved") is not True
            or qualification.get("production_registry_enabled") is not False
            or qualification.get("execution_enabled") is not False
            or qualification.get("adaptation_required") is not True
        ):
            raise HarnessRequiredToolDispositionError(
                "preserved donor source cannot be treated as production parity"
            )

    def _parse_entry(self, value: Any, index: int) -> RequiredToolSemanticDisposition:
        field = f"ledger.entries[{index}]"
        item = _object(value, field)
        _exact_fields(
            item,
            {
                "alias_added",
                "ar_paths",
                "availability_condition",
                "decision",
                "disposition",
                "exact_gap",
                "production_composed_equivalent",
                "production_equivalent_state",
                "semantic_target",
                "source_evidence_state",
                "tool_id",
            },
            field,
        )
        tool_id = _text(item.get("tool_id"), f"{field}.tool_id", maximum=128)
        if _TOOL_ID.fullmatch(tool_id) is None:
            raise HarnessRequiredToolDispositionError(f"{field}.tool_id is invalid")
        disposition = _text(item.get("disposition"), f"{field}.disposition")
        if disposition not in _ALLOWED_DISPOSITIONS:
            raise HarnessRequiredToolDispositionError(
                f"{field}.disposition is unsupported"
            )
        state = _text(
            item.get("production_equivalent_state"),
            f"{field}.production_equivalent_state",
        )
        if state not in _ALLOWED_EQUIVALENCE_STATES:
            raise HarnessRequiredToolDispositionError(
                f"{field}.production_equivalent_state is unsupported"
            )
        composed = item.get("production_composed_equivalent")
        if not isinstance(composed, bool):
            raise HarnessRequiredToolDispositionError(
                f"{field}.production_composed_equivalent must be boolean"
            )
        availability = _nullable_text(
            item.get("availability_condition"), f"{field}.availability_condition"
        )
        gap = _nullable_text(item.get("exact_gap"), f"{field}.exact_gap")
        paths = _object(item.get("ar_paths"), f"{field}.ar_paths")
        _exact_fields(
            paths,
            {"authorities", "capabilities", "tools"},
            f"{field}.ar_paths",
        )
        capabilities = tuple(
            self._parse_capability_path(path, f"{field}.ar_paths.capabilities[{offset}]")
            for offset, path in enumerate(
                _array(
                    paths.get("capabilities"),
                    f"{field}.ar_paths.capabilities",
                    maximum=32,
                )
            )
        )
        tools = tuple(
            self._parse_tool_path(path, f"{field}.ar_paths.tools[{offset}]")
            for offset, path in enumerate(
                _array(paths.get("tools"), f"{field}.ar_paths.tools", maximum=32)
            )
        )
        authorities = tuple(
            self._parse_authority_path(
                path, f"{field}.ar_paths.authorities[{offset}]"
            )
            for offset, path in enumerate(
                _array(
                    paths.get("authorities"),
                    f"{field}.ar_paths.authorities",
                    maximum=32,
                )
            )
        )
        relationships = {
            *(path.relationship for path in capabilities),
            *(path.relationship for path in tools),
            *(path.relationship for path in authorities),
        }
        if composed:
            if state not in {"composed", "conditionally_composed"} or gap is not None:
                raise HarnessRequiredToolDispositionError(
                    f"{field} overstates production composition"
                )
            if "equivalent" not in relationships:
                raise HarnessRequiredToolDispositionError(
                    f"{field} lacks a concrete production equivalent path"
                )
            if (state == "conditionally_composed") != (availability is not None):
                raise HarnessRequiredToolDispositionError(
                    f"{field} has inconsistent conditional availability"
                )
        else:
            if state in {"composed", "conditionally_composed"} or gap is None:
                raise HarnessRequiredToolDispositionError(
                    f"{field} must record the exact production gap"
                )
            if availability is not None or "equivalent" in relationships:
                raise HarnessRequiredToolDispositionError(
                    f"{field} marks a non-composed path as equivalent"
                )
        if (disposition == "reject") != (state == "intentionally_rejected"):
            raise HarnessRequiredToolDispositionError(
                f"{field} reject disposition/state mismatch"
            )
        if (disposition == "retire") != (state == "intentionally_retired"):
            raise HarnessRequiredToolDispositionError(
                f"{field} retire disposition/state mismatch"
            )
        if item.get("source_evidence_state") != "preserved_non_executing":
            raise HarnessRequiredToolDispositionError(
                f"{field} source evidence state is unsafe"
            )
        if item.get("alias_added") is not False:
            raise HarnessRequiredToolDispositionError(
                f"{field} cannot add a donor-name alias"
            )
        return RequiredToolSemanticDisposition(
            tool_id=tool_id,
            disposition=disposition,
            semantic_target=_text(
                item.get("semantic_target"), f"{field}.semantic_target"
            ),
            production_equivalent_state=state,
            production_composed_equivalent=composed,
            availability_condition=availability,
            capabilities=capabilities,
            tools=tools,
            authorities=authorities,
            exact_gap=gap,
            decision=_text(item.get("decision"), f"{field}.decision"),
            source_evidence_state="preserved_non_executing",
            alias_added=False,
        )

    @staticmethod
    def _parse_capability_path(
        value: Any, field: str
    ) -> RequiredToolCapabilityPath:
        item = _object(value, field)
        _exact_fields(item, {"actions", "capability_id", "relationship"}, field)
        capability_id = _text(
            item.get("capability_id"), f"{field}.capability_id", maximum=128
        )
        if _TOOL_ID.fullmatch(capability_id) is None:
            raise HarnessRequiredToolDispositionError(
                f"{field}.capability_id is invalid"
            )
        actions = tuple(
            _text(action, f"{field}.actions[]", maximum=128)
            for action in _array(item.get("actions"), f"{field}.actions", maximum=64)
        )
        if actions != tuple(sorted(set(actions))) or any(
            _ACTION.fullmatch(action) is None for action in actions
        ):
            raise HarnessRequiredToolDispositionError(
                f"{field}.actions must be unique sorted action IDs"
            )
        relationship = _text(item.get("relationship"), f"{field}.relationship")
        if relationship not in _CAPABILITY_RELATIONSHIPS:
            raise HarnessRequiredToolDispositionError(
                f"{field}.relationship is unsupported"
            )
        return RequiredToolCapabilityPath(capability_id, actions, relationship)

    @staticmethod
    def _parse_tool_path(value: Any, field: str) -> RequiredToolToolPath:
        item = _object(value, field)
        _exact_fields(item, {"relationship", "tool_id"}, field)
        tool_id = _text(item.get("tool_id"), f"{field}.tool_id", maximum=128)
        if _TOOL_ID.fullmatch(tool_id) is None:
            raise HarnessRequiredToolDispositionError(f"{field}.tool_id is invalid")
        relationship = _text(item.get("relationship"), f"{field}.relationship")
        if relationship not in _TOOL_RELATIONSHIPS:
            raise HarnessRequiredToolDispositionError(
                f"{field}.relationship is unsupported"
            )
        return RequiredToolToolPath(tool_id, relationship)

    @staticmethod
    def _parse_authority_path(value: Any, field: str) -> RequiredToolAuthorityPath:
        item = _object(value, field)
        _exact_fields(item, {"path", "relationship"}, field)
        relationship = _text(item.get("relationship"), f"{field}.relationship")
        if relationship not in _AUTHORITY_RELATIONSHIPS:
            raise HarnessRequiredToolDispositionError(
                f"{field}.relationship is unsupported"
            )
        return RequiredToolAuthorityPath(
            _relative_path(item.get("path"), f"{field}.path"), relationship
        )

    def _validate_ar_paths(
        self, entries: tuple[RequiredToolSemanticDisposition, ...]
    ) -> None:
        catalog_value = read_bounded_json(
            self.repository_root / _APPLICATION_CATALOG,
            max_bytes=512 * 1024,
        )
        catalog = _object(catalog_value, "application_service_catalog")
        capability_ids = {
            _text(
                _object(item, "application_service_catalog.capabilities[]").get(
                    "capability_id"
                ),
                "application_service_catalog.capabilities[].capability_id",
                maximum=128,
            )
            for item in _array(
                catalog.get("capabilities"),
                "application_service_catalog.capabilities",
                maximum=256,
            )
        }
        for entry in entries:
            listed_capabilities = tuple(path.capability_id for path in entry.capabilities)
            listed_tools = tuple(path.tool_id for path in entry.tools)
            listed_authorities = tuple(path.path for path in entry.authorities)
            if len(set(listed_capabilities)) != len(listed_capabilities):
                raise HarnessRequiredToolDispositionError(
                    f"{entry.tool_id} repeats an AR capability path"
                )
            if len(set(listed_tools)) != len(listed_tools):
                raise HarnessRequiredToolDispositionError(
                    f"{entry.tool_id} repeats an AR tool path"
                )
            if len(set(listed_authorities)) != len(listed_authorities):
                raise HarnessRequiredToolDispositionError(
                    f"{entry.tool_id} repeats an AR authority path"
                )
            missing = sorted(set(listed_capabilities) - capability_ids)
            if missing:
                raise HarnessRequiredToolDispositionError(
                    f"{entry.tool_id} names unknown AR capabilities: {missing}"
                )
            for relative in listed_authorities:
                candidate = self.repository_root / relative
                if candidate.is_symlink() or not candidate.is_file():
                    raise HarnessRequiredToolDispositionError(
                        f"{entry.tool_id} authority path is unavailable: {relative}"
                    )
                resolved = candidate.resolve(strict=True)
                try:
                    resolved.relative_to(self.repository_root)
                except ValueError as error:
                    raise HarnessRequiredToolDispositionError(
                        f"{entry.tool_id} authority path escapes the repository"
                    ) from error

    def summary(self) -> dict[str, Any]:
        dispositions = Counter(item.disposition for item in self.entries)
        states = Counter(item.production_equivalent_state for item in self.entries)
        composed = sum(
            item.production_composed_equivalent for item in self.entries
        )
        return {
            "schema_version": HARNESS_REQUIRED_TOOL_DISPOSITION_SCHEMA_VERSION,
            "ledger_id": self.ledger_id,
            "target_tool_count": len(self.entries),
            "disposition_counts": dict(sorted(dispositions.items())),
            "production_equivalent_state_counts": dict(sorted(states.items())),
            "production_composed_equivalent_count": composed,
            "production_gap_count": len(self.entries) - composed,
            "source_preservation_is_production_parity": False,
            "preserved_source_execution_enabled": False,
            "donor_aliases_added": False,
            "production_composition_changed_by_ledger": False,
        }

    def page(
        self,
        *,
        disposition: str | None = None,
        production_equivalent_state: str | None = None,
        offset: int = 0,
        limit: int = 32,
    ) -> dict[str, Any]:
        if disposition is not None and disposition not in _ALLOWED_DISPOSITIONS:
            raise ValueError("disposition is unsupported")
        if (
            production_equivalent_state is not None
            and production_equivalent_state not in _ALLOWED_EQUIVALENCE_STATES
        ):
            raise ValueError("production_equivalent_state is unsupported")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_HARNESS_REQUIRED_TOOL_DISPOSITION_PAGE
        ):
            raise ValueError("limit is outside its bound")
        selected = tuple(
            item
            for item in self.entries
            if (disposition is None or item.disposition == disposition)
            and (
                production_equivalent_state is None
                or item.production_equivalent_state == production_equivalent_state
            )
        )
        page = selected[offset : offset + limit]
        return {
            "schema_version": HARNESS_REQUIRED_TOOL_DISPOSITION_SCHEMA_VERSION,
            "disposition": disposition,
            "production_equivalent_state": production_equivalent_state,
            "offset": offset,
            "limit": limit,
            "total": len(selected),
            "has_more": offset + len(page) < len(selected),
            "entries": [item.as_dict() for item in page],
        }


__all__ = [
    "HARNESS_REQUIRED_TOOL_DISPOSITION_SCHEMA_VERSION",
    "MAX_HARNESS_REQUIRED_TOOL_DISPOSITION_BYTES",
    "MAX_HARNESS_REQUIRED_TOOL_DISPOSITION_PAGE",
    "HarnessRequiredToolDispositionError",
    "HarnessRequiredToolDispositionLedger",
    "RequiredToolAuthorityPath",
    "RequiredToolCapabilityPath",
    "RequiredToolSemanticDisposition",
    "RequiredToolToolPath",
]
