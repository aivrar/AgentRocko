"""Strict, bounded JSON readers for durable control-plane state."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any


DEFAULT_DURABLE_JSON_MAX_BYTES = 1_048_576


class BoundedJsonError(ValueError):
    """Raised when durable JSON exceeds its bounds or is ambiguous."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BoundedJsonError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _reject_constant(token: str) -> Any:
    raise BoundedJsonError(f"non-standard JSON constant: {token}")


def loads_bounded_json(
    value: bytes | str,
    *,
    max_bytes: int = DEFAULT_DURABLE_JSON_MAX_BYTES,
) -> Any:
    """Decode one JSON value after enforcing bytes and duplicate-key rules."""

    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    if isinstance(value, str):
        encoded = value.encode("utf-8")
        decoded = value
    elif isinstance(value, bytes):
        encoded = value
        decoded = value.decode("utf-8")
    else:
        raise TypeError("durable JSON must be bytes or text")
    if len(encoded) > max_bytes:
        raise BoundedJsonError("durable JSON exceeds max_bytes")
    try:
        return json.loads(
            decoded,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except RecursionError as exc:
        raise BoundedJsonError("durable JSON exceeds decoder recursion limit") from exc


def read_bounded_bytes(
    path: str | Path,
    *,
    max_bytes: int = DEFAULT_DURABLE_JSON_MAX_BYTES,
) -> bytes:
    """Read at most one bounded regular file without following a symlink."""

    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    target = Path(path)
    if not stat.S_ISREG(target.lstat().st_mode):
        raise OSError("durable JSON path is not a regular file")
    with target.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise BoundedJsonError("durable JSON exceeds max_bytes")
    return data


def read_bounded_json(
    path: str | Path,
    *,
    max_bytes: int = DEFAULT_DURABLE_JSON_MAX_BYTES,
) -> Any:
    """Read and strictly decode one bounded regular JSON file."""

    return loads_bounded_json(
        read_bounded_bytes(path, max_bytes=max_bytes),
        max_bytes=max_bytes,
    )


__all__ = [
    "BoundedJsonError",
    "DEFAULT_DURABLE_JSON_MAX_BYTES",
    "loads_bounded_json",
    "read_bounded_bytes",
    "read_bounded_json",
]
