"""Inspectable, authority-neutral allocation decisions for TQ reasoning.

The orchestrator supplies the semantic judgment.  This module validates that
judgment against declared endpoint facts and hard request limits; it never
classifies a prompt, chooses a model, grants authority, or launches a worker.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any, Iterable

from agent.reasoning_policy import ReasoningPolicy, TQ_REASONING_LEVELS
from shared.capabilities import endpoint_model_responsibility
from shared.endpoint_context import endpoint_context_contract


_CONCRETE_LEVELS = tuple(
    level for level in TQ_REASONING_LEVELS if level != "auto"
)
_MAX_TASK_LABELS = 32
_MAX_REVIEWERS = 8
_MAX_TEXT = 400
_MAX_ENDPOINT_FACTS = 12


class ReasoningAllocationError(ValueError):
    """Raised when a reasoning allocation proposal is malformed."""


def _bounded_text(value: Any, *, field: str, maximum: int = _MAX_TEXT) -> str:
    text = str(value or "").replace("\x00", "").strip()
    if len(text) > maximum:
        raise ReasoningAllocationError(
            f"{field} must be at most {maximum} characters"
        )
    return text


def _bounded_count(value: Any, *, field: str, maximum: int) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ReasoningAllocationError(f"{field} must be an integer") from exc
    if count < 0 or count > maximum:
        raise ReasoningAllocationError(
            f"{field} must be between 0 and {maximum}"
        )
    return count


def _display_text(value: Any, maximum: int) -> str:
    """Bound registry-owned labels without rejecting an otherwise valid route."""
    try:
        return str(value or "").replace("\x00", "").strip()[:maximum]
    except Exception:
        return ""


def _task_labels(values: Any) -> tuple[str, ...]:
    if values is None:
        return ()
    if not isinstance(values, (list, tuple)):
        raise ReasoningAllocationError("independent_tasks must be an array")
    if len(values) > _MAX_TASK_LABELS:
        raise ReasoningAllocationError(
            f"independent_tasks may contain at most {_MAX_TASK_LABELS} items"
        )
    labels: list[str] = []
    seen: set[str] = set()
    for raw in values:
        label = _bounded_text(raw, field="independent task", maximum=120)
        if not label:
            raise ReasoningAllocationError("independent task labels cannot be empty")
        key = label.casefold()
        if key in seen:
            raise ReasoningAllocationError(
                "independent task labels must be unique"
            )
        seen.add(key)
        labels.append(label)
    return tuple(labels)


def _endpoint_value(endpoint: Any, name: str, default: Any = None) -> Any:
    if isinstance(endpoint, dict):
        return endpoint.get(name, default)
    return getattr(endpoint, name, default)


def _explicit_reasoning_efforts(config: dict[str, Any]) -> tuple[str, ...]:
    values: Any = ()
    runtime = config.get("runtime_config")
    runtime = runtime if isinstance(runtime, dict) else {}
    reasoning_metadata = runtime.get("reasoning_metadata")
    reasoning_metadata = (
        reasoning_metadata if isinstance(reasoning_metadata, dict) else {}
    )
    for candidate in (
        reasoning_metadata.get("supported_efforts"),
        runtime.get("supported_reasoning_efforts"),
        runtime.get("reasoning_efforts"),
        config.get("supported_reasoning_efforts"),
        config.get("reasoning_efforts"),
    ):
        if isinstance(candidate, (list, tuple)) and candidate:
            values = candidate
            break
    normalized: list[str] = []
    for value in values:
        if isinstance(value, dict):
            value = value.get("reasoning_effort") or value.get("effort")
        item = str(value or "").strip().lower()
        if item and item not in normalized:
            normalized.append(item[:32])
    return tuple(normalized[:16])


def endpoint_reasoning_fact(endpoint: Any) -> dict[str, Any]:
    """Return only reasoning/capacity facts explicitly declared by a route."""
    config = _endpoint_value(endpoint, "load_config", {}) or {}
    config = config if isinstance(config, dict) else {}
    runtime = config.get("runtime_config")
    runtime = runtime if isinstance(runtime, dict) else {}
    reasoning_metadata = runtime.get("reasoning_metadata")
    reasoning_metadata = (
        reasoning_metadata if isinstance(reasoning_metadata, dict) else {}
    )
    capabilities = {
        str(item).strip().lower()
        for item in (_endpoint_value(endpoint, "capabilities", ()) or ())
        if str(item).strip()
    }
    efforts = _explicit_reasoning_efforts(config)
    local_mode = str(config.get("reasoning") or "").strip().lower()
    if local_mode == "on":
        thinking_support = "forced"
    elif local_mode == "off":
        thinking_support = "disabled"
    elif reasoning_metadata.get("mandatory") is True:
        thinking_support = "mandatory"
    elif efforts or reasoning_metadata or "reasoning" in capabilities or local_mode == "auto":
        thinking_support = "supported"
    else:
        thinking_support = "not_advertised"
    contract = endpoint_context_contract(endpoint)
    return {
        "port": max(0, int(_endpoint_value(endpoint, "port", 0) or 0)),
        "model": _display_text(
            _endpoint_value(endpoint, "model_name", ""), 160
        ),
        "engine": _display_text(_endpoint_value(endpoint, "engine", ""), 40),
        "responsibility": endpoint_model_responsibility(endpoint),
        "status": _display_text(
            _endpoint_value(endpoint, "status", ""), 32
        ).lower(),
        "parallel_seats": max(1, int(contract.get("sequences") or 1)),
        "per_request_context": max(
            0, int(contract.get("per_request_context") or 0)
        ),
        "thinking_support": thinking_support,
        "supported_efforts": list(efforts),
        "configured_effort": str(
            runtime.get("effort") or runtime.get("reasoning_effort")
            or config.get("reasoning_effort") or ""
        ).strip().lower()[:32],
        "reasoning_mandatory": reasoning_metadata.get("mandatory") is True,
        "reasoning_default_enabled": reasoning_metadata.get("default_enabled"),
        "reasoning_default_effort": str(
            reasoning_metadata.get("default_effort") or ""
        ).strip().lower()[:32],
        "reasoning_supports_max_tokens": (
            reasoning_metadata.get("supports_max_tokens") is True
        ),
    }


@dataclass(frozen=True)
class ReasoningAllocationDecision:
    """Validated preview of a proposed per-turn reasoning shape."""

    schema_version: int
    preview_only: bool
    valid: bool
    requested_level: str
    selected_level: str
    worker_count: int
    reviewer_count: int
    max_parallel_helpers: int
    independent_tasks: tuple[str, ...]
    reason: str
    stop_condition: str
    request_parallel_limit: int
    available_parallel_seats: int
    qualified_parallel_seats: int
    auxiliary_parallel_seats: int
    ready_capacity_shortfall: int
    qualified_reviewer_shortfall: int
    team_activation_required: bool
    endpoint_count: int
    endpoint_facts_truncated: bool
    endpoint_facts: tuple[dict[str, Any], ...]
    violations: tuple[str, ...]
    decision_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        document = asdict(self)
        document["independent_tasks"] = list(self.independent_tasks)
        document["endpoint_facts"] = [dict(item) for item in self.endpoint_facts]
        document["violations"] = list(self.violations)
        return document


@dataclass(frozen=True)
class ReasoningDispatchCheck:
    """Deterministic comparison of actual helper work to one preview."""

    authorized: bool
    decision_id: str
    worker_count: int
    reviewer_count: int
    max_parallel_helpers: int
    violations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        document = asdict(self)
        document["violations"] = list(self.violations)
        return document


def validate_reasoning_dispatch(
    decision: Any,
    *,
    worker_count: Any,
    reviewer_count: Any,
    max_parallel_helpers: Any,
) -> ReasoningDispatchCheck:
    """Authorize an observed helper shape without changing it.

    The preview lives in request-local server state.  This function accepts
    its serialized form because receipts and orchestrator tools deliberately
    use plain JSON documents.  It never reduces counts, substitutes routes,
    or treats an invalid/missing preview as permission.
    """
    workers = _bounded_count(
        worker_count, field="worker_count", maximum=_MAX_TASK_LABELS
    )
    reviewers = _bounded_count(
        reviewer_count, field="reviewer_count", maximum=_MAX_REVIEWERS
    )
    parallel = _bounded_count(
        max_parallel_helpers,
        field="max_parallel_helpers",
        maximum=_MAX_TASK_LABELS,
    )
    if isinstance(decision, ReasoningAllocationDecision):
        preview = decision.to_dict()
    elif isinstance(decision, dict):
        preview = dict(decision)
    else:
        preview = {}

    decision_id = _display_text(preview.get("decision_id", ""), 128)
    violations: list[str] = []
    if not preview:
        violations.append(
            "Auto multi-helper dispatch requires a valid reasoning allocation preview."
        )
    else:
        if preview.get("valid") is not True:
            violations.append("The reasoning allocation preview is not valid.")
        if preview.get("preview_only") is not True:
            violations.append("The reasoning allocation record is not a preview.")
        if not decision_id:
            violations.append("The reasoning allocation preview has no decision identifier.")
        try:
            allowed_workers = int(preview.get("worker_count") or 0)
            allowed_reviewers = int(preview.get("reviewer_count") or 0)
            allowed_parallel = int(preview.get("max_parallel_helpers") or 0)
        except (TypeError, ValueError, OverflowError):
            allowed_workers = allowed_reviewers = allowed_parallel = -1
            violations.append("The reasoning allocation preview has malformed counts.")
        if workers > allowed_workers:
            violations.append(
                "Actual worker count exceeds the validated allocation preview."
            )
        if reviewers > allowed_reviewers:
            violations.append(
                "Actual reviewer count exceeds the validated allocation preview."
            )
        if parallel > allowed_parallel:
            violations.append(
                "Actual parallel helper width exceeds the validated allocation preview."
            )

    return ReasoningDispatchCheck(
        authorized=not violations,
        decision_id=decision_id,
        worker_count=workers,
        reviewer_count=reviewers,
        max_parallel_helpers=parallel,
        violations=tuple(violations),
    )


def validate_reasoning_allocation(
    policy: ReasoningPolicy,
    *,
    selected_level: Any,
    worker_count: Any = 0,
    reviewer_count: Any = 0,
    max_parallel_helpers: Any = 0,
    independent_tasks: Any = None,
    reason: Any = "",
    stop_condition: Any = "",
    endpoints: Iterable[Any] = (),
    request_parallel_limit: Any = 1,
) -> ReasoningAllocationDecision:
    """Validate an orchestrator-authored allocation without dispatching it."""
    if not isinstance(policy, ReasoningPolicy):
        raise ReasoningAllocationError("a resolved TQ reasoning policy is required")
    level = str(selected_level or "").strip().lower()
    if level not in _CONCRETE_LEVELS:
        raise ReasoningAllocationError(
            "selected_level must be one of: " + ", ".join(_CONCRETE_LEVELS)
        )
    workers = _bounded_count(
        worker_count, field="worker_count", maximum=_MAX_TASK_LABELS
    )
    reviewers = _bounded_count(
        reviewer_count, field="reviewer_count", maximum=_MAX_REVIEWERS
    )
    parallel = _bounded_count(
        max_parallel_helpers,
        field="max_parallel_helpers",
        maximum=_MAX_TASK_LABELS,
    )
    labels = _task_labels(independent_tasks)
    rationale = _bounded_text(reason, field="reason")
    stopping = _bounded_text(stop_condition, field="stop_condition")
    hard_limit = max(
        1,
        _bounded_count(
            request_parallel_limit,
            field="request_parallel_limit",
            maximum=_MAX_TASK_LABELS,
        ),
    )

    all_facts = tuple(sorted((
        endpoint_reasoning_fact(endpoint)
        for endpoint in endpoints
        if str(_endpoint_value(endpoint, "status", "")).strip().lower()
        in {"ready", "running"}
    ), key=lambda item: (item["port"], item["model"])))
    qualified_seats = sum(
        fact["parallel_seats"]
        for fact in all_facts if fact["responsibility"] == "qualified"
    )
    auxiliary_seats = sum(
        fact["parallel_seats"]
        for fact in all_facts if fact["responsibility"] == "auxiliary"
    )
    declared_seats = qualified_seats + auxiliary_seats
    available_seats = min(hard_limit, declared_seats)
    capacity_shortfall = max(0, parallel - available_seats)
    reviewer_shortfall = 1 if reviewers and qualified_seats < 1 else 0
    facts = all_facts[:_MAX_ENDPOINT_FACTS]

    violations: list[str] = []
    if policy.selected_level != "auto" and level != policy.selected_level:
        violations.append(
            "The proposal cannot replace the operator-selected TQ reasoning level."
        )
    if not rationale:
        violations.append("A concise allocation reason is required.")
    if not stopping:
        violations.append("A bounded stop condition is required.")
    helper_count = workers + reviewers
    if level == "direct" and helper_count:
        violations.append("Direct reasoning is a one-agent shape and cannot add helpers.")
    if workers > len(labels):
        violations.append(
            "Each proposed worker needs a distinct independent task label."
        )
    if helper_count == 0 and parallel != 0:
        violations.append("max_parallel_helpers must be 0 when no helpers are proposed.")
    if helper_count > 0 and parallel < 1:
        violations.append("max_parallel_helpers must be at least 1 when helpers are proposed.")
    if parallel > helper_count:
        violations.append("Parallel helper count cannot exceed total proposed helpers.")
    if parallel > hard_limit:
        violations.append("Parallel helper count exceeds the request concurrency limit.")
    if parallel > available_seats:
        violations.append("Parallel helper count exceeds currently advertised fleet seats.")
    if reviewers and qualified_seats < 1:
        violations.append(
            "Independent review requires at least one ready Qualified endpoint."
        )

    base = {
        "schema_version": 1,
        "preview_only": True,
        "valid": not violations,
        "requested_level": policy.requested_level,
        "selected_level": level,
        "worker_count": workers,
        "reviewer_count": reviewers,
        "max_parallel_helpers": parallel,
        "independent_tasks": labels,
        "reason": rationale,
        "stop_condition": stopping,
        "request_parallel_limit": hard_limit,
        "available_parallel_seats": available_seats,
        "qualified_parallel_seats": qualified_seats,
        "auxiliary_parallel_seats": auxiliary_seats,
        "ready_capacity_shortfall": capacity_shortfall,
        "qualified_reviewer_shortfall": reviewer_shortfall,
        "team_activation_required": bool(
            capacity_shortfall or reviewer_shortfall
        ),
        "endpoint_count": len(all_facts),
        "endpoint_facts_truncated": len(all_facts) > len(facts),
        "endpoint_facts": facts,
        "violations": tuple(violations),
    }
    digest = hashlib.sha256(
        json.dumps(base, sort_keys=True, separators=(",", ":"), default=str)
        .encode("utf-8")
    ).hexdigest()
    return ReasoningAllocationDecision(**base, decision_id=digest)


__all__ = [
    "ReasoningAllocationDecision",
    "ReasoningDispatchCheck",
    "ReasoningAllocationError",
    "endpoint_reasoning_fact",
    "validate_reasoning_allocation",
    "validate_reasoning_dispatch",
]
