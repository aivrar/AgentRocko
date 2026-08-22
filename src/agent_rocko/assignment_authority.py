"""Immutable assignment authority for deterministic claim adjudication."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping, Sequence

ASSIGNMENT_ROLES = ("worker", "verifier", "reviewer")


@dataclass(frozen=True)
class AssignmentClaim:
    """Single immutable assignment claim."""

    assignment_id: str
    role: str
    owned_paths: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.assignment_id, str) or not self.assignment_id:
            raise ValueError("assignment_id: must be a non-empty string")
        if not isinstance(self.role, str):
            raise ValueError("role: must be a string")
        if not isinstance(self.owned_paths, tuple):
            raise TypeError("owned_paths: must be a tuple of normalized paths")
        if not self.owned_paths:
            raise ValueError("owned_paths: must include at least one path")

        normalized_paths = tuple(_normalize_path(path) for path in self.owned_paths)
        object.__setattr__(self, "owned_paths", normalized_paths)

        if len(set(normalized_paths)) < len(normalized_paths):
            raise ValueError("owned_paths: duplicate path entry")

    def to_dict(self) -> dict[str, Any]:
        return {
            "assignment_id": self.assignment_id,
            "role": self.role,
            "owned_paths": list(self.owned_paths),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AssignmentClaim":
        if not isinstance(value, Mapping):
            raise TypeError("claim: must be a mapping")
        if set(value) != {"assignment_id", "role", "owned_paths"}:
            unknown = set(value) - {"assignment_id", "role", "owned_paths"}
            raise TypeError(
                "claim has unsupported fields"
                if not unknown
                else f"claim has unsupported fields: {', '.join(sorted(unknown))}"
            )

        raw_paths = value.get("owned_paths")
        if isinstance(raw_paths, str) or raw_paths is None:
            raise TypeError("owned_paths: must be a non-empty sequence")
        try:
            normalized_paths = tuple(raw_paths)
        except TypeError as exc:
            raise TypeError("owned_paths: must be a non-empty sequence") from exc

        return cls(
            assignment_id=value.get("assignment_id"),
            role=value.get("role"),
            owned_paths=normalized_paths,
        )


@dataclass(frozen=True)
class AssignmentAuthorityState:
    """Immutable assignment claim state keyed by assignment identifier."""

    claims: Mapping[str, AssignmentClaim] = field(default_factory=dict)

    def __post_init__(self) -> None:
        claims = _coerce_claim_map(self.claims)
        object.__setattr__(self, "claims", MappingProxyType(claims))

    def to_dict(self) -> dict[str, Any]:
        return {"claims": {k: v.to_dict() for k, v in self.claims.items()}}

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any] | "AssignmentAuthorityState"
    ) -> "AssignmentAuthorityState":
        if isinstance(value, AssignmentAuthorityState):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("state must be an AssignmentAuthorityState or mapping")
        return cls(claims=value.get("claims", {}))


@dataclass(frozen=True)
class AssignmentAuthorityRejection:
    """Structured rejection object for claim failures."""

    state: AssignmentAuthorityState
    issues: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "state": self.state.to_dict(),
            "issues": list(self.issues),
        }


def claim_assignment(
    state: AssignmentAuthorityState | Mapping[str, Any],
    claim: AssignmentClaim | Mapping[str, Any],
) -> tuple[AssignmentAuthorityState, None] | tuple[None, AssignmentAuthorityRejection]:
    """Add a claim if it passes role/path ownership checks.

    Returns ``(next_state, None)`` on success, or ``(None, rejection)``
    on any rejection. Rejected transitions do not mutate the input state.
    """

    current_state = _coerce_state(state)
    try:
        new_claim = _coerce_claim(claim)
    except (TypeError, ValueError) as exc:
        return None, AssignmentAuthorityRejection(state=current_state, issues=(str(exc),))

    if new_claim.role not in ASSIGNMENT_ROLES:
        return None, AssignmentAuthorityRejection(
            state=current_state,
            issues=(f"role: unknown role '{new_claim.role}'",),
        )

    if new_claim.assignment_id in current_state.claims:
        return None, AssignmentAuthorityRejection(
            state=current_state,
            issues=(f"assignment_id: already claimed {new_claim.assignment_id}",),
        )

    if _has_internal_overlap(new_claim.owned_paths):
        return None, AssignmentAuthorityRejection(
            state=current_state,
            issues=(f"owned_paths: overlap within claim {new_claim.assignment_id}",),
        )

    for existing_claim in current_state.claims.values():
        if _has_external_overlap(new_claim.owned_paths, existing_claim.owned_paths):
            return None, AssignmentAuthorityRejection(
                state=current_state,
                issues=(
                    "owned_paths: overlap with existing claim",
                    f"new_assignment_id={new_claim.assignment_id}",
                    f"existing_assignment_id={existing_claim.assignment_id}",
                ),
            )

    next_claims = dict(current_state.claims)
    next_claims[new_claim.assignment_id] = new_claim
    return AssignmentAuthorityState(claims=next_claims), None


def _coerce_state(value: AssignmentAuthorityState | Mapping[str, Any]) -> AssignmentAuthorityState:
    if isinstance(value, AssignmentAuthorityState):
        return value
    return AssignmentAuthorityState.from_dict(value)


def _coerce_claim(value: AssignmentClaim | Mapping[str, Any]) -> AssignmentClaim:
    if isinstance(value, AssignmentClaim):
        return value
    return AssignmentClaim.from_dict(value)


def _coerce_claim_map(
    raw_claims: Mapping[str, AssignmentClaim | Mapping[str, Any]]
) -> dict[str, AssignmentClaim]:
    if not isinstance(raw_claims, Mapping):
        raise TypeError("claims: must be a map")

    claims: dict[str, AssignmentClaim] = {}
    for assignment_id, payload in sorted(raw_claims.items()):
        if not isinstance(assignment_id, str) or not assignment_id:
            raise ValueError("claims: keys must be non-empty strings")
        claim = payload if isinstance(payload, AssignmentClaim) else AssignmentClaim.from_dict(payload)
        if claim.assignment_id != assignment_id:
            raise ValueError("claims: assignment id must match map key")
        claims[assignment_id] = claim
    return claims


def _has_internal_overlap(paths: Sequence[str]) -> bool:
    for i, left in enumerate(paths):
        for right in paths[i + 1 :]:
            if _paths_overlap(left, right):
                return True
    return False


def _has_external_overlap(
    left_paths: Sequence[str],
    right_paths: Sequence[str],
) -> bool:
    for left in left_paths:
        for right in right_paths:
            if _paths_overlap(left, right):
                return True
    return False


def _paths_overlap(left: str, right: str) -> bool:
    return left == right or left.startswith(f"{right}/") or right.startswith(f"{left}/")


def _normalize_path(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("owned_paths: must be a sequence of strings")
    normalized = value.replace("\\", "/").strip("/")
    if not normalized:
        raise ValueError("owned_paths: must contain non-empty path segments")
    parts = tuple(part for part in normalized.split("/") if part and part != ".")
    if not parts:
        raise ValueError("owned_paths: must contain non-empty path segments")
    if ".." in parts:
        raise ValueError("owned_paths: path traversal is not allowed")
    return "/".join(parts)
