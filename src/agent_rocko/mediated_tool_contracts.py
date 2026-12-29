"""Strict contracts shared by the canonical mediated-tool runtime."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol

from .harness_artifacts import ImmutableHarnessArtifact
from .harness_routing import HarnessRoutingBinding
from .model_provider import CancellationSignal


MEDIATED_TOOL_SCHEMA_VERSION = "1.0.0"
# One compatibility table for registry admission and the exposed schema tool.
TOOL_DISCOVERY_SCHEMA_VERSIONS = MappingProxyType({
    1: "1.0.0", 2: "1.1.0", 3: "1.2.0", 4: "1.2.0", 5: "1.2.0",
    6: "1.3.0", 7: "1.3.0", 8: "1.3.0", 9: "1.3.0", 10: "1.3.0",
    11: "1.3.0", 12: "1.3.0", 13: "1.3.0", 14: "1.3.0", 15: "1.3.0", 16: "1.3.0", 17: "1.3.0", 18: "1.3.0", 19: "1.3.0", 20: "1.3.0", 21: "1.3.0", 22: "1.3.0", 23: "1.3.0", 24: "1.3.0", 25: "1.3.0", 26: "1.3.0",
    27: "1.3.0",
    28: "1.3.0",
    29: "1.3.0",
    30: "1.3.0",
    31: "1.3.0",
    32: "1.3.0",
    33: "1.3.0",
    34: "1.3.0",
    35: "1.3.0",
    36: "1.3.0",
    37: "1.3.0",
    38: "1.3.0",
    39: "1.3.0",
    40: "1.3.0",
    41: "1.3.0",
    42: "1.3.0",
    43: "1.3.0",
    44: "1.3.0",
    45: "1.3.0",
    46: "1.3.0",
    47: "1.3.0",
    48: "1.3.0",
    49: "1.3.0",
    50: "1.3.0",
    51: "1.3.0",
    52: "1.3.0",
    53: "1.3.0",
    54: "1.3.0",
    55: "1.3.0",
    56: "1.3.0",
    57: "1.3.0",
    58: "1.3.0",
    59: "1.3.0",
    60: "1.3.0",
    61: "1.3.0",
    62: "1.3.0",
    63: "1.3.0",
    64: "1.3.0",
    65: "1.3.0",
    66: "1.3.0",
    67: "1.3.0",
    68: "1.3.0",
    69: "1.3.0",
    70: "1.3.0",
    71: "1.3.0",
    72: "1.3.0",
    73: "1.3.0",
    74: "1.3.0",
    75: "1.3.0",
    76: "1.3.0",
    77: "1.3.0",
    78: "1.3.0",
    79: "1.3.0",
    80: "1.3.0",
    81: "1.3.0",
    82: "1.3.0",
    83: "1.3.0",
    84: "1.3.0",
    85: "1.3.0",
    86: "1.3.0",
    87: "1.3.0",
    88: "1.3.0",
    89: "1.3.0",
    90: "1.3.0",
    91: "1.3.0",
    92: "1.3.0",
    93: "1.3.0",
    94: "1.3.0",
    95: "1.3.0",
    96: "1.3.0",
    97: "1.3.0",
    98: "1.3.0",
    99: "1.3.0",
    100: "1.3.0",
    101: "1.3.0",
    102: "1.3.0",
    103: "1.3.0",
    104: "1.3.0",
    105: "1.3.0",
    106: "1.3.0",
    107: "1.3.0",
    108: "1.3.0",
    109: "1.3.0",
    110: "1.3.0",
    111: "1.3.0",
    112: "1.3.0",
    113: "1.3.0",
    114: "1.3.0",
    115: "1.3.0",
    116: "1.3.0",
    117: "1.3.0",
    118: "1.3.0",
    119: "1.3.0",
    120: "1.3.0",
    121: "1.3.0",
    122: "1.3.0",
    123: "1.3.0",
    124: "1.4.0",  # sw26: tool.schema says a listed tool is the model's own to use
    125: "1.4.0",  # merge1: only create_workflow's file_scopes words change
    126: "1.4.0",  # planfix1: only start_change's editable_paths words change
    127: "1.4.0",  # guidefix1: only models.fleet's words on where a CLI login's capacity lives change
    128: "1.5.0",  # imgtool1: adds application.workspaces.image_generate (a worker's own picture in its copy)
    129: "1.6.0",  # imgnodes1: adds application.workspaces.image_nodes; image_generate gains the job tool's recipes
    130: "1.7.0",  # parity-1: page actions opened to models; adds application.self_build.application_update_status
    131: "1.8.0",  # Storage adds shrink_status and shrink.
    132: "1.9.0",  # Model Hub removal review and effect.
    133: "1.9.0",  # Paged conversation recall guidance.
    134: "1.9.0",  # Implementation map and source guidance.
    138: "1.9.0",  # Fleet permission and credential guidance.
    139: "1.9.0",  # Upstream contribution actions.
    140: "1.9.0",  # Dynamic latest-upstream engine review and install tools.
    141: "1.9.0",  # Wave 17: orchestrators.manage retire_capsules.
    142: "1.9.0",  # Rocko Apps v1: apps.read and apps.actions.
    143: "1.9.0",  # VME projects and timeline 49152-byte payload limit.
    144: "1.9.0",  # First-class Node runtime and upfront new_project guidance.
    145: "1.9.0",  # Rocko Apps actions 49152-byte payload limit and apps.actions/omni.manage guidance.
    137: "1.9.0",  # Caller-scoped memory search default.
    136: "1.9.0",  # Native workers use only one writable tree.
    135: "1.9.0",  # Same schema wire format for sandboxed account agents.
})
MAX_MEDIATED_TOOL_ARGUMENT_BYTES = 64 * 1024
MAX_MEDIATED_TOOL_RESULT_BYTES = 64 * 1024
MAX_MEDIATED_TOOL_RESULT_HEAD_BYTES = 8 * 1024
MAX_MEDIATED_TOOL_DEFINITIONS = 512
MAX_MEDIATED_TOOL_PROPERTIES = 64
MAX_MEDIATED_TOOL_ARRAY_ITEMS = 64
# The sealed H4 proposal contains the existing five-level plan inside its
# proposal/arguments envelope. Keep nesting finite, including literal edits.
MAX_MEDIATED_TOOL_SCHEMA_DEPTH = 7
MAX_MEDIATED_TOOL_TEXT_CHARS = 4096
MAX_MEDIATED_TOOL_FILE_BYTES = 16 * 1024 * 1024
MAX_MEDIATED_TOOL_APPROVAL_NS = 24 * 60 * 60 * 1_000_000_000

TOOL_EFFECTS = frozenset({"read_only", "coordination", "workspace_write", "external_effect"})
# The coordination a sub-orchestrator's recursive catalog offers too.
RECURSIVE_COORDINATION_TOOL_IDS = frozenset({
    "application.orchestrators.create", "application.orchestrators.create_workflow",
    "application.orchestrators.run_workflow", "application.orchestrators.control_workflow",
})
# Source216 (auditor 020437 F2): owner-only coordination, never in a recursive catalog. start_change (Source206) runs
# the steps above, each as its own call, for the chat's own Full auto task.
OWNER_COORDINATION_TOOL_IDS = frozenset({"application.orchestrators.start_change",
                                         "application.orchestrators.start_suggested"})  # +Source309b
COORDINATION_TOOL_IDS = RECURSIVE_COORDINATION_TOOL_IDS | OWNER_COORDINATION_TOOL_IDS
TOOL_PERMISSION_DECISIONS = frozenset({"allow", "deny", "require_approval"})
TOOL_RECEIPT_STATUSES = frozenset({"succeeded", "failed", "indeterminate"})

_IDENTIFIER = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_OPAQUE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")
_VERSION = re.compile(r"\A[0-9A-Za-z][0-9A-Za-z._+-]{0,63}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_PROPERTY_TYPES = frozenset(
    {"array", "boolean", "integer", "number", "object", "string"}
)


class MediatedToolError(RuntimeError):
    """Base error for the canonical tool boundary."""


class MediatedToolPermissionDenied(MediatedToolError):
    """The exact routing binding does not permit a tool invocation."""


class MediatedToolGrantRefused(MediatedToolPermissionDenied):
    """B2: the task grant itself refuses this call (expired, revoked, not covered, limit used up). Only this type is
    answered to the model as a refused call; every other permission failure still ends the turn."""


class MediatedToolActionLimitReached(MediatedToolGrantRefused):
    """The live original research grant has no remaining automatic actions."""


class MediatedToolApprovalRequired(MediatedToolError):
    """An exact durable approval is required before execution."""


class MediatedToolInvalidArguments(MediatedToolError):
    """Invalid input can be rejected before granting any effect authority."""


class MediatedToolIndeterminate(MediatedToolError):
    """A prepared invocation has no safe terminal observation."""


# approve1: a card nobody approved ends the call it asked for, before anything ran. The reason is one of these fixed
# tokens, checked where it enters; the receipt's error code is "approval_<reason>" and the model reads the fixed sentence
# as that tool's result. No text from a model or a page goes into either.
APPROVAL_LAPSE_REASONS = {
    "declined": "The person declined this tool call, so it did not run. Carry on without it, or ask the person "
                "what they want instead.",
    "not_answered": "Nobody answered the approval for this tool call in time, so it did not run. Carry on without "
                    "it, and say what still needs the person's approval.",
    "superseded": "The person sent a new message instead of answering this approval, so the call did not run.",
}
APPROVAL_LAPSE_CODES = frozenset("approval_" + reason for reason in APPROVAL_LAPSE_REASONS)
READ_ONLY_REFUSAL_CODE = "permission_level_refused"


class MediatedToolApprovalLapsed(MediatedToolError):
    """approve1: the exact call waiting for approval ends unapproved; it never runs."""

    def __init__(self, reason: str) -> None:
        if type(reason) is not str or reason not in APPROVAL_LAPSE_REASONS:
            raise ValueError("approval lapse reason is unsupported")
        super().__init__(APPROVAL_LAPSE_REASONS[reason])
        self.reason = reason
        self.code = "approval_" + reason


class MediatedToolExecutionError(MediatedToolError):
    """A tool failed or was rejected with a durable terminal receipt."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        receipt: MediatedToolReceipt | None = None,
        failure_detail: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = _identifier(code, "tool error code")
        self.receipt = receipt
        if failure_detail is not None and (
            not isinstance(failure_detail, str) or len(failure_detail.encode("utf-8")) > 6000
        ):
            raise ValueError("tool failure detail must be bounded text")
        self.failure_detail = failure_detail


def _canonical_json(value: Any, *, name: str) -> bytes:
    try:
        return json.dumps(
            _clone_json(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be finite JSON") from exc


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _identifier(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"{name} must be a lowercase dotted identifier")
    return value


def _opaque_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _OPAQUE_ID.fullmatch(value):
        raise ValueError(f"{name} must be a bounded opaque identifier")
    return value


def _version(value: Any) -> str:
    if not isinstance(value, str) or not _VERSION.fullmatch(value):
        raise ValueError("tool version must be a bounded version identifier")
    return value


def _hash(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise ValueError(f"{name} must be lowercase SHA-256")
    return value


def _positive(value: Any, name: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} exceeds its supported maximum")
    return value


def _bounded_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty text")
    if len(value) > MAX_MEDIATED_TOOL_TEXT_CHARS:
        raise ValueError(f"{name} exceeds its supported limit")
    return value


def _identifiers(values: Any, name: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise TypeError(f"{name} must be a tuple")
    normalized = tuple(sorted(_identifier(item, name) for item in values))
    if len(normalized) > MAX_MEDIATED_TOOL_PROPERTIES:
        raise ValueError(f"{name} exceeds its supported item limit")
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{name} must not contain duplicates")
    return normalized


def _freeze_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _freeze_json(item) for key, item in value.items()}
        )
    if isinstance(value, (tuple, list)):
        return tuple(_freeze_json(item) for item in value)
    return value


def _clone_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _clone_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_clone_json(item) for item in value]
    return value


def _routing_sha256(binding: HarnessRoutingBinding) -> str:
    return _sha256(_canonical_json(binding.as_dict(), name="routing binding"))


def _bounded_item_count(value: Any, field: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= MAX_MEDIATED_TOOL_ARRAY_ITEMS
    ):
        raise ValueError(f"{field} is outside its supported item bound")
    return value


def _validate_required_properties(
    required: Any,
    properties: Mapping[str, Any],
    *,
    field: str,
) -> list[str]:
    if not isinstance(required, list) or any(
        not isinstance(item, str) for item in required
    ):
        raise TypeError(f"{field} must be an array of strings")
    normalized = sorted(required)
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{field} must not contain duplicates")
    if not set(normalized).issubset(properties):
        raise ValueError(f"{field} requires an unknown property")
    return normalized


def _validate_property_schema(
    name: str,
    value: Any,
    *,
    depth: int = 1,
) -> dict[str, Any]:
    _identifier(name, "tool property name")
    if depth > MAX_MEDIATED_TOOL_SCHEMA_DEPTH:
        raise ValueError("tool property schema exceeds its nesting depth")
    if not isinstance(value, Mapping):
        raise TypeError("tool property schema must be an object")
    normalized = dict(value)
    property_type = normalized.get("type")
    if not isinstance(property_type, str) or property_type not in _PROPERTY_TYPES:
        raise ValueError("tool property type is unsupported")
    permitted = {"type", "description"}
    if property_type not in {"array", "object"}:
        permitted.add("enum")
    if property_type == "string":
        permitted.update({"minLength", "maxLength"})
    if property_type in {"integer", "number"}:
        permitted.update({"minimum", "maximum"})
    if property_type == "array":
        permitted.update({"items", "minItems", "maxItems", "uniqueItems"})
    if property_type == "object":
        permitted.update({"additionalProperties", "properties", "required", "maxProperties"})
    unexpected = sorted(set(normalized) - permitted)
    if unexpected:
        raise ValueError(f"tool property schema has unexpected fields: {unexpected}")
    if "description" in normalized:
        normalized["description"] = _bounded_text(
            normalized["description"], "tool property description"
        )
    if "enum" in normalized:
        enum = normalized["enum"]
        if not isinstance(enum, list) or not 1 <= len(enum) <= 64:
            raise ValueError("tool property enum must be a bounded nonempty list")
        encoded_items = {_canonical_json(item, name="tool enum item") for item in enum}
        if len(encoded_items) != len(enum):
            raise ValueError("tool property enum must not contain duplicates")
    for field in ("minLength", "maxLength"):
        if field in normalized:
            normalized[field] = _positive(
                normalized[field], field, maximum=MAX_MEDIATED_TOOL_ARGUMENT_BYTES
            )
    if (
        "minLength" in normalized
        and "maxLength" in normalized
        and normalized["minLength"] > normalized["maxLength"]
    ):
        raise ValueError("tool property minLength exceeds maxLength")
    for field in ("minimum", "maximum"):
        if field in normalized:
            number = normalized[field]
            if (
                isinstance(number, bool)
                or not isinstance(number, (int, float))
                or not math.isfinite(number)
            ):
                raise ValueError(f"tool property {field} must be finite")
    if (
        "minimum" in normalized
        and "maximum" in normalized
        and normalized["minimum"] > normalized["maximum"]
    ):
        raise ValueError("tool property minimum exceeds maximum")
    if property_type == "array":
        if "uniqueItems" in normalized and type(normalized["uniqueItems"]) is not bool:
            raise ValueError("tool array uniqueItems must be boolean")
        if "items" not in normalized or "maxItems" not in normalized:
            raise ValueError("tool array schema requires items and maxItems")
        normalized["items"] = _validate_property_schema(
            name,
            normalized["items"],
            depth=depth + 1,
        )
        normalized["maxItems"] = _bounded_item_count(normalized["maxItems"], "maxItems")
        if "minItems" in normalized:
            normalized["minItems"] = _bounded_item_count(
                normalized["minItems"], "minItems"
            )
        if normalized.get("minItems", 0) > normalized["maxItems"]:
            raise ValueError("tool array minItems exceeds maxItems")
    if property_type == "object":
        if "maxProperties" in normalized:
            normalized["maxProperties"] = _positive(normalized["maxProperties"],
                "maxProperties", maximum=MAX_MEDIATED_TOOL_PROPERTIES)
        additional = normalized.get("additionalProperties")
        if isinstance(additional, Mapping):
            # Bounded homogeneous maps, not unrestricted JSON or mixed schemas.
            if ("maxProperties" not in normalized
                    or normalized.get("properties", {}) != {}
                    or normalized.get("required", []) != []):
                raise ValueError("tool map schema requires maxProperties and no fixed properties")
            normalized["additionalProperties"] = _validate_property_schema(
                name, additional, depth=depth + 1)
            return normalized
        if additional is True:
            # An explicit bounded JSON object is used by the versioned generic
            # application envelope. Unbounded objects remain unsupported.
            # Source212: only as a direct argument (the envelope's payload), never inside a map or nested object.
            if (depth != 1 or "maxProperties" not in normalized or normalized.get("properties", {}) != {}
                    or bool(normalized.get("required", []))):
                raise ValueError("open tool objects require a bound and no fixed properties, and only as a direct "
                                 "argument")
            normalized["properties"] = {}
            normalized["required"] = []
            return normalized
        if normalized.get("additionalProperties") is not False:
            raise ValueError("tool object schema must be closed")
        properties = normalized.get("properties")
        required = normalized.get("required")
        if (
            not isinstance(properties, Mapping)
            or len(properties) > MAX_MEDIATED_TOOL_PROPERTIES
        ):
            raise ValueError("tool object properties must be a bounded object")
        normalized_properties = {
            child_name: _validate_property_schema(
                child_name,
                child_schema,
                depth=depth + 1,
            )
            for child_name, child_schema in sorted(properties.items())
        }
        normalized["properties"] = normalized_properties
        normalized["required"] = _validate_required_properties(
            required,
            normalized_properties,
            field="tool object required",
        )
    return normalized


def _validate_argument_schema(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError("argument_schema must be an object")
    normalized = dict(value)
    expected = {"additionalProperties", "properties", "required", "type"}
    if set(normalized) != expected:
        raise ValueError("argument_schema has incorrect fields")
    if (
        normalized["type"] != "object"
        or normalized["additionalProperties"] is not False
    ):
        raise ValueError("argument_schema must be a closed object")
    properties = normalized["properties"]
    if (
        not isinstance(properties, Mapping)
        or len(properties) > MAX_MEDIATED_TOOL_PROPERTIES
    ):
        raise ValueError("argument_schema properties must be a bounded object")
    normalized_properties = {
        name: _validate_property_schema(name, schema)
        for name, schema in sorted(properties.items())
    }
    normalized_required = _validate_required_properties(
        normalized["required"],
        normalized_properties,
        field="argument_schema required",
    )
    result = {
        "type": "object",
        "additionalProperties": False,
        "properties": normalized_properties,
        "required": normalized_required,
    }
    encoded = _canonical_json(result, name="argument schema")
    if len(encoded) > MAX_MEDIATED_TOOL_ARGUMENT_BYTES:
        raise ValueError("argument_schema exceeds its byte limit")
    return result


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "array":
        return isinstance(value, (tuple, list))
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "object":
        return isinstance(value, Mapping)
    return isinstance(value, str)


class ArgumentTypeError(ValueError):
    """Source248: a tool argument of the wrong JSON type, with the expected and received types as typed facts."""

    def __init__(self, name: str, expected: str, received: str) -> None:
        super().__init__(f"tool argument {name!r} must be {expected}, not {received}")
        self.argument_type = {"argument": name[:128], "expected": expected, "received": received}


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    for kind in ("boolean", "integer", "number", "object", "array", "string"):
        if _matches_type(value, kind):
            return kind
    return "other"


def _validate_property_value(name: str, value: Any, schema: Mapping[str, Any]) -> None:
    expected = str(schema["type"])
    if not _matches_type(value, expected):
        raise ArgumentTypeError(name, expected, _json_type(value))
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"tool argument {name!r} must be finite")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"tool argument {name!r} is outside its enum")
    if expected == "array":
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise ValueError(f"tool argument {name!r} has too few items")
        if len(value) > schema["maxItems"]:
            raise ValueError(f"tool argument {name!r} has too many items")
        for index, item in enumerate(value):
            _validate_property_value(f"{name}[{index}]", item, schema["items"])
        # Items share one validated schema, so equality also handles JSON's
        # numeric equivalence (1 and 1.0). Arrays are bounded to 64 items.
        if schema.get("uniqueItems") and any(item in value[:index] for index, item in enumerate(value)):
            raise ValueError(f"tool argument {name!r} has duplicate items")
        return
    if expected == "object":
        if "maxProperties" in schema and len(value) > schema["maxProperties"]:
            raise ValueError(f"tool argument {name!r} has too many properties")
        if schema["additionalProperties"] is True:
            # Validate JSON values iteratively, including nested strings/maps.
            # The outer exact tool contract still enforces the 64 KiB limit.
            pending = [(value, 0)]
            visited = 0
            while pending:
                item, depth = pending.pop()
                visited += 1
                if depth > 32 or visited > 8192:
                    raise ValueError("application request JSON exceeds its nesting or item bound")
                if isinstance(item, Mapping):
                    if any(not isinstance(key, str) for key in item):
                        raise ValueError("application request JSON keys must be strings")
                    pending.extend((child, depth + 1) for child in item.values())
                elif isinstance(item, (tuple, list)):
                    pending.extend((child, depth + 1) for child in item)
                elif item is not None and not isinstance(item, (str, bool, int, float)):
                    raise ValueError("application request must contain finite JSON values")
                elif isinstance(item, float) and not math.isfinite(item):
                    raise ValueError("application request must contain finite JSON values")
            return
        if isinstance(schema["additionalProperties"], Mapping):
            for child_name, item in value.items():
                _validate_property_value(f"{name}.{child_name}", item, schema["additionalProperties"])
            return
        properties = schema["properties"]
        unexpected = sorted(set(value) - set(properties))
        if unexpected:
            raise ValueError(
                f"tool argument {name!r} has unexpected fields: {unexpected}"
            )
        missing = sorted(set(schema["required"]) - set(value))
        if missing:
            raise ValueError(f"tool argument {name!r} is missing fields: {missing}")
        for child_name, item in value.items():
            _validate_property_value(
                f"{name}.{child_name}",
                item,
                properties[child_name],
            )
        return
    if expected == "string":
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise ValueError(f"tool argument {name!r} is too short")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise ValueError(f"tool argument {name!r} is too long")
    if expected in {"integer", "number"}:
        if "minimum" in schema and value < schema["minimum"]:
            raise ValueError(f"tool argument {name!r} is below its minimum")
        if "maximum" in schema and value > schema["maximum"]:
            raise ValueError(f"tool argument {name!r} exceeds its maximum")


@dataclass(frozen=True)
class MediatedToolDefinition:
    """One immutable explicit tool definition; handlers are registered separately."""

    tool_id: str
    version: str
    description: str
    category: str
    effect: str
    required_authorities: tuple[str, ...]
    required_skill_ids: tuple[str, ...]
    argument_schema: Mapping[str, Any]
    approval_required: bool
    max_result_bytes: int = MAX_MEDIATED_TOOL_RESULT_BYTES
    schema_version: str = MEDIATED_TOOL_SCHEMA_VERSION
    implementation_sha256: str | None = None

    def __post_init__(self) -> None:
        if self.schema_version != MEDIATED_TOOL_SCHEMA_VERSION:
            raise ValueError("tool definition schema_version is unsupported")
        if self.implementation_sha256 is not None:
            object.__setattr__(
                self,
                "implementation_sha256",
                _hash(self.implementation_sha256, "implementation_sha256"),
            )
        object.__setattr__(self, "tool_id", _identifier(self.tool_id, "tool_id"))
        object.__setattr__(self, "version", _version(self.version))
        object.__setattr__(
            self, "description", _bounded_text(self.description, "tool description")
        )
        object.__setattr__(self, "category", _identifier(self.category, "category"))
        if self.effect not in TOOL_EFFECTS:
            raise ValueError("tool effect is unsupported")
        object.__setattr__(
            self,
            "required_authorities",
            _identifiers(self.required_authorities, "required_authorities"),
        )
        object.__setattr__(
            self,
            "required_skill_ids",
            _identifiers(self.required_skill_ids, "required_skill_ids"),
        )
        if not self.required_authorities:
            raise ValueError("tool definition requires an authority ceiling")
        schema = _validate_argument_schema(self.argument_schema)
        object.__setattr__(self, "argument_schema", _freeze_json(schema))
        if not isinstance(self.approval_required, bool):
            raise TypeError("approval_required must be boolean")
        if self.effect == "coordination" and (
                self.tool_id not in COORDINATION_TOOL_IDS
                or self.category != "application.service"
                or not (
                    "application.service.invoke" in self.required_authorities
                    or ((self.version == "1.1.0" or (self.version in {"1.2.0", "1.3.0", "1.4.0", "1.5.0"}
                            and self.tool_id == "application.orchestrators.create_workflow")
                        or (self.version == "1.2.0" and self.tool_id in {
                            "application.orchestrators.create", "application.orchestrators.create_operation"}))
                        and set(self.required_authorities) == {
                        "application.service.read", "orchestration.coordinate", "tool.invoke",
                    })
                )):
            raise ValueError("coordination is restricted to owned orchestration tools")
        if self.effect not in {"read_only", "coordination"} and not self.approval_required:
            raise ValueError("effectful tools must require exact approval")
        object.__setattr__(
            self,
            "max_result_bytes",
            _positive(
                self.max_result_bytes,
                "max_result_bytes",
                maximum=MAX_MEDIATED_TOOL_RESULT_BYTES,
            ),
        )

    def as_dict(self) -> dict[str, Any]:
        result = {
            "schema_version": self.schema_version,
            "tool_id": self.tool_id,
            "version": self.version,
            "description": self.description,
            "category": self.category,
            "effect": self.effect,
            "required_authorities": list(self.required_authorities),
            "required_skill_ids": list(self.required_skill_ids),
            "argument_schema": _clone_json(self.argument_schema),
            "approval_required": self.approval_required,
            "max_result_bytes": self.max_result_bytes,
        }
        if self.implementation_sha256 is not None:
            result["implementation_sha256"] = self.implementation_sha256
        return result

    @property
    def definition_sha256(self) -> str:
        return _sha256(_canonical_json(self.as_dict(), name="tool definition"))

    def summary(self) -> dict[str, Any]:
        result = {
            "tool_id": self.tool_id,
            "version": self.version,
            "description": self.description,
            "category": self.category,
            "effect": self.effect,
            "approval_required": self.approval_required,
            "definition_sha256": self.definition_sha256,
        }
        if self.implementation_sha256 is not None:
            result["implementation_sha256"] = self.implementation_sha256
        return result

    def validate_arguments(self, value: Any) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise TypeError("tool arguments must be an object")
        normalized = dict(value)
        encoded = _canonical_json(normalized, name="tool arguments")
        if len(encoded) > MAX_MEDIATED_TOOL_ARGUMENT_BYTES:
            raise ValueError("tool arguments exceed their byte limit")
        properties = self.argument_schema["properties"]
        unexpected = sorted(set(normalized) - set(properties))
        missing = sorted(set(self.argument_schema["required"]) - set(normalized))
        if unexpected:
            hint = f"; missing required fields: {missing}" if missing else ""
            raise ValueError(f"tool arguments have unexpected fields: {unexpected}{hint}")
        if missing:
            raise ValueError(f"tool arguments are missing fields: {missing}")
        for name, item in normalized.items():
            _validate_property_value(name, item, properties[name])
        return normalized


@dataclass(frozen=True)
class MediatedToolInvocation:
    """Exact tool call bound to routing, operation workload, and H2 fence."""

    invocation_id: str
    operation_id: str
    workload_id: str
    workload_attempt: int
    tool_id: str
    tool_version: str
    arguments: Mapping[str, Any]
    routing_receipt_sha256: str
    role_id: str
    selected_skill_ids: tuple[str, ...]
    lease_id: str
    fencing_token: int
    created_at_ns: int
    schema_version: str = MEDIATED_TOOL_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != MEDIATED_TOOL_SCHEMA_VERSION:
            raise ValueError("tool invocation schema_version is unsupported")
        object.__setattr__(
            self, "invocation_id", _opaque_id(self.invocation_id, "invocation_id")
        )
        object.__setattr__(
            self, "operation_id", _opaque_id(self.operation_id, "operation_id")
        )
        object.__setattr__(
            self, "workload_id", _opaque_id(self.workload_id, "workload_id")
        )
        object.__setattr__(
            self,
            "workload_attempt",
            _positive(self.workload_attempt, "workload_attempt"),
        )
        object.__setattr__(self, "tool_id", _identifier(self.tool_id, "tool_id"))
        object.__setattr__(self, "tool_version", _version(self.tool_version))
        if not isinstance(self.arguments, Mapping):
            raise TypeError("tool arguments must be an object")
        normalized = dict(self.arguments)
        argument_bytes = _canonical_json(normalized, name="tool arguments")
        if len(argument_bytes) > MAX_MEDIATED_TOOL_ARGUMENT_BYTES:
            raise ValueError("tool arguments exceed their byte limit")
        object.__setattr__(self, "arguments", _freeze_json(normalized))
        object.__setattr__(
            self,
            "routing_receipt_sha256",
            _hash(self.routing_receipt_sha256, "routing_receipt_sha256"),
        )
        object.__setattr__(self, "role_id", _identifier(self.role_id, "role_id"))
        object.__setattr__(
            self,
            "selected_skill_ids",
            _identifiers(self.selected_skill_ids, "selected_skill_ids"),
        )
        object.__setattr__(self, "lease_id", _opaque_id(self.lease_id, "lease_id"))
        object.__setattr__(
            self, "fencing_token", _positive(self.fencing_token, "fencing_token")
        )
        object.__setattr__(
            self, "created_at_ns", _positive(self.created_at_ns, "created_at_ns")
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "invocation_id": self.invocation_id,
            "operation_id": self.operation_id,
            "workload_id": self.workload_id,
            "workload_attempt": self.workload_attempt,
            "tool_id": self.tool_id,
            "tool_version": self.tool_version,
            "arguments": _clone_json(self.arguments),
            "routing_receipt_sha256": self.routing_receipt_sha256,
            "role_id": self.role_id,
            "selected_skill_ids": list(self.selected_skill_ids),
            "lease_id": self.lease_id,
            "fencing_token": self.fencing_token,
            "created_at_ns": self.created_at_ns,
        }

    @property
    def invocation_sha256(self) -> str:
        return _sha256(_canonical_json(self.as_dict(), name="tool invocation"))

    @classmethod
    def from_dict(cls, value: Any) -> "MediatedToolInvocation":
        if not isinstance(value, Mapping):
            raise TypeError("tool invocation must be an object")
        fields = dict(value)
        expected = set(cls.__dataclass_fields__)
        if set(fields) != expected:
            raise ValueError("tool invocation has incorrect fields")
        selected = fields["selected_skill_ids"]
        if not isinstance(selected, (tuple, list)) or any(
            not isinstance(item, str) for item in selected
        ):
            raise TypeError("selected_skill_ids must be an array of strings")
        fields["selected_skill_ids"] = tuple(selected)
        return cls(**fields)


def freeze_task_grant_reference(value):
    """Validate and freeze host-only provenance, never an authority by itself."""
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) != {"stream_id", "event_id", "event_hash"}:
        raise ValueError("task grant must reference an exact canonical event")
    reference = dict(value)
    for key in ("stream_id", "event_id"):
        reference[key] = _opaque_id(reference[key], key)
    reference["event_hash"] = _hash(reference["event_hash"], "event_hash")
    return MappingProxyType(reference)


@dataclass(frozen=True)
class MediatedToolApproval:
    """Durable operator approval bound to one exact invocation hash."""

    approval_id: str
    invocation_sha256: str
    approved_by: str
    granted_at_ns: int
    expires_at_ns: int
    schema_version: str = MEDIATED_TOOL_SCHEMA_VERSION
    task_grant: Mapping[str, str] | None = None
    expected_plan_hash: str | None = None
    local_ui_approved: bool = False

    def __post_init__(self) -> None:
        if self.schema_version != MEDIATED_TOOL_SCHEMA_VERSION:
            raise ValueError("tool approval schema_version is unsupported")
        object.__setattr__(
            self, "approval_id", _opaque_id(self.approval_id, "approval_id")
        )
        object.__setattr__(
            self,
            "invocation_sha256",
            _hash(self.invocation_sha256, "invocation_sha256"),
        )
        object.__setattr__(
            self, "approved_by", _opaque_id(self.approved_by, "approved_by")
        )
        object.__setattr__(
            self, "granted_at_ns", _positive(self.granted_at_ns, "granted_at_ns")
        )
        object.__setattr__(
            self, "expires_at_ns", _positive(self.expires_at_ns, "expires_at_ns")
        )
        if not self.granted_at_ns < self.expires_at_ns:
            raise ValueError("tool approval expiry must follow grant time")
        if self.expires_at_ns - self.granted_at_ns > MAX_MEDIATED_TOOL_APPROVAL_NS:
            raise ValueError("tool approval lifetime exceeds its supported limit")
        object.__setattr__(self, "task_grant", freeze_task_grant_reference(self.task_grant))
        if self.expected_plan_hash is not None:
            if self.task_grant is not None:
                raise ValueError("Only an operator approval can bind a reviewed plan")
            object.__setattr__(self, "expected_plan_hash", _hash(self.expected_plan_hash, "expected_plan_hash"))
        if type(self.local_ui_approved) is not bool or (self.local_ui_approved and self.task_grant is not None):
            raise ValueError("Local UI approval must come from the operator")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "approval_id": self.approval_id,
            "invocation_sha256": self.invocation_sha256,
            "approved_by": self.approved_by,
            "granted_at_ns": self.granted_at_ns,
            "expires_at_ns": self.expires_at_ns,
            **({} if self.task_grant is None else {'task_grant': dict(self.task_grant)}),
            **({} if self.expected_plan_hash is None else {"expected_plan_hash": self.expected_plan_hash}),
            **({"local_ui_approved": True} if self.local_ui_approved else {}),
        }


@dataclass(frozen=True)
class MediatedToolReceipt:
    """Terminal server-observed tool receipt reconstructed from canonical events."""

    invocation_sha256: str
    definition_sha256: str
    catalog_sha256: str
    routing_receipt_sha256: str
    decision: str
    approval_id: str | None
    status: str
    operation_id: str
    workload_id: str
    workload_attempt: int
    lease_id: str
    fencing_token: int
    result_artifact: ImmutableHarnessArtifact | None
    error_code: str | None
    started_at_ns: int
    completed_at_ns: int
    prepared_event_hash: str | None
    terminal_event_hash: str
    replayed: bool = False
    schema_version: str = MEDIATED_TOOL_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != MEDIATED_TOOL_SCHEMA_VERSION:
            raise ValueError("tool receipt schema_version is unsupported")
        for field in (
            "invocation_sha256",
            "definition_sha256",
            "catalog_sha256",
            "routing_receipt_sha256",
            "terminal_event_hash",
        ):
            object.__setattr__(self, field, _hash(getattr(self, field), field))
        if self.decision not in TOOL_PERMISSION_DECISIONS:
            raise ValueError("terminal tool receipt decision is unsupported")
        if self.decision == "deny":
            if (self.prepared_event_hash is not None or self.status != "failed"
                    or self.error_code not in {"invalid_arguments", "action_limit_reached", READ_ONLY_REFUSAL_CODE, *APPROVAL_LAPSE_CODES}):
                raise ValueError("rejected input cannot have execution evidence")
        else:
            _hash(self.prepared_event_hash, "prepared_event_hash")
        if self.approval_id is not None:
            object.__setattr__(
                self, "approval_id", _opaque_id(self.approval_id, "approval_id")
            )
        if (self.decision == "require_approval") != (self.approval_id is not None):
            raise ValueError("tool receipt approval does not match decision")
        if self.status not in TOOL_RECEIPT_STATUSES:
            raise ValueError("tool receipt status is unsupported")
        object.__setattr__(
            self, "operation_id", _opaque_id(self.operation_id, "operation_id")
        )
        object.__setattr__(
            self, "workload_id", _opaque_id(self.workload_id, "workload_id")
        )
        object.__setattr__(
            self,
            "workload_attempt",
            _positive(self.workload_attempt, "workload_attempt"),
        )
        object.__setattr__(self, "lease_id", _opaque_id(self.lease_id, "lease_id"))
        object.__setattr__(
            self, "fencing_token", _positive(self.fencing_token, "fencing_token")
        )
        if self.result_artifact is not None and not isinstance(
            self.result_artifact, ImmutableHarnessArtifact
        ):
            object.__setattr__(
                self,
                "result_artifact",
                ImmutableHarnessArtifact(**dict(self.result_artifact)),
            )
        if (self.status == "succeeded") != (self.result_artifact is not None):
            raise ValueError(
                "only a succeeded tool receipt may carry a result artifact"
            )
        if self.error_code is not None:
            object.__setattr__(
                self, "error_code", _identifier(self.error_code, "error_code")
            )
        if self.status == "succeeded" and self.error_code is not None:
            raise ValueError("succeeded tool receipt cannot carry an error")
        if self.status != "succeeded" and self.error_code is None:
            raise ValueError("non-success tool receipt requires an error code")
        object.__setattr__(
            self, "started_at_ns", _positive(self.started_at_ns, "started_at_ns")
        )
        object.__setattr__(
            self, "completed_at_ns", _positive(self.completed_at_ns, "completed_at_ns")
        )
        if self.completed_at_ns < self.started_at_ns:
            raise ValueError("tool receipt completion precedes start")
        if not isinstance(self.replayed, bool):
            raise TypeError("replayed must be boolean")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "invocation_sha256": self.invocation_sha256,
            "definition_sha256": self.definition_sha256,
            "catalog_sha256": self.catalog_sha256,
            "routing_receipt_sha256": self.routing_receipt_sha256,
            "decision": self.decision,
            "approval_id": self.approval_id,
            "status": self.status,
            "operation_id": self.operation_id,
            "workload_id": self.workload_id,
            "workload_attempt": self.workload_attempt,
            "lease_id": self.lease_id,
            "fencing_token": self.fencing_token,
            "result_artifact": (
                None if self.result_artifact is None else self.result_artifact.as_dict()
            ),
            "error_code": self.error_code,
            "started_at_ns": self.started_at_ns,
            "completed_at_ns": self.completed_at_ns,
            "prepared_event_hash": self.prepared_event_hash,
            "terminal_event_hash": self.terminal_event_hash,
            "replayed": self.replayed,
        }


@dataclass(frozen=True)
class MediatedToolExecutionOutcome:
    receipt: MediatedToolReceipt
    result: Mapping[str, Any]
    result_overflow: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.receipt, MediatedToolReceipt):
            raise TypeError("receipt must be a MediatedToolReceipt")
        if self.receipt.status != "succeeded":
            raise ValueError("execution outcome requires a succeeded receipt")
        if not isinstance(self.result, Mapping):
            raise TypeError("tool result must be an object")
        object.__setattr__(self, "result", _freeze_json(dict(self.result)))
        if self.result_overflow is not None:
            object.__setattr__(self, "result_overflow", _freeze_json(dict(self.result_overflow)))


@dataclass(frozen=True)
class MediatedToolContext:
    workspace_root: Path
    operation_id: str
    workload_id: str
    invocation_id: str
    lease_id: str
    fencing_token: int
    started_at_ns: int
    cancellation: CancellationSignal | None = None
    routing_binding: HarnessRoutingBinding | None = None
    # Host-only callback for task-budget admission; never a model argument.
    admit_workspace_run: Callable[[], None] | None = None
    # Copied only from the mediator's validated persisted approval, never arguments.
    task_grant: Mapping[str, str] | None = None
    # Source206: the executor's host-only step runner for start_change; never from arguments.
    start_change: Any = None
    # ctxfit1 F5: host-only. The bytes the next model turn leaves on this route's per-sequence window, set by the
    # mediated model runner for a discovery page; never from arguments. None: today's fixed bound.
    result_page_bytes: int | None = None
    # Host approval of a scoped settings save, rechecked against its originating message before execution.
    permission_save_approver: str | None = None
    permission_message_live: Callable[[bool], bool] | None = None
    expected_plan_hash: str | None = None
    local_ui_approved: bool = False

    def __post_init__(self):
        object.__setattr__(self, "task_grant", freeze_task_grant_reference(self.task_grant))


class MediatedToolHandler(Protocol):
    def __call__(
        self,
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...


__all__ = [
    "MAX_MEDIATED_TOOL_APPROVAL_NS",
    "MAX_MEDIATED_TOOL_ARGUMENT_BYTES",
    "MAX_MEDIATED_TOOL_DEFINITIONS",
    "MAX_MEDIATED_TOOL_FILE_BYTES",
    "MAX_MEDIATED_TOOL_PROPERTIES",
    "MAX_MEDIATED_TOOL_RESULT_BYTES",
    "MEDIATED_TOOL_SCHEMA_VERSION",
    "TOOL_EFFECTS",
    "TOOL_PERMISSION_DECISIONS",
    "TOOL_RECEIPT_STATUSES",
    "APPROVAL_LAPSE_CODES",
    "APPROVAL_LAPSE_REASONS",
    "MediatedToolApproval",
    "MediatedToolApprovalLapsed",
    "MediatedToolApprovalRequired",
    "MediatedToolContext",
    "MediatedToolDefinition",
    "MediatedToolError",
    "MediatedToolExecutionError",
    "MediatedToolExecutionOutcome",
    "MediatedToolGrantRefused",
    "MediatedToolHandler",
    "MediatedToolIndeterminate",
    "MediatedToolInvocation",
    "MediatedToolActionLimitReached",
    "MediatedToolInvalidArguments",
    "MediatedToolPermissionDenied",
    "MediatedToolReceipt",
]
