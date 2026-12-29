"""Deterministic review authority for restartable single-assignment reviews.

This module is intentionally pure: it admits one immutable review verdict and
never mutates caller state.  A verdict records the reviewer identity, the
worker identity durably bound to the sole assignment, the worker-assignment
identifier, the authoritative verification-receipt identifier, the verdict
(``approved`` or ``rejected``), and the exact reviewed evidence identifiers.

The authority rejects a reviewer that is identical to the bound worker
(self-review) and rejects missing, stale, or mismatched worker, assignment,
verification-receipt, or evidence bindings.  Only an ``approved`` verdict may
unlock completion of a frozen work path.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

REVIEW_SCHEMA_VERSION = 1
REVIEW_VERDICTS = ("approved", "rejected")

_VERDICT_FIELDS = (
    "schema_version",
    "reviewer_identity",
    "worker_identity",
    "assignment_id",
    "verification_receipt_id",
    "verdict",
    "evidence_ids",
)
_REQUIRED_VERDICT_FIELDS = (
    "schema_version",
    "reviewer_identity",
    "worker_identity",
    "assignment_id",
    "verification_receipt_id",
    "verdict",
    "evidence_ids",
)


@dataclass(frozen=True)
class ReviewVerdict:
    """Immutable review verdict bound to one worker assignment."""

    reviewer_identity: str
    worker_identity: str
    assignment_id: str
    verification_receipt_id: str
    verdict: str
    evidence_ids: tuple[str, ...]
    schema_version: int = REVIEW_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if (
            not isinstance(self.schema_version, bool)
            and isinstance(self.schema_version, int)
            and self.schema_version == REVIEW_SCHEMA_VERSION
        ):
            object.__setattr__(self, "schema_version", int(self.schema_version))
        if not isinstance(self.evidence_ids, tuple):
            raise TypeError("evidence_ids: must be a tuple of non-empty strings")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("evidence_ids: duplicate evidence id")
        object.__setattr__(self, "evidence_ids", tuple(sorted(self.evidence_ids)))
        issues = validate_review_verdict(self)
        if issues:
            raise ValueError("; ".join(issues))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "reviewer_identity": self.reviewer_identity,
            "worker_identity": self.worker_identity,
            "assignment_id": self.assignment_id,
            "verification_receipt_id": self.verification_receipt_id,
            "verdict": self.verdict,
            "evidence_ids": list(self.evidence_ids),
        }

    def to_dict(self) -> dict[str, Any]:
        return self.as_dict()

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any] | "ReviewVerdict"
    ) -> "ReviewVerdict":
        if isinstance(value, ReviewVerdict):
            return value
        # The public package-root shim can expose the same authoritative
        # verdict class under a second module identity.  Preserve that
        # value's canonical shape at this boundary instead of rejecting it
        # merely because its class was imported through the shim.
        if hasattr(value, "as_dict") and callable(value.as_dict):
            value = value.as_dict()
        elif hasattr(value, "to_dict") and callable(value.to_dict):
            value = value.to_dict()
        if not isinstance(value, Mapping):
            raise TypeError("verdict must be a ReviewVerdict or mapping")
        issues = validate_review_verdict(value)
        if issues:
            raise ValueError("; ".join(issues))
        return cls(
            reviewer_identity=value["reviewer_identity"],
            worker_identity=value["worker_identity"],
            assignment_id=value["assignment_id"],
            verification_receipt_id=value["verification_receipt_id"],
            verdict=value["verdict"],
            evidence_ids=tuple(value["evidence_ids"]),
            schema_version=value.get("schema_version", REVIEW_SCHEMA_VERSION),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ReviewVerdict":
        if isinstance(data, bytes):
            try:
                decoded = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"review verdict JSON: invalid UTF-8: {exc}") from exc
        elif isinstance(data, str):
            decoded = data
        else:
            raise TypeError("review verdict JSON must be bytes or text")
        try:
            payload = json.loads(decoded)
        except json.JSONDecodeError as exc:
            raise ValueError(f"review verdict JSON: invalid JSON: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise ValueError("review verdict JSON must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class ReviewBinding:
    """Authoritative binding context a verdict must match exactly."""

    worker_identity: str
    assignment_id: str
    verification_receipt_id: str
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.worker_identity, str)
            or not self.worker_identity.strip()
            or self.worker_identity != self.worker_identity.strip()
        ):
            raise ValueError("worker_identity: must be a non-empty trimmed string")
        if (
            not isinstance(self.assignment_id, str)
            or not self.assignment_id.strip()
            or self.assignment_id != self.assignment_id.strip()
        ):
            raise ValueError("assignment_id: must be a non-empty trimmed string")
        if (
            not isinstance(self.verification_receipt_id, str)
            or not self.verification_receipt_id.strip()
            or self.verification_receipt_id != self.verification_receipt_id.strip()
        ):
            raise ValueError(
                "verification_receipt_id: must be a non-empty trimmed string"
            )
        if not isinstance(self.evidence_ids, tuple):
            raise TypeError("evidence_ids: must be a tuple of non-empty strings")
        if not self.evidence_ids:
            raise ValueError("evidence_ids: must include at least one evidence id")
        if any(
            not isinstance(evidence_id, str) or not evidence_id
            for evidence_id in self.evidence_ids
        ):
            raise ValueError("evidence_ids: must contain non-empty strings")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("evidence_ids: duplicate evidence id")
        object.__setattr__(
            self,
            "evidence_ids",
            tuple(sorted(set(self.evidence_ids))),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "worker_identity": self.worker_identity,
            "assignment_id": self.assignment_id,
            "verification_receipt_id": self.verification_receipt_id,
            "evidence_ids": list(self.evidence_ids),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | "ReviewBinding") -> "ReviewBinding":
        if isinstance(value, ReviewBinding):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("binding must be a ReviewBinding or mapping")
        return cls(
            worker_identity=value.get("worker_identity"),
            assignment_id=value.get("assignment_id"),
            verification_receipt_id=value.get("verification_receipt_id"),
            evidence_ids=tuple(value.get("evidence_ids", ())),
        )


@dataclass(frozen=True)
class ReviewAuthorityState:
    """Immutable review authority holding at most one verdict."""

    verdict: ReviewVerdict | None = None
    schema_version: int = REVIEW_SCHEMA_VERSION

    def __post_init__(self) -> None:
        issues = _validate_schema_version(self.schema_version)
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        if self.verdict is not None and not isinstance(self.verdict, ReviewVerdict):
            raise TypeError("verdict must be a ReviewVerdict or None")

    @property
    def approved(self) -> bool:
        return self.verdict is not None and self.verdict.verdict == "approved"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "verdict": None if self.verdict is None else self.verdict.to_dict(),
        }

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any] | "ReviewAuthorityState"
    ) -> "ReviewAuthorityState":
        if isinstance(value, ReviewAuthorityState):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("state must be a ReviewAuthorityState or mapping")
        unexpected = sorted(set(value) - {"schema_version", "verdict"})
        if unexpected:
            raise ValueError(
                f"ReviewAuthorityState: unexpected fields: {', '.join(str(k) for k in unexpected)}"
            )
        verdict_value = value.get("verdict")
        verdict = (
            None
            if verdict_value is None
            else ReviewVerdict.from_dict(verdict_value)
        )
        return cls(
            verdict=verdict,
            schema_version=value.get("schema_version", REVIEW_SCHEMA_VERSION),
        )

    def to_json(self) -> bytes:
        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> "ReviewAuthorityState":
        if isinstance(data, bytes):
            try:
                decoded = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"review authority JSON: invalid UTF-8: {exc}") from exc
        elif isinstance(data, str):
            decoded = data
        else:
            raise TypeError("review authority JSON must be bytes or text")
        try:
            payload = json.loads(decoded)
        except json.JSONDecodeError as exc:
            raise ValueError(f"review authority JSON: invalid JSON: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise ValueError("review authority JSON must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class ReviewAuthorityRejection:
    """Structured rejection for a non-admissible review verdict."""

    state: ReviewAuthorityState
    issues: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "state": self.state.to_dict(),
            "issues": list(self.issues),
        }


def validate_review_verdict(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a review verdict."""
    if isinstance(value, ReviewVerdict):
        fields = value.as_dict()
    elif isinstance(value, Mapping):
        fields = value
    else:
        return ("$: must be a review verdict object",)

    if any(not isinstance(name, str) for name in fields):
        return ("$: verdict field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in _VERDICT_FIELDS
    ) + tuple(
        f"$.{field}: is required"
        for field in _REQUIRED_VERDICT_FIELDS
        if field not in fields
    )
    if issues:
        return issues

    issues += _validate_schema_version(fields["schema_version"])
    issues += _validate_identity("reviewer_identity", fields["reviewer_identity"])
    issues += _validate_identity("worker_identity", fields["worker_identity"])
    issues += _validate_identity("assignment_id", fields["assignment_id"])
    issues += _validate_identity(
        "verification_receipt_id", fields["verification_receipt_id"]
    )
    issues += _validate_verdict(fields["verdict"])
    issues += _validate_evidence_ids(fields["evidence_ids"])
    return issues


def record_review_verdict(
    state: ReviewAuthorityState | Mapping[str, Any],
    verdict: ReviewVerdict | Mapping[str, Any],
    binding: ReviewBinding | Mapping[str, Any],
) -> tuple[ReviewAuthorityState, None] | tuple[None, ReviewAuthorityRejection]:
    """Admit one immutable review verdict against an authoritative binding.

    The verdict must match the binding exactly (worker identity, assignment id,
    verification-receipt id, and the exact reviewed evidence ids) and must not
    be a self-review (reviewer identity equal to the bound worker identity).
    A verdict may be recorded only once.
    """
    current_state = _coerce_state(state)
    try:
        normalized_binding = _coerce_binding(binding)
    except (TypeError, ValueError) as exc:
        return None, ReviewAuthorityRejection(
            state=current_state,
            issues=(str(exc),),
        )
    try:
        normalized_verdict = _coerce_verdict(verdict)
    except (TypeError, ValueError) as exc:
        return None, ReviewAuthorityRejection(
            state=current_state,
            issues=(str(exc),),
        )

    if current_state.verdict is not None:
        return None, ReviewAuthorityRejection(
            state=current_state,
            issues=("verdict: review verdict is immutable once recorded",),
        )

    if (
        normalized_verdict.reviewer_identity.strip()
        == normalized_verdict.worker_identity.strip()
    ):
        return None, ReviewAuthorityRejection(
            state=current_state,
            issues=("reviewer_identity: reviewer cannot review their own work",),
        )

    mismatched = []
    if normalized_verdict.worker_identity != normalized_binding.worker_identity:
        mismatched.append("worker_identity")
    if normalized_verdict.assignment_id != normalized_binding.assignment_id:
        mismatched.append("assignment_id")
    if (
        normalized_verdict.verification_receipt_id
        != normalized_binding.verification_receipt_id
    ):
        mismatched.append("verification_receipt_id")
    if set(normalized_verdict.evidence_ids) != set(normalized_binding.evidence_ids):
        mismatched.append("evidence_ids")
    if mismatched:
        return None, ReviewAuthorityRejection(
            state=current_state,
            issues=(
                "verdict: binding mismatch: " + ", ".join(sorted(mismatched)),
            ),
        )

    return ReviewAuthorityState(
        verdict=normalized_verdict,
        schema_version=current_state.schema_version,
    ), None


def _coerce_state(
    value: ReviewAuthorityState | Mapping[str, Any],
) -> ReviewAuthorityState:
    if isinstance(value, ReviewAuthorityState):
        return value
    return ReviewAuthorityState.from_dict(value)


def _coerce_verdict(
    value: ReviewVerdict | Mapping[str, Any],
) -> ReviewVerdict:
    if isinstance(value, ReviewVerdict):
        return value
    return ReviewVerdict.from_dict(value)


def _coerce_binding(
    value: ReviewBinding | Mapping[str, Any],
) -> ReviewBinding:
    if isinstance(value, ReviewBinding):
        return value
    return ReviewBinding.from_dict(value)


def _validate_schema_version(value: Any) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, int):
        return ("$.schema_version: must be an integer",)
    if value != REVIEW_SCHEMA_VERSION:
        return (f"$.schema_version: unsupported version {value}",)
    return ()


def _validate_identity(field: str, value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and bool(value.strip()) and value == value.strip():
        return ()
    return (f"$.{field}: must be a non-empty trimmed string",)


def _validate_verdict(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and value in REVIEW_VERDICTS:
        return ()
    return (f"$.verdict: must be one of {', '.join(REVIEW_VERDICTS)}",)


def _validate_evidence_ids(value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ("$.evidence_ids: must be a list of non-empty strings",)
    if not value:
        return ("$.evidence_ids: must not be empty",)
    issues = tuple(
        f"$.evidence_ids[{index}]: must be a non-empty string"
        for index, item in enumerate(value)
        if not isinstance(item, str) or not item
    )
    if not issues and len(set(value)) != len(value):
        return ("$.evidence_ids: must not contain duplicate values",)
    return issues


def to_dict(state: ReviewAuthorityState) -> dict[str, Any]:
    """Return the canonical dict representation of the review authority state."""
    return state.to_dict()


def from_dict(data: Mapping[str, Any]) -> ReviewAuthorityState:
    """Reconstruct review authority state from its canonical dict form."""
    return ReviewAuthorityState.from_dict(data)


__all__ = [
    "REVIEW_SCHEMA_VERSION",
    "REVIEW_VERDICTS",
    "ReviewAuthorityRejection",
    "ReviewAuthorityState",
    "ReviewBinding",
    "ReviewVerdict",
    "from_dict",
    "record_review_verdict",
    "to_dict",
    "validate_review_verdict",
]
