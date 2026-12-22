"""Versioned value object and validator for capability invocation requests."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .identity import validate_instance_identity


CAPABILITY_INVOCATION_SCHEMA_VERSION = 1
_CAPABILITY_INVOCATION_FIELDS = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "capability_id",
    "invocation_id",
    "payload",
)


@dataclass(frozen=True)
class CapabilityInvocation:
    """A deterministic, versioned capability invocation request contract."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    capability_id: str
    invocation_id: str
    payload: dict[str, Any]

    def __post_init__(self) -> None:
        raw_fields = {
            field: getattr(self, field) for field in _CAPABILITY_INVOCATION_FIELDS
        }
        issues = validate_capability_invocation(raw_fields)
        _raise_for_issues(issues)
        if self.schema_version == CAPABILITY_INVOCATION_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))
        # Store payload as recursively immutable structure to block mutation through model view.
        object.__setattr__(self, "payload", _freeze_payload(self.payload))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "service_id": self.service_id,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "capability_id": self.capability_id,
            "invocation_id": self.invocation_id,
            "payload": _clone_payload(self.payload),
        }

    def to_json(self) -> bytes:
        """Return canonical JSON bytes with stable field order and formatting."""
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, data: Any) -> "CapabilityInvocation":
        if isinstance(data, CapabilityInvocation):
            return data
        if not isinstance(data, Mapping):
            raise TypeError("data must be a mapping")
        issues = validate_capability_invocation(data)
        if issues:
            raise ValueError("; ".join(issues))
        payload = dict(data)
        return cls(**payload)

    @classmethod
    def from_json(cls, data: bytes | str) -> "CapabilityInvocation":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_capability_invocation(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: capability invocation request must be a JSON object")
        return cls(**payload)


def validate_capability_invocation(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a capability invocation."""

    fields, issues = _fields(value, _CAPABILITY_INVOCATION_FIELDS)
    if fields is None:
        return issues

    return (
        issues
        + _validate_schema_version(fields["schema_version"])
        + validate_instance_identity(
            {
                "service_id": fields["service_id"],
                "build_id": fields["build_id"],
                "instance_id": fields["instance_id"],
            }
        )
        + _validate_opaque_id(fields["capability_id"], "$.capability_id")
        + _validate_opaque_id(fields["invocation_id"], "$.invocation_id")
        + _validate_payload(fields["payload"])
    )


def _fields(
    value: Any, expected_fields: tuple[str, ...]
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, CapabilityInvocation):
        source = {field: getattr(value, field) for field in expected_fields}
        if "payload" in source:
            # The instance stores a frozen payload (tuples/mapping proxies);
            # validate the JSON-native form it serializes to.
            source["payload"] = _clone_payload(source["payload"])
    elif isinstance(value, Mapping):
        source = value
    else:
        return None, ("$: must be a capability invocation request object",)

    if any(not isinstance(name, str) for name in source):
        return None, ("$: object field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field" for field in sorted(source) if field not in expected_fields
    ) + tuple(
        f"$.{field}: is required" for field in expected_fields if field not in source
    )
    if issues:
        return None, issues
    return {field: source[field] for field in expected_fields}, ()


def _validate_schema_version(value: Any) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ("$.schema_version: must be an integer",)

    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return ("$.schema_version: must be an integer",)
        value = int(value)

    if value != CAPABILITY_INVOCATION_SCHEMA_VERSION:
        return (
            f"$.schema_version: expected {CAPABILITY_INVOCATION_SCHEMA_VERSION}, got {value!r}",
        )
    return ()


def _validate_opaque_id(value: Any, path: str) -> tuple[str, ...]:
    if isinstance(value, str) and bool(value):
        return ()
    return (f"{path}: must be a nonempty string",)


def _validate_payload(value: Any) -> tuple[str, ...]:
    if not isinstance(value, Mapping):
        return ("$.payload: must be an object",)
    return _validate_payload_value(value, "$.payload", set())


def _validate_payload_value(value: Any, path: str, active_ids: set[int]) -> tuple[str, ...]:
    if value is None or type(value) in (str, int, bool):
        return ()

    if type(value) is float:
        if not math.isfinite(value):
            return (f"{path}: must be a finite number",)
        return ()

    if isinstance(value, list):
        identity = id(value)
        if identity in active_ids:
            return (f"{path}: cyclic reference",)
        active_ids.add(identity)
        try:
            issues: tuple[str, ...] = ()
            for index, item in enumerate(value):
                issues += _validate_payload_value(item, f"{path}[{index}]", active_ids)
            return issues
        finally:
            active_ids.remove(identity)

    if isinstance(value, Mapping):
        identity = id(value)
        if identity in active_ids:
            return (f"{path}: cyclic reference",)
        active_ids.add(identity)
        try:
            issues: tuple[str, ...] = ()
            for key in _sorted_mapping_keys(value):
                item_path = f"{path}{_format_mapping_path(key)}"
                if type(key) is not str:
                    issues += (f"{item_path}: key must be a string",)
                issues += _validate_payload_value(value[key], item_path, active_ids)
            return issues
        finally:
            active_ids.remove(identity)

    return (f"{path}: must be a JSON-native value",)


def _freeze_payload(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: _freeze_payload(item) for key, item in value.items()}
        )
    if isinstance(value, list):
        return tuple(_freeze_payload(item) for item in value)
    return value


def _clone_payload(value: Any, building: dict[int, Any] | None = None) -> Any:
    """Copy a payload into plain dicts and lists.

    ``building`` maps each container being copied right now to its copy. A container met again inside itself is a
    cycle: the copy points back at the copy under construction, so the validator reports the cycle at its first
    path instead of the copy recursing without end. A value shared without a cycle is still copied separately.
    """
    if not isinstance(value, (Mapping, tuple, list)):
        return value
    if building is None:
        building = {}
    identity = id(value)
    if identity in building:
        return building[identity]
    copy: Any = {} if isinstance(value, Mapping) else []
    building[identity] = copy
    try:
        if isinstance(value, Mapping):
            for key, item in value.items():
                copy[key] = _clone_payload(item, building)
        else:
            for item in value:
                copy.append(_clone_payload(item, building))
    finally:
        del building[identity]
    return copy


def _sorted_mapping_keys(value: Mapping[Any, Any]) -> tuple[Any, ...]:
    """Return keys in an order that never depends on object repr addresses."""
    return tuple(sorted(value.keys(), key=_format_mapping_sort_key))


def _format_mapping_path(key: Any) -> str:
    if isinstance(key, str):
        if key.isidentifier():
            return f".{key}"
        return f"[{json.dumps(key, ensure_ascii=False)}]"
    rendered = _mapping_key_repr(key)
    if isinstance(key, (bool, int, float)):
        return f"[{rendered}]"
    return f"[{json.dumps(rendered, ensure_ascii=False)}]"


def _format_mapping_sort_key(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, bool):
        return ("bool", str(value))
    if isinstance(value, int):
        return ("int", str(value))
    if isinstance(value, float):
        return ("float", str(value))
    return ("type", type(value).__module__, type(value).__qualname__)


def _mapping_key_repr(value: Any) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return str(value)
    return f"<{type(value).__module__}.{type(value).__qualname__}>"


def _raise_for_issues(issues: tuple[str, ...]) -> None:
    if issues:
        raise ValueError("; ".join(issues))


__all__ = [
    "CAPABILITY_INVOCATION_SCHEMA_VERSION",
    "CapabilityInvocation",
    "validate_capability_invocation",
]
