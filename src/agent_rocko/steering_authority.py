"""Deterministic steering authority for mid-run course change governance."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping


@dataclass(frozen=True)
class SteerRecord:
    """Single immutable steering record."""

    steer_id: str
    recorded_at: int
    handled_at: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.steer_id, str) or not self.steer_id:
            raise ValueError("steer_id: must be a non-empty string")
        if not isinstance(self.recorded_at, int):
            raise TypeError("recorded_at: must be an integer")
        if self.recorded_at < 0:
            raise ValueError("recorded_at: must be >= 0")
        if self.handled_at is not None:
            if not isinstance(self.handled_at, int):
                raise TypeError("handled_at: must be an integer if present")
            if self.handled_at < 0:
                raise ValueError("handled_at: must be >= 0")
            if self.handled_at < self.recorded_at:
                raise ValueError("handled_at: must not be before recorded_at")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "steer_id": self.steer_id,
            "recorded_at": self.recorded_at,
        }
        if self.handled_at is not None:
            payload["handled_at"] = self.handled_at
        return payload

    @classmethod
    def from_dict(cls, value: Any) -> "SteerRecord":
        if not isinstance(value, Mapping):
            raise TypeError("steer must be a mapping")
        if set(value) - {"steer_id", "recorded_at", "handled_at"}:
            raise TypeError(
                "steer has unsupported fields: "
                + ", ".join(sorted(set(value) - {"steer_id", "recorded_at", "handled_at"}))
            )
        return cls(
            steer_id=value.get("steer_id"),
            recorded_at=value.get("recorded_at"),
            handled_at=value.get("handled_at"),
        )


@dataclass(frozen=True)
class SteeringAuthorityState:
    """Frozen state for mid-run steering events."""

    steers: Mapping[str, SteerRecord] = field(default_factory=dict)
    latest_review_at: int = -1

    def __post_init__(self) -> None:
        normalized = {}
        if not isinstance(self.steers, Mapping):
            raise TypeError("steers: must be a mapping")
        for steer_id, payload in self.steers.items():
            if not isinstance(steer_id, str) or not steer_id:
                raise ValueError("steers: keys must be non-empty strings")
            record = payload if isinstance(payload, SteerRecord) else SteerRecord.from_dict(payload)
            if record.steer_id != steer_id:
                raise ValueError("steers: key must match steer_id")
            if steer_id in normalized:
                raise ValueError(f"steers: duplicate steer_id {steer_id}")
            normalized[steer_id] = record
        object.__setattr__(self, "steers", MappingProxyType(normalized))
        if not isinstance(self.latest_review_at, int):
            raise TypeError("latest_review_at: must be an integer")
        if self.latest_review_at < -1:
            raise ValueError("latest_review_at: must be >= -1")

    @property
    def complete_allowed(self) -> bool:
        waiting = [steer for steer in self.steers.values() if steer.handled_at is None]
        if waiting:
            return False

        newest_handled = max(
            (steer.handled_at for steer in self.steers.values() if steer.handled_at is not None),
            default=-1,
        )
        return newest_handled <= self.latest_review_at

    def record_steer(self, steer_id: str) -> "SteeringAuthorityState":
        if steer_id in self.steers:
            raise ValueError(f"steer_id: already recorded {steer_id}")
        latest = self.latest_review_at
        for steer in self.steers.values():
            latest = max(latest, steer.recorded_at, steer.handled_at or -1)
        next_clock = latest + 1
        next_steers = dict(self.steers)
        next_steers[steer_id] = SteerRecord(steer_id=steer_id, recorded_at=next_clock)
        return SteeringAuthorityState(steers=next_steers, latest_review_at=self.latest_review_at)

    def mark_steer_handled(self, steer_id: str) -> "SteeringAuthorityState":
        if steer_id not in self.steers:
            raise ValueError(f"steer_id: not found {steer_id}")
        current = self.steers[steer_id]
        if current.handled_at is not None:
            return self
        latest = self.latest_review_at
        for steer in self.steers.values():
            latest = max(latest, steer.recorded_at, steer.handled_at or -1)
        next_clock = latest + 1
        next_steers = dict(self.steers)
        next_steers[steer_id] = SteerRecord(
            steer_id=steer_id,
            recorded_at=current.recorded_at,
            handled_at=next_clock,
        )
        return SteeringAuthorityState(steers=next_steers, latest_review_at=self.latest_review_at)

    def record_review(self) -> "SteeringAuthorityState":
        latest = max(
            self.latest_review_at,
            max(
                (steer.handled_at for steer in self.steers.values() if steer.handled_at is not None),
                default=-1,
            ),
        )
        next_clock = max(latest, self.latest_review_at) + 1
        return SteeringAuthorityState(steers=self.steers, latest_review_at=next_clock)

    def to_dict(self) -> dict[str, Any]:
        return {
            "steers": {k: v.to_dict() for k, v in sorted(self.steers.items())},
            "latest_review_at": self.latest_review_at,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | "SteeringAuthorityState") -> "SteeringAuthorityState":
        if isinstance(value, SteeringAuthorityState):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("state must be a SteeringAuthorityState or mapping")
        unknown = set(value) - {"steers", "latest_review_at"}
        if unknown:
            raise TypeError(
                "state has unsupported fields: "
                + ", ".join(sorted(unknown))
            )
        return cls(
            steers=value.get("steers", {}),
            latest_review_at=value.get("latest_review_at", -1),
        )


def record_steer(
    state: SteeringAuthorityState | Mapping[str, Any],
    steer_id: str,
) -> SteeringAuthorityState:
    return _coerce_state(state).record_steer(steer_id)


def mark_steer_handled(
    state: SteeringAuthorityState | Mapping[str, Any],
    steer_id: str,
) -> SteeringAuthorityState:
    return _coerce_state(state).mark_steer_handled(steer_id)


def record_review(
    state: SteeringAuthorityState | Mapping[str, Any],
) -> SteeringAuthorityState:
    return _coerce_state(state).record_review()


def to_dict(state: SteeringAuthorityState | Mapping[str, Any]) -> dict[str, Any]:
    return _coerce_state(state).to_dict()


def from_dict(value: Mapping[str, Any] | SteeringAuthorityState) -> SteeringAuthorityState:
    if isinstance(value, SteeringAuthorityState):
        return value
    return SteeringAuthorityState.from_dict(value)


def _coerce_state(
    value: SteeringAuthorityState | Mapping[str, Any]
) -> SteeringAuthorityState:
    if isinstance(value, SteeringAuthorityState):
        return value
    return SteeringAuthorityState.from_dict(value)
