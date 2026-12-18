"""Provider-neutral, bounded model tool definitions and calls."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .bounded_json import BoundedJsonError, loads_bounded_json


MAX_MODEL_TOOL_ARGUMENT_BYTES = 64 * 1024
MAX_MODEL_TOOL_CALLS = 32
MAX_MODEL_TOOL_DEFINITIONS = 128
MAX_MODEL_TOOL_DESCRIPTION_CHARS = 4096
MAX_MODEL_TOOL_NAME_CHARS = 64
MAX_MODEL_TOOL_SCHEMA_BYTES = 64 * 1024

_OPAQUE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")
_PROVIDER_TOOL_NAME = re.compile(r"\A[A-Za-z0-9_-]{1,64}\Z")
# Short lowercase words, the shape of a tool name. A token or key has long runs, or one of these prefixes.
_LOGGED_TOOL_NAME = re.compile(
    r"\A(?!(?:sk|gsk|xai|ghp|gho|ghs|pk|rk)[-_])[a-z][a-z0-9]{0,23}(?:[_.-][a-z0-9]{1,24}){0,7}\Z")
_WHOLE_NUMBER = re.compile(r"-?[0-9]{1,15}")
_DECIMAL_NUMBER = re.compile(r"-?[0-9]{1,15}\.[0-9]{1,15}")
_TRUTH = {"true": True, "false": False}


def _canonical_json(value: Any, *, name: str) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be finite JSON") from exc


def _freeze_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _freeze_json(item) for key, item in value.items()}
        )
    if isinstance(value, list):
        return tuple(_freeze_json(item) for item in value)
    return value


def _clone_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("model tool JSON objects must have string keys")
        return {key: _clone_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_clone_json(item) for item in value]
    return value


def _provider_name(value: Any) -> str:
    if not isinstance(value, str) or not _PROVIDER_TOOL_NAME.fullmatch(value):
        raise ValueError(
            "model tool name must contain 1-64 ASCII letters, digits, underscores, or hyphens"
        )
    return value


def _opaque_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _OPAQUE_ID.fullmatch(value):
        raise ValueError(f"{name} must be a bounded opaque identifier")
    return value


def _parameters(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError("model tool parameters must be an object")
    normalized = dict(value)
    expected = {"additionalProperties", "properties", "required", "type"}
    if set(normalized) != expected:
        raise ValueError("model tool parameters have incorrect fields")
    if normalized["type"] != "object" or normalized["additionalProperties"] is not False:
        raise ValueError("model tool parameters must be a closed object")
    if not isinstance(normalized["properties"], Mapping):
        raise TypeError("model tool properties must be an object")
    if len(normalized["properties"]) > 64:
        raise ValueError("model tool properties exceed their item limit")
    required = normalized["required"]
    if not isinstance(required, (tuple, list)) or any(
        not isinstance(item, str) for item in required
    ):
        raise TypeError("model tool required properties must be an array of strings")
    if len(required) > 64 or len(set(required)) != len(required):
        raise ValueError("model tool required properties are invalid")
    if not set(required).issubset(normalized["properties"]):
        raise ValueError("model tool requires an unknown property")
    normalized["properties"] = _clone_json(normalized["properties"])
    normalized["required"] = list(required)
    if len(_canonical_json(normalized, name="model tool parameters")) > MAX_MODEL_TOOL_SCHEMA_BYTES:
        raise ValueError("model tool parameters exceed their byte limit")
    return normalized


def named_tool(name: Any) -> str:
    """The refused name for a saved refusal. A model wrote it, so anything not shaped like a tool name stays out."""
    return f": {name}" if isinstance(name, str) and len(name) <= 64 and _LOGGED_TOOL_NAME.fullmatch(name) else ""


@dataclass(frozen=True)
class ModelToolDefinition:
    """One provider-visible function schema with no execution authority."""

    name: str
    description: str
    parameters: Mapping[str, Any]
    strict: bool | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _provider_name(self.name))
        if (
            not isinstance(self.description, str)
            or not self.description.strip()
            or len(self.description) > MAX_MODEL_TOOL_DESCRIPTION_CHARS
        ):
            raise ValueError("model tool description must be bounded nonempty text")
        object.__setattr__(self, "parameters", _freeze_json(_parameters(self.parameters)))
        if self.strict is not None and type(self.strict) is not bool:
            raise TypeError("model tool strict must be a boolean or None")

    def as_dict(self) -> dict[str, Any]:
        value = {
            "name": self.name,
            "description": self.description,
            "parameters": _clone_json(self.parameters),
        }
        # Absence is preserved for historical request reconstruction.
        if self.strict is not None:
            value["strict"] = self.strict
        return value

    def as_provider_dict(self) -> dict[str, Any]:
        return {"type": "function", "function": self.as_dict()}


def _unwrapped(arguments: Mapping[str, Any], tool: ModelToolDefinition) -> Mapping[str, Any]:
    """A model can send a call's shape as its arguments: {"call_id": ..., "arguments": <the real ones>}, sometimes with the tool's name."""
    if (set(arguments) - {"call_id", "name"} != {"arguments"} or {"arguments", "call_id"} & set(tool.parameters["properties"])
            or arguments.get("name", tool.name) != tool.name):
        return arguments
    inner = arguments["arguments"]
    if isinstance(inner, str):
        try:
            inner = loads_bounded_json(inner.encode("utf-8"), max_bytes=MAX_MODEL_TOOL_ARGUMENT_BYTES)
        except ValueError:
            return arguments
    return inner if isinstance(inner, Mapping) else arguments


def _tidy_object(arguments: Mapping[str, Any], properties: Mapping[str, Any], *, depth: int = 0) -> dict[str, Any]:
    tidied = {}
    for name, value in arguments.items():
        if depth == 0 and name == "arguments" and name not in properties and value in ("{}", {}):
            continue
        if depth == 0 and name == "call_id" and name not in properties and "arguments" not in arguments:
            continue
        prop_schema = properties.get(name) if isinstance(properties, Mapping) else None
        kind = prop_schema.get("type") if isinstance(prop_schema, Mapping) else None
        if isinstance(value, str):
            if kind == "integer" and _WHOLE_NUMBER.fullmatch(value):
                value = int(value)
            elif kind == "number" and _WHOLE_NUMBER.fullmatch(value):
                value = int(value)
            elif kind == "number" and _DECIMAL_NUMBER.fullmatch(value):
                value = float(value)
            elif kind == "boolean" and value in _TRUTH:
                value = _TRUTH[value]
            elif kind == "object" and value.lstrip().startswith("{"):
                # OW1: decode stringified JSON object (e.g. payload="{\"action\":...}")
                try:
                    parsed = loads_bounded_json(
                        value.encode("utf-8"), max_bytes=MAX_MODEL_TOOL_ARGUMENT_BYTES
                    )
                    if isinstance(parsed, Mapping):
                        value = parsed
                except (ValueError, RecursionError):
                    pass
            elif (
                kind == "array"
                and value.lstrip().startswith("[")
                and (
                    name in ("workloads", "changes", "evidence_ids", "depends_on")
                    or (
                        isinstance(prop_schema, Mapping)
                        and isinstance(prop_schema.get("items"), Mapping)
                        and prop_schema["items"].get("type") == "object"
                    )
                )
            ):
                # OW1: decode stringified JSON array for structured object arrays (e.g. workloads="[...]")
                # while leaving arbitrary string arrays like tags="[]" to normal validation.
                try:
                    parsed = loads_bounded_json(
                        value.encode("utf-8"), max_bytes=MAX_MODEL_TOOL_ARGUMENT_BYTES
                    )
                    if isinstance(parsed, list):
                        value = parsed
                except (ValueError, RecursionError):
                    pass
        if (
            depth < 4
            and isinstance(value, Mapping)
            and isinstance(prop_schema, Mapping)
            and isinstance(prop_schema.get("properties"), Mapping)
            and bool(prop_schema.get("properties"))
        ):
            value = _tidy_object(value, prop_schema["properties"], depth=depth + 1)
        elif (
            depth < 4
            and isinstance(value, Mapping)
            and name == "payload"
            and kind == "object"
            and prop_schema.get("additionalProperties") is True
        ):
            # OW1: generic application-service payload objects carry open schemas
            # whose nested fields like workloads/changes/policy are frequently stringified.
            nested = {}
            for sub_key, sub_val in value.items():
                if isinstance(sub_val, str):
                    stripped = sub_val.lstrip()
                    if sub_key in ("workloads", "changes", "depends_on", "evidence_ids", "capability_ids", "project_ids") and stripped.startswith("["):
                        try:
                            parsed = loads_bounded_json(
                                sub_val.encode("utf-8"), max_bytes=MAX_MODEL_TOOL_ARGUMENT_BYTES
                            )
                            if isinstance(parsed, list):
                                sub_val = parsed
                        except (ValueError, RecursionError):
                            pass
                    elif sub_key in ("policy", "options", "conversation", "project_task", "proposal") and stripped.startswith("{"):
                        try:
                            parsed = loads_bounded_json(
                                sub_val.encode("utf-8"), max_bytes=MAX_MODEL_TOOL_ARGUMENT_BYTES
                            )
                            if isinstance(parsed, Mapping):
                                sub_val = parsed
                        except (ValueError, RecursionError):
                            pass
                nested[sub_key] = sub_val
            value = nested
        tidied[name] = value
    return tidied


def tidy_arguments(tool: ModelToolDefinition, arguments: Any) -> Any:
    """Fix the slips models make in a call's shape, before it is saved, approved or run.

    A number, true/false, object, or array sent as JSON text becomes that value, and an empty `arguments` wrapper
    the tool doesn't have is dropped. A call wrapped in its own shape is unwrapped. Only exact matches change:
    anything else still reaches validation and is explained to the model.
    """
    if not isinstance(arguments, Mapping):
        return arguments
    properties = tool.parameters["properties"]
    arguments = _unwrapped(arguments, tool)
    return _tidy_object(arguments, properties, depth=0)


@dataclass(frozen=True)
class ModelToolCall:
    """One normalized provider-requested call; execution is handled elsewhere."""

    call_id: str
    name: str
    arguments: Mapping[str, Any]
    thought_signature: str | None = None

    def __post_init__(self) -> None:
        if self.thought_signature is not None and (not isinstance(self.thought_signature, str)
                or not 0 < len(self.thought_signature.encode('utf-8')) <= 16384
                or any(ord(char) < 32 or ord(char) == 127 for char in self.thought_signature)):
            raise ValueError('tool thought signature must be bounded opaque text')
        object.__setattr__(self, "call_id", _opaque_id(self.call_id, "tool call_id"))
        object.__setattr__(self, "name", _provider_name(self.name))
        if not isinstance(self.arguments, Mapping):
            raise TypeError("model tool arguments must be an object")
        normalized = _clone_json(self.arguments)
        if len(_canonical_json(normalized, name="model tool arguments")) > MAX_MODEL_TOOL_ARGUMENT_BYTES:
            raise ValueError("model tool arguments exceed their byte limit")
        object.__setattr__(self, "arguments", _freeze_json(normalized))

    @classmethod
    def from_provider_parts(
        cls,
        *,
        call_id: Any,
        name: Any,
        arguments_json: Any,
        thought_signature: str | None = None,
    ) -> "ModelToolCall":
        if not isinstance(arguments_json, str):
            raise ValueError("provider tool arguments must be JSON text")
        try:
            arguments = loads_bounded_json(
                arguments_json.encode("utf-8"),
                max_bytes=MAX_MODEL_TOOL_ARGUMENT_BYTES,
            )
        except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("provider tool arguments are invalid JSON") from exc
        if not isinstance(arguments, Mapping):
            raise ValueError("provider tool arguments must decode to an object")
        return cls(call_id, name, arguments, thought_signature)

    def as_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "name": self.name,
            "arguments": _clone_json(self.arguments),
            **({'thought_signature': self.thought_signature} if self.thought_signature is not None else {}),
        }

    def as_provider_dict(self) -> dict[str, Any]:
        arguments = _canonical_json(
            _clone_json(self.arguments),
            name="model tool arguments",
        ).decode("utf-8")
        return {
            "id": self.call_id,
            "type": "function",
            "function": {"name": self.name, "arguments": arguments},
            **({'extra_content': {'google': {'thought_signature': self.thought_signature}}}
               if self.thought_signature is not None else {}),
        }


__all__ = [
    "MAX_MODEL_TOOL_ARGUMENT_BYTES",
    "MAX_MODEL_TOOL_CALLS",
    "MAX_MODEL_TOOL_DEFINITIONS",
    "MAX_MODEL_TOOL_DESCRIPTION_CHARS",
    "MAX_MODEL_TOOL_NAME_CHARS",
    "MAX_MODEL_TOOL_SCHEMA_BYTES",
    "ModelToolCall",
    "ModelToolDefinition",
]
