"""Deterministic, resource-bounded offline evaluation for planner policies."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .bounded_json import loads_bounded_json
from .policy_evaluation import POLICY_EVALUATION_SCHEMA_VERSION, PolicyCaseResult


OFFLINE_PLANNER_SCHEMA_VERSION = 1
MAX_OFFLINE_POLICY_BYTES = 64 * 1024
MAX_OFFLINE_TASKS = 4096
OFFLINE_PLANNER_STRATEGIES = ("fifo", "required_critical_path")

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


class OfflinePolicySimulationError(RuntimeError):
    """Raised when a bounded simulation cannot produce a valid result."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _positive(value: Any, field: str, maximum: int = 2**63 - 1) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= maximum
    ):
        raise ValueError(f"{field} is outside its positive bound")
    return value


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


@dataclass(frozen=True)
class OfflinePlannerPolicy:
    artifact_id: str
    strategy: str

    def __post_init__(self) -> None:
        _identifier(self.artifact_id, "artifact_id")
        if self.strategy not in OFFLINE_PLANNER_STRATEGIES:
            raise ValueError("offline planner strategy is unsupported")

    @classmethod
    def from_content(cls, artifact_id: str, content: bytes) -> "OfflinePlannerPolicy":
        if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_OFFLINE_POLICY_BYTES:
            raise ValueError("offline planner policy is outside its byte bound")
        value = loads_bounded_json(content, max_bytes=MAX_OFFLINE_POLICY_BYTES)
        if not isinstance(value, Mapping) or frozenset(value) != {"strategy"}:
            raise ValueError("offline planner policy must contain only strategy")
        return cls(artifact_id, value["strategy"])


@dataclass(frozen=True)
class OfflinePlanningTask:
    task_id: str
    duration_us: int
    memory_bytes: int
    required: bool
    dependency_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _identifier(self.task_id, "task_id")
        _positive(self.duration_us, "duration_us")
        _positive(self.memory_bytes, "memory_bytes")
        if not isinstance(self.required, bool):
            raise TypeError("required must be boolean")
        if isinstance(self.dependency_ids, (str, bytes, bytearray)) or not isinstance(
            self.dependency_ids, Sequence
        ):
            raise TypeError("dependency_ids must be an array")
        dependencies = tuple(
            sorted(_identifier(item, "dependency_id") for item in self.dependency_ids)
        )
        if self.task_id in dependencies or len(dependencies) != len(set(dependencies)):
            raise ValueError("task dependencies are self-referential or duplicated")
        object.__setattr__(self, "dependency_ids", dependencies)

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "duration_us": self.duration_us,
            "memory_bytes": self.memory_bytes,
            "required": self.required,
            "dependency_ids": list(self.dependency_ids),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OfflinePlanningTask":
        if not isinstance(value, Mapping):
            raise TypeError("offline planning task must be an object")
        if frozenset(value) != frozenset(cls.__dataclass_fields__):
            raise ValueError("offline planning task has incorrect fields")
        return cls(**{**dict(value), "dependency_ids": tuple(value["dependency_ids"])})


@dataclass(frozen=True)
class OfflinePlanningCase:
    schema_version: int
    case_id: str
    max_parallel_tasks: int
    memory_budget_bytes: int
    time_budget_us: int
    tasks: tuple[OfflinePlanningTask, ...]

    def __post_init__(self) -> None:
        if self.schema_version != OFFLINE_PLANNER_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.case_id, "case_id")
        _positive(self.max_parallel_tasks, "max_parallel_tasks", MAX_OFFLINE_TASKS)
        _positive(self.memory_budget_bytes, "memory_budget_bytes")
        _positive(self.time_budget_us, "time_budget_us")
        if isinstance(self.tasks, (str, bytes, bytearray)) or not isinstance(
            self.tasks, Sequence
        ):
            raise TypeError("tasks must be an array")
        tasks = tuple(self.tasks)
        if not tasks or len(tasks) > MAX_OFFLINE_TASKS:
            raise ValueError("offline planning task count is outside its bound")
        if any(not isinstance(item, OfflinePlanningTask) for item in tasks):
            raise TypeError("tasks contains an invalid value")
        task_ids = tuple(item.task_id for item in tasks)
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("offline planning case contains duplicate task IDs")
        known = frozenset(task_ids)
        if any(not set(item.dependency_ids) <= known for item in tasks):
            raise ValueError("offline planning task references an unknown dependency")
        if not any(item.required for item in tasks):
            raise ValueError("offline planning case requires at least one required task")
        self._validate_acyclic(tasks)
        object.__setattr__(self, "tasks", tasks)

    @staticmethod
    def _validate_acyclic(tasks: Sequence[OfflinePlanningTask]) -> None:
        remaining = {item.task_id: set(item.dependency_ids) for item in tasks}
        completed: set[str] = set()
        while remaining:
            ready = sorted(
                task_id
                for task_id, dependencies in remaining.items()
                if dependencies <= completed
            )
            if not ready:
                raise ValueError("offline planning task graph contains a cycle")
            completed.update(ready)
            for task_id in ready:
                del remaining[task_id]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "case_id": self.case_id,
            "max_parallel_tasks": self.max_parallel_tasks,
            "memory_budget_bytes": self.memory_budget_bytes,
            "time_budget_us": self.time_budget_us,
            "tasks": [item.as_dict() for item in self.tasks],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OfflinePlanningCase":
        if not isinstance(value, Mapping):
            raise TypeError("offline planning case must be an object")
        if frozenset(value) != frozenset(cls.__dataclass_fields__):
            raise ValueError("offline planning case has incorrect fields")
        return cls(
            **{
                **dict(value),
                "tasks": tuple(
                    OfflinePlanningTask.from_dict(item) for item in value["tasks"]
                ),
            }
        )

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


@dataclass(frozen=True)
class OfflinePlanningFixture:
    schema_version: int
    fixture_id: str
    split: str
    cases: tuple[OfflinePlanningCase, ...]

    def __post_init__(self) -> None:
        if self.schema_version != OFFLINE_PLANNER_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.fixture_id, "fixture_id")
        if self.split not in {"development", "held_out"}:
            raise ValueError("offline fixture split is unsupported")
        if isinstance(self.cases, (str, bytes, bytearray)) or not isinstance(
            self.cases, Sequence
        ):
            raise TypeError("cases must be an array")
        cases = tuple(self.cases)
        if not cases or len(cases) > 10_000:
            raise ValueError("offline fixture case count is outside its bound")
        if any(not isinstance(item, OfflinePlanningCase) for item in cases):
            raise TypeError("cases contains an invalid value")
        case_ids = tuple(item.case_id for item in cases)
        if len(case_ids) != len(set(case_ids)):
            raise ValueError("offline fixture contains duplicate case IDs")
        object.__setattr__(self, "cases", tuple(sorted(cases, key=lambda item: item.case_id)))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "fixture_id": self.fixture_id,
            "split": self.split,
            "cases": [item.as_dict() for item in self.cases],
        }

    @classmethod
    def from_content(cls, content: bytes) -> "OfflinePlanningFixture":
        value = loads_bounded_json(content, max_bytes=4 * 1024 * 1024)
        if not isinstance(value, Mapping) or frozenset(value) != frozenset(
            cls.__dataclass_fields__
        ):
            raise ValueError("offline planning fixture has incorrect fields")
        return cls(
            **{
                **dict(value),
                "cases": tuple(
                    OfflinePlanningCase.from_dict(item) for item in value["cases"]
                ),
            }
        )

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


@dataclass(frozen=True)
class OfflinePlanningSimulationResult:
    case_id: str
    policy_artifact_id: str
    strategy: str
    accepted: bool
    completed_required_tasks: int
    required_task_count: int
    completed_task_ids: tuple[str, ...]
    elapsed_us: int
    peak_memory_bytes: int
    work_us: int
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "policy_artifact_id": self.policy_artifact_id,
            "strategy": self.strategy,
            "accepted": self.accepted,
            "completed_required_tasks": self.completed_required_tasks,
            "required_task_count": self.required_task_count,
            "completed_task_ids": list(self.completed_task_ids),
            "elapsed_us": self.elapsed_us,
            "peak_memory_bytes": self.peak_memory_bytes,
            "work_us": self.work_us,
            "reason": self.reason,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


class OfflinePlannerSimulator:
    """Run explicit task DAGs without providers, models, processes, or wall time."""

    @staticmethod
    def simulate(
        case: OfflinePlanningCase,
        policy: OfflinePlannerPolicy,
    ) -> OfflinePlanningSimulationResult:
        if not isinstance(case, OfflinePlanningCase):
            raise TypeError("case must be an OfflinePlanningCase")
        if not isinstance(policy, OfflinePlannerPolicy):
            raise TypeError("policy must be an OfflinePlannerPolicy")
        tasks = {item.task_id: item for item in case.tasks}
        declaration_order = {item.task_id: index for index, item in enumerate(case.tasks)}
        required_ids = frozenset(item.task_id for item in case.tasks if item.required)
        needed_ids = OfflinePlannerSimulator._required_closure(tasks, required_ids)
        critical_scores = OfflinePlannerSimulator._critical_scores(tasks, needed_ids)
        pending = set(tasks)
        completed: set[str] = set()
        running: list[tuple[int, int, str]] = []
        elapsed = 0
        memory_in_use = 0
        peak_memory = 0
        work_us = 0

        while True:
            if required_ids <= completed:
                return OfflinePlannerSimulator._result(
                    case,
                    policy,
                    completed,
                    required_ids,
                    elapsed,
                    peak_memory,
                    work_us,
                    "required_work_completed",
                )
            ready = [
                task_id
                for task_id in pending
                if set(tasks[task_id].dependency_ids) <= completed
            ]
            ready.sort(
                key=lambda task_id: OfflinePlannerSimulator._priority(
                    policy,
                    task_id,
                    declaration_order,
                    needed_ids,
                    critical_scores,
                )
            )
            for task_id in ready:
                if len(running) >= case.max_parallel_tasks:
                    break
                task = tasks[task_id]
                if memory_in_use + task.memory_bytes > case.memory_budget_bytes:
                    continue
                pending.remove(task_id)
                finish = elapsed + task.duration_us
                running.append((finish, declaration_order[task_id], task_id))
                memory_in_use += task.memory_bytes
                peak_memory = max(peak_memory, memory_in_use)
                work_us += task.duration_us
            if not running:
                reason = "resource_deadlock" if ready else "dependency_deadlock"
                return OfflinePlannerSimulator._result(
                    case,
                    policy,
                    completed,
                    required_ids,
                    elapsed,
                    peak_memory,
                    work_us,
                    reason,
                )
            next_finish = min(item[0] for item in running)
            if next_finish > case.time_budget_us:
                return OfflinePlannerSimulator._result(
                    case,
                    policy,
                    completed,
                    required_ids,
                    case.time_budget_us,
                    peak_memory,
                    work_us,
                    "time_budget_exhausted",
                )
            elapsed = next_finish
            finished = sorted(item for item in running if item[0] == next_finish)
            for item in finished:
                running.remove(item)
                task_id = item[2]
                completed.add(task_id)
                memory_in_use -= tasks[task_id].memory_bytes

    @staticmethod
    def evaluate_case(
        *,
        gate_id: str,
        evaluator_id: str,
        case: OfflinePlanningCase,
        policy: OfflinePlannerPolicy,
        observed_at_ns: int,
    ) -> PolicyCaseResult:
        _identifier(gate_id, "gate_id")
        _identifier(evaluator_id, "evaluator_id")
        _positive(observed_at_ns, "observed_at_ns")
        result = OfflinePlannerSimulator.simulate(case, policy)
        quality = (
            result.completed_required_tasks * 1_000_000
        ) // result.required_task_count
        return PolicyCaseResult(
            POLICY_EVALUATION_SCHEMA_VERSION,
            gate_id,
            case.case_id,
            policy.artifact_id,
            evaluator_id,
            result.accepted,
            quality,
            result.elapsed_us,
            0,
            result.peak_memory_bytes,
            (case.sha256(), result.sha256()),
            observed_at_ns,
        )

    @staticmethod
    def _result(
        case: OfflinePlanningCase,
        policy: OfflinePlannerPolicy,
        completed: set[str],
        required_ids: frozenset[str],
        elapsed_us: int,
        peak_memory_bytes: int,
        work_us: int,
        reason: str,
    ) -> OfflinePlanningSimulationResult:
        completed_required = len(completed & required_ids)
        return OfflinePlanningSimulationResult(
            case.case_id,
            policy.artifact_id,
            policy.strategy,
            completed_required == len(required_ids),
            completed_required,
            len(required_ids),
            tuple(sorted(completed)),
            elapsed_us,
            peak_memory_bytes,
            work_us,
            reason,
        )

    @staticmethod
    def _priority(
        policy: OfflinePlannerPolicy,
        task_id: str,
        declaration_order: Mapping[str, int],
        needed_ids: frozenset[str],
        critical_scores: Mapping[str, int],
    ) -> tuple[int, int, int, str]:
        if policy.strategy == "fifo":
            return (0, 0, declaration_order[task_id], task_id)
        return (
            0 if task_id in needed_ids else 1,
            -critical_scores.get(task_id, 0),
            declaration_order[task_id],
            task_id,
        )

    @staticmethod
    def _required_closure(
        tasks: Mapping[str, OfflinePlanningTask], required_ids: frozenset[str]
    ) -> frozenset[str]:
        needed = set(required_ids)
        frontier = list(required_ids)
        while frontier:
            task_id = frontier.pop()
            for dependency_id in tasks[task_id].dependency_ids:
                if dependency_id not in needed:
                    needed.add(dependency_id)
                    frontier.append(dependency_id)
        return frozenset(needed)

    @staticmethod
    def _critical_scores(
        tasks: Mapping[str, OfflinePlanningTask], needed_ids: frozenset[str]
    ) -> dict[str, int]:
        dependents: dict[str, list[str]] = {task_id: [] for task_id in needed_ids}
        for task_id in needed_ids:
            for dependency_id in tasks[task_id].dependency_ids:
                if dependency_id in needed_ids:
                    dependents[dependency_id].append(task_id)
        memo: dict[str, int] = {}

        def score(task_id: str) -> int:
            if task_id not in memo:
                downstream = max(
                    (score(item) for item in dependents[task_id]), default=0
                )
                memo[task_id] = tasks[task_id].duration_us + downstream
            return memo[task_id]

        for task_id in sorted(needed_ids):
            score(task_id)
        return memo


__all__ = [
    "MAX_OFFLINE_POLICY_BYTES",
    "MAX_OFFLINE_TASKS",
    "OFFLINE_PLANNER_SCHEMA_VERSION",
    "OFFLINE_PLANNER_STRATEGIES",
    "OfflinePlannerPolicy",
    "OfflinePlannerSimulator",
    "OfflinePlanningCase",
    "OfflinePlanningFixture",
    "OfflinePlanningSimulationResult",
    "OfflinePlanningTask",
    "OfflinePolicySimulationError",
]
