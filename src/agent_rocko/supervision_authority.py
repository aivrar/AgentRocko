"""Deterministic supervision authority for lifecycle and readiness transitions.

This module implements pure, deterministic state-transition logic for process
supervision.  It operates exclusively over the contracts exposed by
``agent_rocko.contract_spine.supervision`` and the shared lease/receipt/event/
error identities.  No OS process control is performed and no Windows guardian
logic is included.

Each public transition function is a pure function: it accepts the current
authority state together with an operation or observation and returns either a
new authority state or a structured rejection containing deterministic ``issues``.
No side effects are produced and no state is mutated in place.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .contract_spine import (
    LIFECYCLE_COMMAND_SCHEMA_VERSION,
    LIFECYCLE_OPERATIONS,
    READINESS_STATES,
    LifecycleCommand,
    ReadinessObservation,
    validate_lifecycle_command,
    validate_process_target,
    validate_readiness_observation,
)

# ---------------------------------------------------------------------------
# Public literals / version constants
# ---------------------------------------------------------------------------

LIFECYCLE_STATES: List[str] = [
    "stopped",
    "starting",
    "ready",
    "degraded",
    "draining",
    "stopping",
]

READINESS_OBSERVATION_VALUES: List[str] = list(READINESS_STATES)

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _structured_issue(
    *,
    category: str,
    message: str,
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return a single deterministic error issue dict."""
    issue: Dict[str, Any] = {
        "category": category,
        "message": message,
    }
    if details is not None:
        issue["details"] = details
    return issue


def _issues_list(issues: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return list(issues)


def _reject(
    *,
    issues: Sequence[Dict[str, Any]],
    state: Optional["SupervisionAuthorityState"] = None,
) -> Dict[str, Any]:
    """Return a deterministic rejection envelope."""
    result: Dict[str, Any] = {
        "ok": False,
        "issues": _issues_list(issues),
    }
    if state is not None:
        result["state"] = state.to_dict()
    return result


def _accept(state: "SupervisionAuthorityState") -> Dict[str, Any]:
    """Return a deterministic acceptance envelope."""
    return {
        "ok": True,
        "state": state.to_dict(),
    }


def _coerce_to_contract_dict(value: Any) -> Optional[Dict[str, Any]]:
    """Normalize a contract value to a raw mapping for validation."""
    if isinstance(value, dict):
        return dict(value)
    as_dict = value.as_dict if hasattr(value, "as_dict") else None
    if callable(as_dict):
        return dict(as_dict())
    to_dict = value.to_dict if hasattr(value, "to_dict") else None
    if callable(to_dict):
        return dict(to_dict())
    return None


def _target_key(target: Any) -> str:
    """Return a deterministic state key for a process target."""
    target_payload = _coerce_to_contract_dict(target)
    if target_payload is None:
        raise TypeError("target must be a ProcessTarget or dict")
    return json.dumps(
        target_payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


# ---------------------------------------------------------------------------
# SupervisionAuthorityState
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SupervisionAuthorityState:
    """Strict immutable supervision state with canonical process-target keys."""

    targets: Mapping[str, str] = field(default_factory=dict)
    readiness_map: Mapping[str, str] = field(default_factory=dict)
    schema_version: int = LIFECYCLE_COMMAND_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if (
            not isinstance(self.schema_version, int)
            or isinstance(self.schema_version, bool)
            or self.schema_version != LIFECYCLE_COMMAND_SCHEMA_VERSION
        ):
            raise ValueError(
                "schema_version must equal "
                f"{LIFECYCLE_COMMAND_SCHEMA_VERSION}"
            )
        if not isinstance(self.targets, Mapping):
            raise ValueError("targets must be a mapping")
        if not isinstance(self.readiness_map, Mapping):
            raise ValueError("readiness_map must be a mapping")

        targets = dict(self.targets)
        readiness = dict(self.readiness_map)
        if set(targets) != set(readiness):
            raise ValueError("targets and readiness_map must contain identical keys")
        for target_id, lifecycle in targets.items():
            if not isinstance(target_id, str):
                raise ValueError("target keys must be strings")
            if lifecycle not in LIFECYCLE_STATES:
                raise ValueError(f"invalid lifecycle state for target {target_id!r}")
            try:
                target = json.loads(target_id)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ValueError("target identity key is malformed") from exc
            if validate_process_target(target) or _target_key(target) != target_id:
                raise ValueError("target identity key is not canonical")
        for target_id, readiness_state in readiness.items():
            if readiness_state not in READINESS_STATES:
                raise ValueError(f"invalid readiness state for target {target_id!r}")

        object.__setattr__(self, "targets", MappingProxyType(targets))
        object.__setattr__(self, "readiness_map", MappingProxyType(readiness))

    # -- dict round-trip ---------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "targets": dict(self.targets),
            "readiness_map": dict(self.readiness_map),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SupervisionAuthorityState":
        if not isinstance(data, dict):
            raise ValueError("SupervisionAuthorityState.from_dict expects a dict")
        expected = {"schema_version", "targets", "readiness_map"}
        missing = expected - set(data)
        unknown = set(data) - expected
        if missing:
            raise ValueError(f"missing state fields: {', '.join(sorted(missing))}")
        if unknown:
            raise ValueError(f"unknown state fields: {', '.join(sorted(unknown))}")
        return cls(
            targets=data["targets"],
            readiness_map=data["readiness_map"],
            schema_version=data["schema_version"],
        )


# ---------------------------------------------------------------------------
# Lifecycle command transitions
# ---------------------------------------------------------------------------

# Transition table: operation -> {from_state -> to_state}
# An operation/key not present means the transition is illegal.

_LIFECYCLE_TRANSITIONS: Dict[str, Dict[str, str]] = {
    "start": {
        "stopped": "starting",
    },
    "stop": {
        "starting": "stopping",
        "ready": "stopping",
        "degraded": "stopping",
        "draining": "stopping",
    },
    "restart": {
        "ready": "starting",
        "degraded": "starting",
        "draining": "starting",
    },
    "drain": {
        "ready": "draining",
        "degraded": "draining",
    },
}

# Post-transition readiness defaults per target state
_READINESS_DEFAULTS: Dict[str, str] = {
    "stopped": "stopped",
    "starting": "starting",
    "ready": "ready",
    "degraded": "degraded",
    "draining": "draining",
    "stopping": "stopped",
}


def apply_lifecycle_command(
    state: SupervisionAuthorityState,
    command: LifecycleCommand,
) -> Dict[str, Any]:
    """Apply a lifecycle command deterministically.

    Parameters
    ----------
    state :
        Current authority state (not mutated).
    command :
        A validated ``LifecycleCommand`` (or dict convertible to one).

    Returns
    -------
    dict
        ``{"ok": True, "state": <new state dict>}`` on success, or
        ``{"ok": False, "issues": [<issue dicts>]}`` on rejection.
    """
    cmd_dict = _coerce_to_contract_dict(command)
    if cmd_dict is None:
        return _reject(
            issues=[
                _structured_issue(
                    category="invalid_command",
                    message="command must be a LifecycleCommand or dict",
                )
            ],
            state=state,
        )

    # Validate
    issues = validate_lifecycle_command(cmd_dict)
    if issues:
        return _reject(
            issues=[
                _structured_issue(
                    category="validation",
                    message=f"lifecycle_command validation failed: {'; '.join(issues)}",
                )
            ],
            state=state,
        )

    if not isinstance(cmd_dict.get("operation"), str):
        return _reject(
            issues=[
                _structured_issue(
                    category="validation",
                    message="lifecycle_command validation failed: operation must be a string",
                )
            ],
            state=state,
        )

    operation = cmd_dict["operation"]
    target = cmd_dict["target"]

    try:
        target_dict = _coerce_to_contract_dict(target)
        if target_dict is None:
            raise TypeError("target must be a ProcessTarget or dict")
        target_issues = validate_process_target(target_dict)
        if target_issues:
            raise ValueError("; ".join(target_issues))
        target_id = _target_key(target_dict)
    except Exception as exc:  # noqa: BLE001
        return _reject(
            issues=[
                _structured_issue(
                    category="validation",
                    message=f"process_target validation failed: {exc}",
                )
            ],
            state=state,
        )

    # Determine current lifecycle state for the target
    current_state = state.targets.get(target_id, "stopped")

    # Lookup transition
    op_table = _LIFECYCLE_TRANSITIONS.get(operation)
    if op_table is None:
        return _reject(
            issues=[
                _structured_issue(
                    category="unknown_operation",
                    message=f"unknown lifecycle operation: {operation!r}",
                    details={"operation": operation, "known_operations": list(LIFECYCLE_OPERATIONS)},
                )
            ],
            state=state,
        )

    next_state = op_table.get(current_state)
    if next_state is None:
        return _reject(
            issues=[
                _structured_issue(
                    category="illegal_transition",
                    message=(
                        f"cannot apply {operation!r} to target {target_id!r} "
                        f"in state {current_state!r}"
                    ),
                    details={
                        "operation": operation,
                        "target_id": target_id,
                        "current_state": current_state,
                        "allowed_from": list(op_table.keys()),
                    },
                )
            ],
            state=state,
        )

    # Build new state (immutable copy)
    new_targets = dict(state.targets)
    new_targets[target_id] = next_state

    # Update readiness_map deterministically
    new_readiness = dict(state.readiness_map)
    new_readiness[target_id] = _READINESS_DEFAULTS.get(next_state, "unknown")

    new_state = SupervisionAuthorityState(
        targets=new_targets,
        readiness_map=new_readiness,
        schema_version=state.schema_version,
    )

    return _accept(new_state)


# ---------------------------------------------------------------------------
# Readiness observation transitions
# ---------------------------------------------------------------------------

# Legal observation transitions: from_state -> {observed_state -> allowed}
_READINESS_TRANSITIONS: Dict[str, Dict[str, bool]] = {
    "stopped": {
        "stopped": True,
        "not_ready": True,
        "unknown": True,
    },
    "starting": {
        "starting": True,
        "not_ready": True,
        "ready": True,
        "unknown": True,
    },
    "ready": {
        "ready": True,
        "degraded": True,
        "not_ready": True,
        "unknown": True,
    },
    "degraded": {
        "degraded": True,
        "ready": True,
        "not_ready": True,
        "unknown": True,
    },
    "draining": {
        "draining": True,
        "stopped": True,
        "not_ready": True,
        "unknown": True,
    },
    "stopping": {
        "stopping": True,
        "stopped": True,
        "not_ready": True,
        "unknown": True,
    },
}


def observe_readiness(
    state: SupervisionAuthorityState,
    observation: ReadinessObservation,
) -> Dict[str, Any]:
    """Apply a readiness observation deterministically.

    Parameters
    ----------
    state :
        Current authority state (not mutated).
    observation :
        A validated ``ReadinessObservation`` (or dict convertible to one).

    Returns
    -------
    dict
        ``{"ok": True, "state": <new state dict>}`` on success, or
        ``{"ok": False, "issues": [<issue dicts>]}`` on rejection.
    """
    # Normalise observation
    obs_dict = _coerce_to_contract_dict(observation)
    if obs_dict is None:
        return _reject(
            issues=[
                _structured_issue(
                    category="invalid_observation",
                    message="observation must be a ReadinessObservation or dict",
                )
            ],
            state=state,
        )

    # Validate
    issues = validate_readiness_observation(obs_dict)
    if issues:
        return _reject(
            issues=[
                _structured_issue(
                    category="validation",
                    message=f"readiness_observation validation failed: {'; '.join(issues)}",
                )
            ],
            state=state,
        )

    observed_state: str = obs_dict["state"]

    try:
        target_id = _target_key(obs_dict["target"])
    except Exception as exc:  # noqa: BLE001
        return _reject(
            issues=[
                _structured_issue(
                    category="validation",
                    message=f"readiness_observation validation failed: {exc}",
                )
            ],
            state=state,
        )

    # The observation must be a known readiness state
    if observed_state not in READINESS_STATES:
        return _reject(
            issues=[
                _structured_issue(
                    category="unknown_readiness_state",
                    message=f"unknown readiness state: {observed_state!r}",
                    details={
                        "observed_state": observed_state,
                        "known_states": list(READINESS_STATES),
                    },
                )
            ],
            state=state,
        )

    # Determine current lifecycle state for the target
    current_lifecycle = state.targets.get(target_id, "stopped")

    # Check if the observation is legal from the current lifecycle state
    legal_transitions = _READINESS_TRANSITIONS.get(current_lifecycle, {})
    if not legal_transitions.get(observed_state, False):
        return _reject(
            issues=[
                _structured_issue(
                    category="illegal_readiness_observation",
                    message=(
                        f"cannot observe readiness {observed_state!r} for target "
                        f"{target_id!r} in lifecycle state {current_lifecycle!r}"
                    ),
                    details={
                        "target_id": target_id,
                        "current_lifecycle_state": current_lifecycle,
                        "observed_readiness": observed_state,
                        "allowed_readiness_for_state": list(legal_transitions.keys()),
                    },
                )
            ],
            state=state,
        )

    # Build new state (immutable copy)
    new_targets = dict(state.targets)
    new_targets.setdefault(target_id, current_lifecycle)
    if current_lifecycle == "starting" and observed_state == "ready":
        new_targets[target_id] = "ready"
    new_readiness = dict(state.readiness_map)
    new_readiness[target_id] = observed_state

    new_state = SupervisionAuthorityState(
        targets=new_targets,
        readiness_map=new_readiness,
        schema_version=state.schema_version,
    )

    return _accept(new_state)


# ---------------------------------------------------------------------------
# Canonical JSON round-trip helpers
# ---------------------------------------------------------------------------


def to_dict(state: SupervisionAuthorityState) -> Dict[str, Any]:
    """Return the canonical dict representation of the authority state."""
    return state.to_dict()


def from_dict(data: Dict[str, Any]) -> SupervisionAuthorityState:
    """Reconstruct authority state from its canonical dict representation."""
    return SupervisionAuthorityState.from_dict(data)


# ---------------------------------------------------------------------------
# Restart recovery / reconciliation
# ---------------------------------------------------------------------------

def recover_authority_state(
    persisted_state: Any,
    current_evidence: Any,
    *,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Reconcile persisted authority against exact, versioned observations.

    Evidence is either an iterable of ``ReadinessObservation`` contracts or
    wrappers of the form ``{"observation": <contract>, ...}``.  A top-level
    ``{"observations": [...], "now": n}`` envelope supplies a deterministic
    clock when the ``now`` argument is omitted.  Timed evidence requires one
    of those explicit clocks; this function never reads a system clock.

    Evidence must identify the target by its complete contract serialization.
    Missing, malformed, duplicate, future, stale, expired, or mismatched
    evidence produces the conservative recovery baseline: every persisted
    target retains no readiness claim and is marked ``"unknown"``.  No file,
    process, socket, or platform operation is performed here.
    """
    try:
        raw = persisted_state.to_dict() if isinstance(
            persisted_state, SupervisionAuthorityState
        ) else persisted_state
        if not isinstance(raw, dict):
            raise ValueError("persisted state must be an authority state object")
        raw = dict(raw)
        if (set(raw) - {"schema_version", "targets", "readiness_map"} or
                raw.get("schema_version") != LIFECYCLE_COMMAND_SCHEMA_VERSION or
                not isinstance(raw.get("targets"), dict) or
                not isinstance(raw.get("readiness_map"), dict) or
                any(not isinstance(key, str) or value not in LIFECYCLE_STATES
                    for key, value in raw["targets"].items()) or
                any(not isinstance(key, str) or value not in READINESS_STATES
                    for key, value in raw["readiness_map"].items()) or
                set(raw["targets"]) != set(raw["readiness_map"])):
            raise ValueError("malformed persisted authority state")
        for target_id in raw["targets"]:
            try:
                target = json.loads(target_id)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ValueError("persisted target identity is malformed") from exc
            if validate_process_target(target) or _target_key(target) != target_id:
                raise ValueError("persisted target identity is malformed")
        persisted = SupervisionAuthorityState.from_dict(raw)

        envelope_now = None
        if isinstance(current_evidence, dict) and "observations" in current_evidence:
            if set(current_evidence) - {"observations", "now"}:
                raise ValueError("malformed evidence envelope")
            evidence_values = current_evidence["observations"]
            envelope_now = current_evidence.get("now")
        else:
            evidence_values = current_evidence
        effective_now = now if now is not None else envelope_now
        if effective_now is not None and not _is_finite_time(effective_now):
            raise ValueError("now must be a finite numeric value")

        if isinstance(evidence_values, ReadinessObservation):
            evidence_values = [evidence_values]
        elif isinstance(evidence_values, dict):
            evidence_values = [evidence_values]
        if (not isinstance(evidence_values, Iterable) or
                isinstance(evidence_values, (str, bytes))):
            raise ValueError("current evidence must be an iterable of observations")

        conservative = SupervisionAuthorityState(
            targets={target_id: "degraded" for target_id in persisted.targets},
            readiness_map={target_id: "unknown" for target_id in persisted.targets},
            schema_version=persisted.schema_version,
        )

        recovered_targets: Dict[str, str] = {}
        recovered_readiness: Dict[str, str] = {}
        seen = set()
        for item in evidence_values:
            # A serialized observation is itself a mapping.  Classify a mapping
            # as a wrapper only when it explicitly carries ``observation``;
            # otherwise validate the complete mapping as the direct contract.
            is_wrapper = isinstance(item, dict) and "observation" in item
            wrapper = item if is_wrapper else {}
            observation_value = wrapper["observation"] if is_wrapper else item
            if set(wrapper) - {"observation", "observed_at", "expires_at", "max_age"}:
                return _accept(conservative)
            has_time = any(field in wrapper for field in (
                "observed_at", "expires_at", "max_age"
            ))
            for field in ("observed_at", "expires_at", "max_age"):
                if field in wrapper and not _is_finite_time(wrapper[field]):
                    return _accept(conservative)
            if has_time and effective_now is None:
                return _accept(conservative)
            if "max_age" in wrapper and "observed_at" not in wrapper:
                return _accept(conservative)
            if "max_age" in wrapper and wrapper["max_age"] < 0:
                return _accept(conservative)
            if effective_now is not None:
                if ("expires_at" in wrapper and
                        effective_now >= wrapper["expires_at"]):
                    return _accept(conservative)
                if ("observed_at" in wrapper and
                        effective_now < wrapper["observed_at"]):
                    return _accept(conservative)
                if ("max_age" in wrapper and
                        effective_now - wrapper["observed_at"] >= wrapper["max_age"]):
                    return _accept(conservative)
            try:
                observation = ReadinessObservation.from_dict(observation_value)
            except (TypeError, ValueError, KeyError, json.JSONDecodeError):
                return _accept(conservative)
            observation_dict = observation.as_dict()
            target_id = _target_key(observation_dict["target"])
            if target_id in seen:
                return _accept(conservative)
            seen.add(target_id)
            if target_id not in persisted.targets or target_id not in persisted.readiness_map:
                # Recovery evidence is authoritative as a complete identity set:
                # an otherwise-valid observation for an unknown target means the
                # current process picture cannot justify any persisted readiness.
                return _accept(conservative)
            readiness = observation.state
            lifecycle = (readiness if readiness in LIFECYCLE_STATES
                         else "degraded")
            persisted_lifecycle = persisted.targets[target_id]
            persisted_readiness = persisted.readiness_map[target_id]
            # Older checkpoints could record ready without promoting starting.
            if persisted_lifecycle == "starting" and persisted_readiness == "ready":
                persisted_lifecycle = "ready"
            if persisted_lifecycle != lifecycle or persisted_readiness != readiness:
                # Reconciliation is atomic: contradicting exact-identity
                # evidence invalidates every recovery candidate accumulated
                # before it, so no partial authority survives.
                return _accept(conservative)
            recovered_targets[target_id] = persisted_lifecycle
            recovered_readiness[target_id] = persisted_readiness
        recovered = SupervisionAuthorityState(
            targets={**conservative.targets, **recovered_targets},
            readiness_map={**conservative.readiness_map, **recovered_readiness},
            schema_version=persisted.schema_version,
        )
        return _accept(recovered)
    except (TypeError, ValueError, KeyError, json.JSONDecodeError) as exc:
        return _reject(issues=[_structured_issue(
            category="recovery_rejected", message=f"recovery evidence rejected: {exc}"
        )], state=SupervisionAuthorityState())


def _is_finite_time(value: Any) -> bool:
    """Return whether a time-contract value is a finite real number."""
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def reconcile_authority_state(
    persisted_state: Any, current_evidence: Any, *, now: Optional[float] = None
) -> Dict[str, Any]:
    """Compatibility name for :func:`recover_authority_state`."""
    return recover_authority_state(persisted_state, current_evidence, now=now)


def recover_supervision_state(
    persisted_state: Any, current_evidence: Any, *, now: Optional[float] = None
) -> Dict[str, Any]:
    """Descriptive alias for :func:`recover_authority_state`."""
    return recover_authority_state(persisted_state, current_evidence, now=now)


# ---------------------------------------------------------------------------
# Public API surface (re-exported by __init__.py)
# ---------------------------------------------------------------------------

__all__ = [
    # State
    "SupervisionAuthorityState",
    # Transitions
    "apply_lifecycle_command",
    "observe_readiness",
    # Serialization
    "to_dict",
    "from_dict",
    "recover_authority_state",
    "reconcile_authority_state",
    "recover_supervision_state",
    # Literals
    "LIFECYCLE_STATES",
    "READINESS_OBSERVATION_VALUES",
]
