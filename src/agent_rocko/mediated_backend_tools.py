"""Closed host-injected service backends for the canonical tool mediator."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .mediated_tool_contracts import (
    MediatedToolContext,
    MediatedToolDefinition,
    MediatedToolHandler,
)
from .mediated_tool_registry import MediatedToolRegistry
from .operation_debug_log import OperationDebugLog, OperationDebugLogError


MEDIATED_BACKEND_SCHEMA_VERSION = "1.0.0"
MAX_MEDIATED_BACKEND_BINDINGS = 64
BACKEND_FAMILIES = MappingProxyType(
    {
        "web": ("web.", "web.request", "web.research"),
        "browser": ("browser.", "browser.control", "browser.control"),
        "computer": ("computer.", "computer.control", "computer.control"),
        "creator": ("creator.", "creator.execute", "creator.execute"),
        "publication": (
            "publication.",
            "publication.execute",
            "publication.execute",
        ),
    }
)
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_GENERIC_EXECUTION_TOKENS = frozenset(
    {"cmd", "command", "exec", "powershell", "python", "shell", "terminal"}
)


class MediatedBackendToolError(RuntimeError):
    """Raised when a host backend binding violates the closed contract."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _identifier(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


@dataclass(frozen=True)
class MediatedBackendToolBinding:
    """One reviewed backend implementation bound to one exact tool contract."""

    backend_id: str
    backend_family: str
    backend_version: str
    backend_configuration_sha256: str
    definition: MediatedToolDefinition
    handler: MediatedToolHandler = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "backend_id", _identifier(self.backend_id, "backend_id")
        )
        if self.backend_family not in BACKEND_FAMILIES:
            raise ValueError("backend_family is unsupported")
        if (
            not isinstance(self.backend_version, str)
            or _VERSION.fullmatch(self.backend_version) is None
        ):
            raise ValueError("backend_version is invalid")
        if (
            not isinstance(self.backend_configuration_sha256, str)
            or _SHA256.fullmatch(self.backend_configuration_sha256) is None
        ):
            raise ValueError("backend_configuration_sha256 is invalid")
        if not isinstance(self.definition, MediatedToolDefinition):
            raise TypeError("definition must be a MediatedToolDefinition")
        if not callable(self.handler):
            raise TypeError("backend handler must be callable")

        prefix, authority, skill_id = BACKEND_FAMILIES[self.backend_family]
        if not self.definition.tool_id.startswith(prefix):
            raise ValueError("backend tool_id does not match its family")
        if self.definition.category != self.backend_family:
            raise ValueError("backend tool category does not match its family")
        if self.definition.effect != "external_effect":
            raise ValueError("service backend tools must be external effects")
        if not self.definition.approval_required:
            raise ValueError("service backend tools must require exact approval")
        if set(self.definition.required_authorities) != {authority, "tool.invoke"}:
            raise ValueError(
                "backend tool authorities are not the exact family ceiling"
            )
        if tuple(self.definition.required_skill_ids) != (skill_id,):
            raise ValueError("backend tool skill does not match its family")
        if self.definition.implementation_sha256 != self.backend_configuration_sha256:
            raise ValueError(
                "backend configuration must be sealed into the tool definition"
            )
        tokens = {
            token.casefold()
            for token in re.split(r"[^A-Za-z0-9]+", self.definition.tool_id)
            if token
        }
        if tokens & _GENERIC_EXECUTION_TOKENS:
            raise ValueError("generic command or shell backend tools are forbidden")

    @property
    def contract_sha256(self) -> str:
        return hashlib.sha256(
            _canonical_json(
                {
                    "schema_version": MEDIATED_BACKEND_SCHEMA_VERSION,
                    "backend_id": self.backend_id,
                    "backend_family": self.backend_family,
                    "backend_version": self.backend_version,
                    "backend_configuration_sha256": (self.backend_configuration_sha256),
                    "definition": self.definition.as_dict(),
                }
            )
        ).hexdigest()

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_BACKEND_SCHEMA_VERSION,
            "backend_id": self.backend_id,
            "backend_family": self.backend_family,
            "backend_version": self.backend_version,
            "backend_configuration_sha256": self.backend_configuration_sha256,
            "contract_sha256": self.contract_sha256,
            "definition": self.definition.as_dict(),
        }


class MediatedBackendToolCatalog:
    """Immutable explicit service bindings; no discovery or ambient registration."""

    def __init__(
        self,
        bindings: Sequence[MediatedBackendToolBinding],
        *,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        normalized = tuple(bindings)
        if not normalized or len(normalized) > MAX_MEDIATED_BACKEND_BINDINGS:
            raise ValueError("backend catalog size is outside its supported bound")
        if any(not isinstance(item, MediatedBackendToolBinding) for item in normalized):
            raise TypeError("backend catalog contains an invalid binding")
        tool_ids = [item.definition.tool_id for item in normalized]
        if len(tool_ids) != len(set(tool_ids)):
            raise ValueError("backend catalog contains duplicate tool IDs")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.bindings = tuple(
            sorted(normalized, key=lambda item: item.definition.tool_id)
        )
        self.operation_log = operation_log
        self.catalog_sha256 = hashlib.sha256(
            _canonical_json(
                {
                    "schema_version": MEDIATED_BACKEND_SCHEMA_VERSION,
                    "bindings": [item.as_dict() for item in self.bindings],
                }
            )
        ).hexdigest()

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_BACKEND_SCHEMA_VERSION,
            "catalog_sha256": self.catalog_sha256,
            "bindings": [item.as_dict() for item in self.bindings],
            "ambient_discovery": False,
            "generic_shell_available": False,
        }

    def register_into(self, registry: MediatedToolRegistry) -> None:
        if not isinstance(registry, MediatedToolRegistry):
            raise TypeError("registry must be a MediatedToolRegistry")
        if registry.sealed:
            raise MediatedBackendToolError(
                "cannot add backend tools to a sealed registry"
            )
        for binding in self.bindings:
            registry.register(binding.definition, self._handler(binding))

    def _emit(
        self,
        context: MediatedToolContext,
        binding: MediatedBackendToolBinding,
        *,
        event_type: str,
        message: str,
        outcome: str,
        details: Mapping[str, Any],
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="mediated_backend_tool",
            message=message,
            correlation={
                "operation_id": context.operation_id,
                "workload_id": context.workload_id,
                "invocation_id": context.invocation_id,
                "lease_id": context.lease_id,
            },
            details={
                "backend_id": binding.backend_id,
                "backend_family": binding.backend_family,
                "backend_version": binding.backend_version,
                "backend_configuration_sha256": (binding.backend_configuration_sha256),
                "backend_contract_sha256": binding.contract_sha256,
                "backend_catalog_sha256": self.catalog_sha256,
                **dict(details),
            },
            outcome=outcome,
            durable=True,
        )

    def _handler(self, binding: MediatedBackendToolBinding) -> MediatedToolHandler:
        def execute(
            context: MediatedToolContext,
            arguments: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            if context.cancellation is not None and context.cancellation.is_set():
                raise MediatedBackendToolError(
                    "backend tool was cancelled before start"
                )
            self._emit(
                context,
                binding,
                event_type="harness.backend_tool.started",
                message="Started an exact host-injected backend tool.",
                outcome="started",
                details={"tool_id": binding.definition.tool_id},
            )
            try:
                raw = binding.handler(context, arguments)
                if not isinstance(raw, Mapping):
                    raise TypeError("backend handler result must be an object")
                result = {
                    "schema_version": MEDIATED_BACKEND_SCHEMA_VERSION,
                    "backend": {
                        "backend_id": binding.backend_id,
                        "backend_family": binding.backend_family,
                        "backend_version": binding.backend_version,
                        "backend_configuration_sha256": (
                            binding.backend_configuration_sha256
                        ),
                        "contract_sha256": binding.contract_sha256,
                        "catalog_sha256": self.catalog_sha256,
                    },
                    "tool_id": binding.definition.tool_id,
                    "result": dict(raw),
                    "host_injected_backend": True,
                    "provider_defined_backend": False,
                    "ambient_discovery_used": False,
                    "generic_shell_used": False,
                }
                result_sha256 = hashlib.sha256(_canonical_json(result)).hexdigest()
            except Exception as error:
                self._emit(
                    context,
                    binding,
                    event_type="harness.backend_tool.failed",
                    message="Exact host-injected backend tool failed.",
                    outcome="failed",
                    level="ERROR",
                    details={
                        "tool_id": binding.definition.tool_id,
                        "exception_type": type(error).__name__,
                        "exception_message": str(error),
                    },
                )
                raise
            try:
                self._emit(
                    context,
                    binding,
                    event_type="harness.backend_tool.completed",
                    message="Completed an exact host-injected backend tool.",
                    outcome="completed",
                    details={
                        "tool_id": binding.definition.tool_id,
                        "result_sha256": result_sha256,
                    },
                )
            except (OSError, OperationDebugLogError):
                # The log counted the write failure. Return the completed result for its durable receipt.
                pass
            return result

        return execute


__all__ = [
    "BACKEND_FAMILIES",
    "MAX_MEDIATED_BACKEND_BINDINGS",
    "MEDIATED_BACKEND_SCHEMA_VERSION",
    "MediatedBackendToolBinding",
    "MediatedBackendToolCatalog",
    "MediatedBackendToolError",
]
