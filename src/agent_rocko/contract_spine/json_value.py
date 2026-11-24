"""Shared validation and immutable projection helpers for JSON values."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any


def validate_json_value(value: Any, path: str = "$") -> tuple[str, ...]:
    """Return deterministic issues for a finite, acyclic JSON value."""

    return _validate(value, path, set())


def _validate(value: Any, path: str, active: set[int]) -> tuple[str, ...]:
    if value is None or isinstance(value, (str, bool, int)):
        return ()
    if isinstance(value, float):
        return () if math.isfinite(value) else (f"{path}: number must be finite",)
    if isinstance(value, Mapping):
        identity = id(value)
        if identity in active:
            return (f"{path}: cyclic values are not allowed",)
        active.add(identity)
        issues: list[str] = []
        for key in sorted(value, key=lambda item: str(item)):
            if not isinstance(key, str):
                issues.append(f"{path}: object keys must be strings")
                continue
            issues.extend(_validate(value[key], f"{path}.{key}", active))
        active.remove(identity)
        return tuple(issues)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        identity = id(value)
        if identity in active:
            return (f"{path}: cyclic values are not allowed",)
        active.add(identity)
        issues = tuple(
            issue
            for index, item in enumerate(value)
            for issue in _validate(item, f"{path}[{index}]", active)
        )
        active.remove(identity)
        return issues
    return (f"{path}: value must be JSON-compatible",)


def freeze_json_value(value: Any) -> Any:
    """Return an immutable, detached projection of a validated JSON value."""

    issues = validate_json_value(value)
    if issues:
        raise ValueError("; ".join(issues))
    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: freeze_json_value(item) for key, item in value.items()}
        )
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return tuple(freeze_json_value(item) for item in value)
    return value


def thaw_json_value(value: Any) -> Any:
    """Return ordinary JSON containers detached from an immutable projection."""

    if isinstance(value, Mapping):
        return {key: thaw_json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_json_value(item) for item in value]
    return value


def encoded_json_size(value: Any) -> int:
    """Return canonical UTF-8 byte size for a validated JSON value."""

    issues = validate_json_value(value)
    if issues:
        raise ValueError("; ".join(issues))
    return len(
        json.dumps(
            thaw_json_value(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )


__all__ = [
    "encoded_json_size",
    "freeze_json_value",
    "thaw_json_value",
    "validate_json_value",
]
