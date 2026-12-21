"""Deterministic durable receipt authority.

This module stores receipt observations as immutable records and admits only
deterministic, validated entries.  No subprocess execution, cryptographic
verification, trust flags, or secondary receipt-fact stores are introduced.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .contract_spine import ReceiptIdentity, validate_receipt_identity

RECEIPT_AUTHORITY_SCHEMA_VERSION = 1
RECORD_FIELDS = (
    "schema_version",
    "receipt",
    "command",
    "exit_code",
    "watched_paths",
    "owned_paths",
)
REQUIRED_RECORD_FIELDS = ("receipt", "command", "exit_code", "watched_paths")

RECEIPT_LOOKUP_MISSING = "missing"
RECEIPT_LOOKUP_FAILED = "failed"
RECEIPT_LOOKUP_SUCCESS = "success"


@dataclass(frozen=True)
class ReceiptAuthorityRecord:
    """Canonical immutable verification record for one receipt identity."""

    schema_version: int = RECEIPT_AUTHORITY_SCHEMA_VERSION
    receipt: ReceiptIdentity | None = None
    command: str | None = None
    exit_code: int | None = None
    watched_paths: tuple[str, ...] = ()
    owned_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version == RECEIPT_AUTHORITY_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))
        issues = validate_receipt_authority_record(self)
        if issues:
            raise ValueError("; ".join(issues))

        object.__setattr__(
            self,
            "watched_paths",
            _canonical_paths(self.watched_paths, field="watched_paths", require_nonempty=True),
        )
        object.__setattr__(
            self,
            "owned_paths",
            _canonical_paths(self.owned_paths, field="owned_paths"),
        )
        object.__setattr__(self, "command", self.command)
        object.__setattr__(self, "receipt", self.receipt)
        object.__setattr__(self, "exit_code", self.exit_code)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "receipt": self.receipt.as_dict(),
            "command": self.command,
            "exit_code": self.exit_code,
            "watched_paths": list(self.watched_paths),
            "owned_paths": list(self.owned_paths),
        }

    def to_dict(self) -> dict[str, Any]:
        return self.as_dict()

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any] | "ReceiptAuthorityRecord"
    ) -> "ReceiptAuthorityRecord":
        if isinstance(value, ReceiptAuthorityRecord):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("record must be a ReceiptAuthorityRecord or mapping")

        issues = validate_receipt_authority_record(value)
        if issues:
            raise ValueError("; ".join(issues))

        receipt_value = value["receipt"]
        if isinstance(receipt_value, ReceiptIdentity):
            receipt = receipt_value
        else:
            receipt = ReceiptIdentity(**dict(receipt_value))

        return cls(
            schema_version=value.get("schema_version", RECEIPT_AUTHORITY_SCHEMA_VERSION),
            receipt=receipt,
            command=value["command"],
            exit_code=value["exit_code"],
            watched_paths=tuple(value.get("watched_paths", ())),
            owned_paths=tuple(value.get("owned_paths", ())),
        )

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> "ReceiptAuthorityRecord":
        if isinstance(data, bytes):
            try:
                decoded = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"receipt record JSON: invalid UTF-8: {exc}") from exc
        elif isinstance(data, str):
            decoded = data
        else:
            raise TypeError("receipt record JSON must be bytes or text")

        try:
            payload = json.loads(decoded)
        except json.JSONDecodeError as exc:
            raise ValueError(f"receipt record JSON: invalid JSON: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise ValueError("receipt record JSON must be an object")

        return cls.from_dict(payload)


@dataclass(frozen=True)
class ReceiptAuthorityState:
    """Immutable collection of receipt records."""

    records: tuple[ReceiptAuthorityRecord, ...] = ()
    schema_version: int = RECEIPT_AUTHORITY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version == RECEIPT_AUTHORITY_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))
        if not isinstance(self.records, tuple):
            raise TypeError("records: must be a tuple")
        object.__setattr__(self, "records", _canonical_records(self.records))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "records": [record.to_dict() for record in self.records],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | "ReceiptAuthorityState") -> "ReceiptAuthorityState":
        if isinstance(value, ReceiptAuthorityState):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("state must be a ReceiptAuthorityState or mapping")
        records = tuple(
            ReceiptAuthorityRecord.from_dict(item)
            for item in value.get("records", ())
        )
        return cls(records=records, schema_version=value.get("schema_version", RECEIPT_AUTHORITY_SCHEMA_VERSION))

    def to_json(self) -> bytes:
        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> "ReceiptAuthorityState":
        if isinstance(data, bytes):
            try:
                decoded = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"receipt authority JSON: invalid UTF-8: {exc}") from exc
        elif isinstance(data, str):
            decoded = data
        else:
            raise TypeError("receipt authority JSON must be bytes or text")

        try:
            payload = json.loads(decoded)
        except json.JSONDecodeError as exc:
            raise ValueError(f"receipt authority JSON: invalid JSON: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise ValueError("receipt authority JSON must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class ReceiptAuthorityRejection:
    """Structured rejection for non-admissible receipts."""

    state: ReceiptAuthorityState
    issues: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "state": self.state.to_dict(),
            "issues": list(self.issues),
        }


def validate_receipt_authority_record(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a record."""

    fields, issues = _record_fields(value)
    if fields is None:
        return issues

    return (
        issues
        + _validate_receipt(fields["receipt"])
        + _validate_command(fields["command"])
        + _validate_exit_code(fields["exit_code"])
        + _validate_path_list(
            "watched_paths", fields["watched_paths"], require_nonempty=True
        )
        + _validate_path_list("owned_paths", fields["owned_paths"])
        + _validate_ownership(fields["watched_paths"], fields["owned_paths"])
        + _validate_schema_version(fields["schema_version"])
    )


def validate_receipt_authority_state(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a packed state payload."""
    if not isinstance(value, Mapping):
        return ("state must be a mapping",)
    if any(not isinstance(name, str) for name in value):
        return ("state field names must be strings",)

    if "records" not in value:
        return ()

    records = value["records"]
    if not isinstance(records, Sequence) or isinstance(records, (str, bytes, bytearray, dict)):
        return ("records: must be a sequence",)

    issues = tuple(
        issue
        for record in records
        for issue in validate_receipt_authority_record(record)
    )
    if not issues:
        # canonical state should reject duplicate identities; this keeps deterministic checks
        # visible for callers that validate before state construction.
        normalized = [ReceiptAuthorityRecord.from_dict(record) for record in records]
        seen: set[tuple[Any, ...]] = set()
        for item in normalized:
            key = _receipt_key(item.receipt)
            if key in seen:
                return ("records: duplicate receipt identity",)
            seen.add(key)
    return issues


def admit_receipt(
    state: ReceiptAuthorityState | Mapping[str, Any],
    record: ReceiptAuthorityRecord | Mapping[str, Any],
) -> tuple[ReceiptAuthorityState, None] | tuple[None, ReceiptAuthorityRejection]:
    """Return a new immutable state when a record is admissible, else a rejection."""
    current = _coerce_state(state)
    try:
        next_record = (
            record
            if isinstance(record, ReceiptAuthorityRecord)
            else ReceiptAuthorityRecord.from_dict(record)
        )
    except (TypeError, ValueError) as exc:
        return None, ReceiptAuthorityRejection(state=current, issues=(str(exc),))

    if any(item.receipt == next_record.receipt for item in current.records):
        return None, ReceiptAuthorityRejection(
            state=current,
            issues=(f"receipt_id already exists: {next_record.receipt.receipt_id}",),
        )

    next_records = tuple(
        sorted(
            (current.records + (next_record,)),
            key=lambda item: _receipt_key(item.receipt),
        )
    )
    return ReceiptAuthorityState(
        records=next_records,
        schema_version=current.schema_version,
    ), None


def lookup_receipt(
    state: ReceiptAuthorityState | Mapping[str, Any],
    receipt: ReceiptIdentity | Mapping[str, Any],
) -> str:
    """Return a deterministic outcome for an observed receipt."""
    current = _coerce_state(state)
    target = _coerce_receipt(receipt)
    for record in current.records:
        if record.receipt == target:
            return (
                RECEIPT_LOOKUP_SUCCESS
                if record.exit_code == 0
                else RECEIPT_LOOKUP_FAILED
            )
    return RECEIPT_LOOKUP_MISSING


def _coerce_state(
    value: ReceiptAuthorityState | Mapping[str, Any]
) -> ReceiptAuthorityState:
    if isinstance(value, ReceiptAuthorityState):
        return value
    return ReceiptAuthorityState.from_dict(value)


def _coerce_receipt(value: ReceiptIdentity | Mapping[str, Any]) -> ReceiptIdentity:
    if isinstance(value, ReceiptIdentity):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("receipt must be a ReceiptIdentity or mapping")
    issues = validate_receipt_identity(value)
    if issues:
        raise ValueError("; ".join(issues))
    return ReceiptIdentity(**dict(value))


def _record_fields(
    value: Any,
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, ReceiptAuthorityRecord):
        fields = value.as_dict()
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, ("state: must be a receipt record",)

    if any(not isinstance(name, str) for name in fields):
        return None, ("$: record field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in RECORD_FIELDS
    ) + tuple(
        f"$.{field}: is required"
        for field in REQUIRED_RECORD_FIELDS
        if field not in fields
    )
    if issues:
        return None, issues

    return {
        field: fields.get(field)
        for field in RECORD_FIELDS
        if field in fields or field in ("schema_version", "owned_paths")
    }, ()


def _validate_schema_version(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, bool) or not isinstance(value, int):
        return ("$.schema_version: must be an integer",)
    if value != RECEIPT_AUTHORITY_SCHEMA_VERSION:
        return (f"$.schema_version: unsupported version {value}",)
    return ()


def _validate_receipt(value: Any) -> tuple[str, ...]:
    if isinstance(value, ReceiptIdentity):
        return validate_receipt_identity(value)
    return validate_receipt_identity(value) if isinstance(value, Mapping) else (
        "$.receipt: must be a receipt identity object",
    )


def _validate_command(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and bool(value):
        return ()
    return ("$.command: must be a nonempty string",)


def _validate_exit_code(value: Any) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, int):
        return ("$.exit_code: must be a non-negative integer",)
    if value < 0:
        return ("$.exit_code: must be greater than or equal to 0",)
    return ()


def _validate_path_list(
    field: str, value: Any, *, require_nonempty: bool = False
) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return (f"$.{field}: must be a list of nonempty strings",)
    if require_nonempty and not value:
        return (f"$.{field}: must not be empty",)
    issues = tuple(
        f"$.{field}[{index}]: must be a nonempty string"
        for index, item in enumerate(value)
        if not isinstance(item, str) or not item
    )
    issues += tuple(
        f"$.{field}[{index}]: must be a workspace-relative path without traversal"
        for index, item in enumerate(value)
        if isinstance(item, str)
        and item
        and _normalize_path(item) is None
    )
    if not issues and not value and field == "owned_paths":
        return ("$.owned_paths: must not be empty",)
    return issues

def _validate_ownership(watched_paths: Any, owned_paths: Any) -> tuple[str, ...]:
    if not isinstance(watched_paths, (list, tuple)) or not isinstance(
        owned_paths, (list, tuple)
    ):
        return ()
    scopes = tuple(
        normalized
        for item in owned_paths
        if isinstance(item, str)
        and (normalized := _normalize_path(item)) is not None
    )
    return tuple(
        f"$.watched_paths: path {watched!r} is outside ownership scope"
        for watched in watched_paths
        if isinstance(watched, str)
        and (normalized_watched := _normalize_path(watched)) is not None
        and not any(_path_in_scope(normalized_watched, scope) for scope in scopes)
    )


def _normalize_path(value: str) -> str | None:
    candidate = value.strip().replace("\\", "/")
    if candidate.startswith("/") or (len(candidate) >= 2 and candidate[1] == ":"):
        return None
    parts: list[str] = []
    for part in candidate.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            return None
        parts.append(part)
    return "/".join(parts) if parts else None


def _canonical_paths(
    value: Iterable[str] | tuple[str, ...] | list[str], *, field: str, require_nonempty: bool = False
) -> tuple[str, ...]:
    if value is None:
        if require_nonempty:
            raise TypeError(f"{field} must be an iterable of strings")
        return ()
    if isinstance(value, str):
        normalized = (_normalize_path(value),)
    elif isinstance(value, tuple):
        normalized = tuple(_normalize_path(path) for path in value)
    else:
        if not isinstance(value, list):
            raise TypeError(f"{field} must be an iterable of strings")
        normalized = tuple(_normalize_path(path) for path in value)
    if any(path is None for path in normalized):
        raise TypeError(f"{field}: invalid path")
    return _ordered_unique_paths(normalized)


def _canonical_records(
    records: tuple[ReceiptAuthorityRecord, ...]
) -> tuple[ReceiptAuthorityRecord, ...]:
    if not isinstance(records, tuple):
        raise TypeError("records: must be a tuple")
    normalized = tuple(
        item if isinstance(item, ReceiptAuthorityRecord) else ReceiptAuthorityRecord.from_dict(item)
        for item in records
    )
    ordered = tuple(
        sorted(normalized, key=lambda item: _receipt_key(item.receipt))
    )
    seen: set[tuple[Any, ...]] = set()
    for record in ordered:
        key = _receipt_key(record.receipt)
        if key in seen:
            raise ValueError("records: duplicate receipt identity")
        seen.add(key)
    return ordered


def _receipt_key(receipt: ReceiptIdentity) -> tuple[Any, ...]:
    return (
        receipt.schema_version,
        receipt.service_id,
        receipt.build_id,
        receipt.instance_id,
        receipt.session_id,
        receipt.operation_id,
        receipt.job_id,
        receipt.receipt_id,
    )


def _path_in_scope(watched: str, owned: str) -> bool:
    if watched == owned:
        return True
    prefix = owned if owned.endswith("/") else owned + "/"
    return watched.startswith(prefix)


def _ordered_unique_paths(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(dict.fromkeys(values).keys()))


def to_dict(state: ReceiptAuthorityState | Mapping[str, Any]) -> dict[str, Any]:
    return _coerce_state(state).to_dict()


def from_dict(data: Mapping[str, Any]) -> ReceiptAuthorityState:
    return ReceiptAuthorityState.from_dict(data)


__all__ = [
    "RECEIPT_AUTHORITY_SCHEMA_VERSION",
    "RECEIPT_LOOKUP_FAILED",
    "RECEIPT_LOOKUP_MISSING",
    "RECEIPT_LOOKUP_SUCCESS",
    "ReceiptAuthorityRejection",
    "ReceiptAuthorityRecord",
    "ReceiptAuthorityState",
    "admit_receipt",
    "from_dict",
    "to_dict",
    "lookup_receipt",
    "validate_receipt_authority_record",
    "validate_receipt_authority_state",
]
