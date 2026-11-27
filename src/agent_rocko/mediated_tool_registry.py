"""Explicit, sealed catalog for mediated tools."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import re
from typing import Any

from .harness_routing import HarnessRoutingBinding
from .mediated_tool_contracts import (
    MAX_MEDIATED_TOOL_DEFINITIONS,
    MEDIATED_TOOL_SCHEMA_VERSION,
    MediatedToolDefinition,
    MediatedToolError,
    MediatedToolHandler,
    MediatedToolPermissionDenied,
    _canonical_json,
    _identifier,
    _routing_sha256,
    _sha256,
    _version,
)


def provider_tool_name(tool_id: str, *, catalog_sha256: str) -> str:
    """Use the same exact name for advertising and schema discovery."""
    candidate = re.sub(r"[^A-Za-z0-9_-]", "_", tool_id)
    if len(candidate) <= 64:
        return candidate
    suffix = _sha256(f"{catalog_sha256}:{tool_id}".encode("utf-8"))[:12]
    return f"{candidate[:51]}_{suffix}"


@dataclass(frozen=True)
class RegisteredMediatedTool:
    """One definition, handler, and optional pure input check.

    Validator semantics must be covered by the definition implementation hash.
    """

    definition: MediatedToolDefinition
    handler: MediatedToolHandler
    argument_validator: Callable[[Mapping[str, Any]], None] | None = None

    def validate_arguments(self, value: Any) -> dict[str, Any]:
        arguments = self.definition.validate_arguments(value)
        if self.argument_validator is not None:
            self.argument_validator(arguments)
        return arguments


class MediatedToolRegistry:
    """Explicit seal-once registry; there is no decorator or ambient singleton."""

    def __init__(self, *, granted_effects: frozenset[str] | None = None) -> None:
        self._granted_effects = granted_effects
        self._entries: dict[str, RegisteredMediatedTool] = {}
        self._sealed = False

    @property
    def sealed(self) -> bool:
        return self._sealed

    def register(
        self,
        definition: MediatedToolDefinition,
        handler: MediatedToolHandler,
        *,
        argument_validator: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> None:
        if self._sealed:
            raise MediatedToolError("tool registry is sealed")
        if not isinstance(definition, MediatedToolDefinition):
            raise TypeError("definition must be a MediatedToolDefinition")
        if (self._granted_effects is not None and definition.approval_required
                and definition.tool_id not in self._granted_effects):
            return
        if not callable(handler):
            raise TypeError("tool handler must be callable")
        if argument_validator is not None and not callable(argument_validator):
            raise TypeError("tool argument validator must be callable")
        if definition.tool_id in self._entries:
            raise MediatedToolError("tool_id is already registered")
        if len(self._entries) >= MAX_MEDIATED_TOOL_DEFINITIONS:
            raise MediatedToolError("tool registry exceeds its item limit")
        self._entries[definition.tool_id] = RegisteredMediatedTool(definition, handler, argument_validator)

    def seal(self) -> None:
        if self._sealed:
            return
        if not self._entries:
            raise MediatedToolError("tool registry cannot seal while empty")
        self._sealed = True

    def _require_sealed(self) -> None:
        if not self._sealed:
            raise MediatedToolError("tool registry must be sealed before use")

    @property
    def catalog_sha256(self) -> str:
        self._require_sealed()
        definitions = [
            self._entries[name].definition.as_dict() for name in sorted(self._entries)
        ]
        return _sha256(_canonical_json(definitions, name="tool catalog"))

    def resolve(self, tool_id: str, version: str) -> RegisteredMediatedTool:
        self._require_sealed()
        tool_id = _identifier(tool_id, "tool_id")
        version = _version(version)
        entry = self._entries.get(tool_id)
        if entry is None:
            raise MediatedToolError("tool is not registered")
        if entry.definition.version != version:
            raise MediatedToolError("tool version is not registered")
        return entry

    @staticmethod
    def _visible(
        definition: MediatedToolDefinition,
        binding: HarnessRoutingBinding,
    ) -> bool:
        authorities = set(binding.role.authorities)
        skills = {item.skill_id for item in binding.selected_skills}
        return set(definition.required_authorities).issubset(authorities) and set(
            definition.required_skill_ids
        ).issubset(skills)

    def manifest(self, binding: HarnessRoutingBinding) -> dict[str, object]:
        self._require_sealed()
        if not isinstance(binding, HarnessRoutingBinding):
            raise TypeError("binding must be a HarnessRoutingBinding")
        visible = [
            self._entries[name].definition.summary()
            for name in sorted(self._entries)
            if self._visible(self._entries[name].definition, binding)
        ]
        return {
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
            "catalog_sha256": self.catalog_sha256,
            "routing_receipt_sha256": _routing_sha256(binding),
            "tools": visible,
        }

    def schema(self, tool_id: str, binding: HarnessRoutingBinding) -> dict[str, object]:
        self._require_sealed()
        entry = self._entries.get(_identifier(tool_id, "tool_id"))
        if entry is None or not self._visible(entry.definition, binding):
            raise MediatedToolPermissionDenied("tool is not visible to this routing binding")
        return entry.definition.as_dict()

    def model_schema(self, name: str, binding: HarnessRoutingBinding) -> dict[str, object]:
        """Resolve an exact canonical ID or unique visible provider name.

        Never reverse underscores into dots: identifiers can contain both, and
        long names use a catalog-bound hash. Hidden tools remain undiscoverable.
        """
        self._require_sealed()
        name = _identifier(name, "tool_id")
        if name in self._entries:
            return self.schema(name, binding)
        manifest = self.manifest(binding)
        matches = [row["tool_id"] for row in manifest["tools"]
                   if provider_tool_name(row["tool_id"],
                                         catalog_sha256=manifest["catalog_sha256"]) == name]
        if len(matches) != 1:
            raise MediatedToolPermissionDenied("tool is not visible to this routing binding")
        return self.schema(matches[0], binding)


__all__ = [
    "MediatedToolRegistry",
    "RegisteredMediatedTool",
    "provider_tool_name",
]
