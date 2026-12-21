"""Deterministic verification authority.

This module is intentionally pure: it admits immutable verification records
and never executes commands.  It validates server-observed verification
evidence -- the exact command text, the exit outcome observed by the server,
the watched paths, the ownership scope those paths must fit inside, and an
existing ``ReceiptIdentity`` that anchors the record -- and canonicalizes an
accepted observation into a frozen, serializable authority state.

Every public entry point is deterministic and side-effect free.  A rejected
observation returns a structured rejection containing a spine ``ErrorIdentity``
plus a deterministic tuple of ``issues``; no state is mutated and no subprocess
is launched.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .contract_spine import (
    ALLOWED_SERVICE_IDS,
    ErrorIdentity,
    OperationIdentity,
    ReceiptIdentity,
    validate_operation_identity,
    validate_receipt_identity,
)
from .receipt_authority import (
    ReceiptAuthorityRecord,
    ReceiptAuthorityState,
    RECEIPT_LOOKUP_FAILED,
    RECEIPT_LOOKUP_MISSING,
    RECEIPT_LOOKUP_SUCCESS,
    lookup_receipt,
)

# ---------------------------------------------------------------------------
# Public literals
# ---------------------------------------------------------------------------

VERIFICATION_SCHEMA_VERSION = 1

_OBSERVATION_RECORD_FIELDS = (
    "schema_version",
    "receipt",
    "command",
    "exit_code",
    "watched_paths",
    "owned_paths",
)
_REQUIRED_OBSERVATION_FIELDS = (
    "receipt",
    "command",
    "watched_paths",
    "owned_paths",
)
_STATE_RECORD_FIELDS = (
    "schema_version",
    "receipt",
)
_REQUIRED_STATE_FIELDS = ("receipt",)

# Deterministic rejection error codes.
_INVALID_OBSERVATION_ERROR = 300
_VALIDATION_ERROR = 301
_OWNERSHIP_ERROR = 302


# ---------------------------------------------------------------------------
# VerificationAuthorityState
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VerificationAuthorityState:
    """Immutable canonical state for one accepted verification record.

    ``receipt`` is the selected, authoritative identity for the accepted
    verification.
    """

    receipt: ReceiptIdentity
    schema_version: int = VERIFICATION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version is None or (not isinstance(self.schema_version, bool) and self.schema_version == VERIFICATION_SCHEMA_VERSION):
            object.__setattr__(self, "schema_version", VERIFICATION_SCHEMA_VERSION)
        issues = validate_verification_state(self)
        if issues:
            raise ValueError("; ".join(issues))

    def as_dict(self) -> dict[str, Any]:
        """Return the canonical dict form of the verification record."""
        return {
            "schema_version": self.schema_version,
            "receipt": self.receipt.as_dict(),
        }

    def to_dict(self) -> dict[str, Any]:
        return self.as_dict()

    def to_json(self) -> bytes:
        """Return canonical, compact UTF-8 JSON bytes."""
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any] | "VerificationAuthorityState"
    ) -> "VerificationAuthorityState":
        """Reconstruct state from its canonical dict form.

        Raises ``TypeError`` for non-mapping input and ``ValueError`` for
        malformed verification records.
        """
        if isinstance(value, VerificationAuthorityState):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("state must be a VerificationAuthorityState or mapping")
        issues = validate_verification_state(value)
        if issues:
            raise ValueError("; ".join(issues))
        receipt_value = value["receipt"]
        receipt = (
            receipt_value
            if isinstance(receipt_value, ReceiptIdentity)
            else ReceiptIdentity(**dict(receipt_value))
        )
        return cls(
            receipt=receipt,
            schema_version=value.get("schema_version", VERIFICATION_SCHEMA_VERSION),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "VerificationAuthorityState":
        """Reconstruct state from JSON bytes or text.

        Raises ``ValueError`` for malformed JSON or malformed records.
        """
        if isinstance(data, bytes):
            try:
                decoded = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(
                    f"verification record: invalid UTF-8: {exc}"
                ) from exc
        elif isinstance(data, str):
            decoded = data
        else:
            raise TypeError("verification JSON must be bytes or text")
        try:
            payload = json.loads(decoded)
        except json.JSONDecodeError as exc:
            raise ValueError(f"verification record: invalid JSON: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise ValueError("verification record: must be a JSON object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class VerificationAuthorityRejection:
    """Structured rejection for a non-admissible verification observation."""

    error: ErrorIdentity
    issues: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": self.error.to_dict(),
            "issues": list(self.issues),
        }


# ---------------------------------------------------------------------------
# Deterministic validation
# ---------------------------------------------------------------------------


def validate_verification_record(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a verification record."""
    fields, issues = _observation_record_fields(value)
    if fields is None:
        return issues

    return (
        issues
        + _validate_schema_version(fields["schema_version"])
        + _validate_receipt_field(fields["receipt"])
        + _validate_command(fields["command"])
        + _validate_exit_code(fields["exit_code"])
        + _validate_path_list("watched_paths", fields["watched_paths"], require_nonempty=True)
        + _validate_path_list(
            "owned_paths", fields["owned_paths"], require_nonempty=True
        )
        + _validate_ownership(fields["watched_paths"], fields["owned_paths"])
    )


def validate_verification_state(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a serialized verification state."""
    fields, issues = _state_record_fields(value)
    if fields is None:
        return issues
    return (
        issues
        + _validate_schema_version(fields["schema_version"])
        + _validate_receipt_field(fields["receipt"])
    )


def _observation_record_fields(
    value: Any,
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, VerificationAuthorityState):
        fields = value.as_dict()
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, ("$: must be a verification record object",)

    if any(not isinstance(name, str) for name in fields):
        return None, ("$: record field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in _OBSERVATION_RECORD_FIELDS
    ) + tuple(
        f"$.{field}: is required"
        for field in _REQUIRED_OBSERVATION_FIELDS
        if field not in fields
    )
    if issues:
        return None, issues

    return {
        field: fields.get(field)
        for field in _OBSERVATION_RECORD_FIELDS
        if field in fields or field in ("schema_version", "owned_paths")
    }, ()


def _state_record_fields(
    value: Any,
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, VerificationAuthorityState):
        fields = value.as_dict()
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, ("$: must be a verification state object",)

    if any(not isinstance(name, str) for name in fields):
        return None, ("$: state field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in _STATE_RECORD_FIELDS
    ) + tuple(
        f"$.{field}: is required"
        for field in _REQUIRED_STATE_FIELDS
        if field not in fields
    )
    if issues:
        return None, issues

    return {
        field: fields.get(field)
        for field in _STATE_RECORD_FIELDS
        if field in fields or field == "schema_version"
    }, ()


def _validate_schema_version(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, bool) or not isinstance(value, int):
        return ("$.schema_version: must be an integer",)
    if value != VERIFICATION_SCHEMA_VERSION:
        return (f"$.schema_version: unsupported version {value}",)
    return ()


def _validate_receipt_field(value: Any) -> tuple[str, ...]:
    if isinstance(value, (ReceiptIdentity, Mapping)):
        return validate_receipt_identity(value)
    return ("$.receipt: must be a receipt identity object",)


def _validate_command(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and bool(value):
        return ()
    return ("$.command: must be a nonempty string",)


def _validate_exit_code(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, bool) or not isinstance(value, int):
        return ("$.exit_code: must be an integer or null",)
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
    return issues


def _validate_ownership(
    watched_paths: Any, owned_paths: Any
) -> tuple[str, ...]:
    if not isinstance(watched_paths, (list, tuple)) or not isinstance(
        owned_paths, (list, tuple)
    ):
        return ()
    scopes = tuple(
        scope for scope in owned_paths if isinstance(scope, str) and scope
    )
    issues = tuple(
        f"$.watched_paths: path {watched!r} is outside ownership scope"
        for watched in watched_paths
        if isinstance(watched, str)
        and watched
        and not any(_path_in_scope(watched, scope) for scope in scopes)
    )
    return issues


def _path_in_scope(watched: str, owned: str) -> bool:
    """True when ``watched`` equals ``owned`` or lives under its directory."""
    normalized_watched = _normalize_path(watched)
    normalized_owned = _normalize_path(owned)
    if normalized_watched is None or normalized_owned is None:
        return False
    return normalized_watched == normalized_owned or normalized_watched.startswith(normalized_owned + "/")


def _normalize_path(value: str) -> str | None:
    """Canonicalize a workspace-relative path, rejecting escape attempts."""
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


def _canonical_paths(value: Any) -> tuple[str, ...]:
    """Return a sorted, de-duplicated tuple for path evidence lists."""
    if not isinstance(value, (tuple, list)):
        return value  # type: ignore[return-value]  # validation reports it
    if not all(isinstance(item, str) for item in value):
        return tuple(value)
    normalized = tuple(_normalize_path(item) or item for item in value)
    return tuple(sorted(set(normalized)))


# ---------------------------------------------------------------------------
# Authority transition
# ---------------------------------------------------------------------------


def verify_observation(
    observation: VerificationAuthorityState | Mapping[str, Any],
    *,
    receipt_authority: ReceiptAuthorityState | Mapping[str, Any] | None = None,
    operation: OperationIdentity | Mapping[str, Any] | None = None,
) -> tuple[VerificationAuthorityState, None] | tuple[
    None, VerificationAuthorityRejection
]:
    """Admit one verification observation or return a structured rejection.

    The observation is validated against command text, server-observed exit
    outcome, watched paths, ownership scope, and an existing ``ReceiptIdentity``.
    The authoritative receipt record must report a successful exit.
    """
    try:
        authority_state = _coerce_receipt_authority_state(receipt_authority)
    except (TypeError, ValueError) as exc:
        return None, _reject(
            code=_VALIDATION_ERROR,
            issues=(str(exc),),
            observation=observation,
        )

    if isinstance(observation, VerificationAuthorityState):
        try:
            issues = _validate_authority_context(
                receipt=observation.receipt,
                authority_state=authority_state,
                operation=operation,
            )
        except (TypeError, ValueError) as exc:
            return None, _reject(
                code=_VALIDATION_ERROR,
                issues=(str(exc),),
                observation=observation,
            )
        if issues:
            return None, _reject(
                code=_VALIDATION_ERROR,
                issues=issues,
                observation=observation,
            )
        return observation, None

    if not isinstance(observation, Mapping):
        return None, _reject(
            code=_INVALID_OBSERVATION_ERROR,
            issues=("observation must be a VerificationAuthorityState or mapping",),
            observation=observation,
        )

    issues = validate_verification_record(observation)
    if issues:
        code = (
            _OWNERSHIP_ERROR
            if any("outside ownership scope" in issue for issue in issues)
            else _VALIDATION_ERROR
        )
        return None, _reject(
            code=code,
            issues=issues,
            observation=observation,
        )

    try:
        receipt = _coerce_receipt(observation["receipt"])
        authority_issues = _validate_authority_record_facts(
            observation=observation,
            authority_state=authority_state,
            receipt=receipt,
            operation=operation,
        )
    except (TypeError, ValueError) as exc:
        return None, _reject(
            code=_VALIDATION_ERROR,
            issues=(str(exc),),
            observation=observation,
        )
    issues = issues + authority_issues
    if issues:
        return None, _reject(
            code=_VALIDATION_ERROR,
            issues=issues,
            observation=observation,
        )

    return VerificationAuthorityState(
        receipt=receipt,
        schema_version=observation.get("schema_version", VERIFICATION_SCHEMA_VERSION),
    ), None


def _validate_authority_context(
    *,
    receipt: ReceiptIdentity,
    authority_state: ReceiptAuthorityState,
    operation: OperationIdentity | Mapping[str, Any] | None,
) -> tuple[str, ...]:
    issues = _validate_authority_record(receipt, authority_state)
    if issues:
        return issues
    normalized_operation = _coerce_operation(operation)
    if normalized_operation is None:
        return ()
    mismatched = tuple(
        field
        for field in ("service_id", "build_id", "instance_id", "session_id", "operation_id")
        if getattr(receipt, field) != getattr(normalized_operation, field)
    )
    if mismatched:
        return (
            "$.operation: receipt context does not match the supplied operation context: "
            + ",".join(mismatched),
        )
    return ()


def _coerce_operation(
    operation: OperationIdentity | Mapping[str, Any] | None,
) -> OperationIdentity | None:
    if operation is None:
        return None
    if isinstance(operation, OperationIdentity):
        payload = operation.as_dict()
    elif isinstance(operation, Mapping):
        payload = dict(operation)
    else:
        raise TypeError("$.operation: must be an operation identity object")

    issues = validate_operation_identity(payload)
    if issues:
        raise ValueError("operation: " + ", ".join(issues))
    return OperationIdentity(**payload)


def _coerce_receipt(value: Any) -> ReceiptIdentity:
    if isinstance(value, ReceiptIdentity):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("receipt must be a receipt identity object")
    issues = validate_receipt_identity(value)
    if issues:
        raise ValueError("; ".join(issues))
    return ReceiptIdentity(**dict(value))


def _coerce_receipt_authority_state(
    receipt_authority: ReceiptAuthorityState | Mapping[str, Any] | None,
) -> ReceiptAuthorityState:
    if receipt_authority is None:
        return ReceiptAuthorityState()
    if isinstance(receipt_authority, ReceiptAuthorityState):
        return receipt_authority
    if not isinstance(receipt_authority, Mapping):
        raise TypeError("receipt_authority must be a ReceiptAuthorityState or mapping")
    return ReceiptAuthorityState.from_dict(receipt_authority)


def _find_receipt_record(
    state: ReceiptAuthorityState, receipt: ReceiptIdentity
) -> ReceiptAuthorityRecord | None:
    for record in state.records:
        if record.receipt == receipt:
            return record
    return None


def _validate_authority_record(
    receipt: ReceiptIdentity, authority_state: ReceiptAuthorityState
) -> tuple[str, ...]:
    lookup = lookup_receipt(authority_state, receipt)
    if lookup == RECEIPT_LOOKUP_MISSING:
        return ("$.receipt: does not reference a known receipt",)
    if lookup == RECEIPT_LOOKUP_FAILED:
        return ("$.receipt: authoritative receipt reports a non-zero outcome",)
    if lookup != RECEIPT_LOOKUP_SUCCESS:
        return (f"$.receipt: receipt authority reported unexpected status {lookup}",)
    return ()


def _validate_authority_record_facts(
    *,
    observation: Mapping[str, Any],
    authority_state: ReceiptAuthorityState,
    receipt: ReceiptIdentity,
    operation: OperationIdentity | Mapping[str, Any] | None,
) -> tuple[str, ...]:
    issues = _validate_authority_context(
        receipt=receipt,
        authority_state=authority_state,
        operation=operation,
    )
    if issues:
        return issues

    record = _find_receipt_record(authority_state, receipt)
    if record is None:
        return (f"$.receipt: receipt record missing for {receipt.receipt_id}",)

    observed_watched = _canonical_paths(observation["watched_paths"])
    observed_owned = _canonical_paths(observation["owned_paths"])

    issues = []
    if observation["command"] != record.command:
        issues.append("$.command: must match authoritative receipt command")
    if observation["exit_code"] != record.exit_code:
        issues.append("$.exit_code: must match authoritative receipt exit outcome")
    if observed_watched != tuple(record.watched_paths):
        issues.append("$.watched_paths: must match authoritative receipt watched paths")
    if observed_owned != tuple(record.owned_paths):
        issues.append("$.owned_paths: must match authoritative receipt ownership scope")
    issues.extend(_validate_ownership(observed_watched, observed_owned))
    return tuple(issues)


# ---------------------------------------------------------------------------
# Rejection helpers
# ---------------------------------------------------------------------------


def _context_from(observation: Any) -> tuple[str, str | None]:
    """Best-effort deterministic ErrorIdentity context for a rejection."""
    service_id: str = "agent_rocko"
    context_id: str | None = None
    if isinstance(observation, Mapping):
        receipt = observation.get("receipt")
        if isinstance(receipt, Mapping):
            candidate = receipt.get("service_id")
            if isinstance(candidate, str) and candidate in ALLOWED_SERVICE_IDS:
                service_id = candidate
            candidate_id = receipt.get("receipt_id")
            if isinstance(candidate_id, str) and candidate_id:
                context_id = candidate_id
    elif isinstance(observation, VerificationAuthorityState):
        candidate = observation.receipt.service_id
        if isinstance(candidate, str) and candidate in ALLOWED_SERVICE_IDS:
            service_id = candidate
        if isinstance(observation.receipt.receipt_id, str):
            context_id = observation.receipt.receipt_id
    return service_id, context_id


def _reject(
    *,
    code: int,
    issues: tuple[str, ...],
    observation: Any,
) -> VerificationAuthorityRejection:
    service_id, context_id = _context_from(observation)
    return VerificationAuthorityRejection(
        error=ErrorIdentity(
            service_id=service_id,
            error_code=code,
            context_id=context_id,
        ),
        issues=tuple(issues),
    )


# ---------------------------------------------------------------------------
# Canonical dict round-trip helpers
# ---------------------------------------------------------------------------


def to_dict(state: VerificationAuthorityState) -> dict[str, Any]:
    """Return the canonical dict representation of the authority state."""
    return state.to_dict()


def from_dict(data: Mapping[str, Any]) -> VerificationAuthorityState:
    """Reconstruct authority state from its canonical dict representation."""
    return VerificationAuthorityState.from_dict(data)


# ---------------------------------------------------------------------------
# Public API surface
# ---------------------------------------------------------------------------

__all__ = [
    "VERIFICATION_SCHEMA_VERSION",
    "VerificationAuthorityRejection",
    "VerificationAuthorityState",
    "from_dict",
    "to_dict",
    "validate_verification_record",
    "verify_observation",
]
