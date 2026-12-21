"""Evidence-only cold/warm concurrency selection for the global scheduler."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .bounded_json import loads_bounded_json
from .global_resource_contracts import MAX_GLOBAL_RESOURCE_JSON_BYTES
from .resource_contracts import ResourceObservation


RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION = 1
MAX_BENCHMARK_CONCURRENCY = 512
MAX_BENCHMARK_WORK_ITEMS = 1_000_000
BENCHMARK_PHASES = ("cold", "warm")
_TRIAL_FIELDS = frozenset(
    {
        "schema_version",
        "trial_id",
        "workload_class",
        "phase",
        "concurrency",
        "attempted_count",
        "verified_count",
        "failure_count",
        "elapsed_ms",
        "latency_p50_ms",
        "latency_p95_ms",
        "latency_p99_ms",
        "verified_per_second",
        "resource_observation",
    }
)
_RECOMMENDATION_FIELDS = frozenset(
    {
        "schema_version",
        "workload_class",
        "selected_concurrency",
        "minimum_verified_rate_ppm",
        "maximum_p95_latency_ms",
        "eligible_concurrency",
        "rejected",
        "trial_sha256",
    }
)


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_GLOBAL_RESOURCE_JSON_BYTES:
        raise ValueError("concurrency tuning contract exceeds its JSON limit")
    return encoded


def _bounded_text(value: Any, field_name: str, *, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ValueError(f"{field_name} must be bounded nonempty text")
    return value


def _positive_int(value: Any, field_name: str, *, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= maximum
    ):
        raise ValueError(f"{field_name} is outside its supported bound")
    return value


def _non_negative_int(value: Any, field_name: str, *, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= maximum
    ):
        raise ValueError(f"{field_name} is outside its supported bound")
    return value


def _metric(value: Any, field_name: str, *, allow_zero: bool = True) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
        or (not allow_zero and value == 0)
    ):
        raise ValueError(f"{field_name} must be a finite non-negative metric")
    return float(value)


@dataclass(frozen=True)
class ResourceConcurrencyTrial:
    """Measured quality and latency evidence at one fixed concurrency."""

    schema_version: int
    trial_id: str
    workload_class: str
    phase: str
    concurrency: int
    attempted_count: int
    verified_count: int
    failure_count: int
    elapsed_ms: float
    latency_p50_ms: float
    latency_p95_ms: float
    latency_p99_ms: float
    verified_per_second: float
    resource_observation: ResourceObservation | None

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION
        ):
            raise ValueError("schema_version is unsupported")
        _bounded_text(self.trial_id, "trial_id")
        _bounded_text(self.workload_class, "workload_class")
        if self.phase not in BENCHMARK_PHASES:
            raise ValueError("phase must be cold or warm")
        _positive_int(
            self.concurrency,
            "concurrency",
            maximum=MAX_BENCHMARK_CONCURRENCY,
        )
        _positive_int(
            self.attempted_count,
            "attempted_count",
            maximum=MAX_BENCHMARK_WORK_ITEMS,
        )
        _non_negative_int(
            self.verified_count,
            "verified_count",
            maximum=MAX_BENCHMARK_WORK_ITEMS,
        )
        _non_negative_int(
            self.failure_count,
            "failure_count",
            maximum=MAX_BENCHMARK_WORK_ITEMS,
        )
        if self.verified_count + self.failure_count != self.attempted_count:
            raise ValueError("verified and failed counts must cover every attempt")
        elapsed = _metric(self.elapsed_ms, "elapsed_ms", allow_zero=False)
        p50 = _metric(self.latency_p50_ms, "latency_p50_ms")
        p95 = _metric(self.latency_p95_ms, "latency_p95_ms")
        p99 = _metric(self.latency_p99_ms, "latency_p99_ms")
        throughput = _metric(self.verified_per_second, "verified_per_second")
        if not p50 <= p95 <= p99 <= elapsed:
            raise ValueError("latency percentiles must be ordered within elapsed time")
        expected_throughput = self.verified_count / (elapsed / 1_000)
        if not math.isclose(throughput, expected_throughput, rel_tol=1e-9):
            raise ValueError("verified_per_second is inconsistent")
        if self.resource_observation is not None and not isinstance(
            self.resource_observation,
            ResourceObservation,
        ):
            object.__setattr__(
                self,
                "resource_observation",
                ResourceObservation.from_dict(self.resource_observation),
            )
        object.__setattr__(self, "elapsed_ms", elapsed)
        object.__setattr__(self, "latency_p50_ms", p50)
        object.__setattr__(self, "latency_p95_ms", p95)
        object.__setattr__(self, "latency_p99_ms", p99)
        object.__setattr__(self, "verified_per_second", throughput)

    @property
    def verified_rate_ppm(self) -> int:
        return self.verified_count * 1_000_000 // self.attempted_count

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "trial_id": self.trial_id,
            "workload_class": self.workload_class,
            "phase": self.phase,
            "concurrency": self.concurrency,
            "attempted_count": self.attempted_count,
            "verified_count": self.verified_count,
            "failure_count": self.failure_count,
            "elapsed_ms": self.elapsed_ms,
            "latency_p50_ms": self.latency_p50_ms,
            "latency_p95_ms": self.latency_p95_ms,
            "latency_p99_ms": self.latency_p99_ms,
            "verified_per_second": self.verified_per_second,
            "resource_observation": (
                None
                if self.resource_observation is None
                else self.resource_observation.as_dict()
            ),
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    def sha256(self) -> str:
        return hashlib.sha256(self.to_json()).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "ResourceConcurrencyTrial":
        if not isinstance(value, Mapping) or frozenset(value) != _TRIAL_FIELDS:
            raise ValueError("resource concurrency trial has incorrect fields")
        normalized = dict(value)
        if normalized["resource_observation"] is not None:
            normalized["resource_observation"] = ResourceObservation.from_dict(
                normalized["resource_observation"]
            )
        return cls(**normalized)

    @classmethod
    def from_json(cls, data: bytes | str) -> "ResourceConcurrencyTrial":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class ResourceConcurrencyRecommendation:
    """A conservative selection supported by both cold and warm trials."""

    schema_version: int
    workload_class: str
    selected_concurrency: int
    minimum_verified_rate_ppm: int
    maximum_p95_latency_ms: float
    eligible_concurrency: tuple[int, ...]
    rejected: dict[int, str]
    trial_sha256: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION
        ):
            raise ValueError("schema_version is unsupported")
        _bounded_text(self.workload_class, "workload_class")
        _positive_int(
            self.selected_concurrency,
            "selected_concurrency",
            maximum=MAX_BENCHMARK_CONCURRENCY,
        )
        _positive_int(
            self.minimum_verified_rate_ppm,
            "minimum_verified_rate_ppm",
            maximum=1_000_000,
        )
        maximum_p95 = _metric(
            self.maximum_p95_latency_ms,
            "maximum_p95_latency_ms",
            allow_zero=False,
        )
        if not isinstance(self.eligible_concurrency, tuple):
            raise TypeError("eligible_concurrency must be a tuple")
        eligible = tuple(sorted(set(self.eligible_concurrency)))
        if not eligible or self.selected_concurrency not in eligible:
            raise ValueError("selected concurrency must be eligible")
        for value in eligible:
            _positive_int(
                value,
                "eligible concurrency",
                maximum=MAX_BENCHMARK_CONCURRENCY,
            )
        if not isinstance(self.rejected, Mapping):
            raise TypeError("rejected must be an object")
        rejected: dict[int, str] = {}
        for concurrency, reason in self.rejected.items():
            _positive_int(
                concurrency,
                "rejected concurrency",
                maximum=MAX_BENCHMARK_CONCURRENCY,
            )
            rejected[concurrency] = _bounded_text(reason, "rejection reason")
        if set(eligible) & set(rejected):
            raise ValueError("eligible and rejected concurrency cannot overlap")
        if not isinstance(self.trial_sha256, tuple) or not self.trial_sha256:
            raise ValueError("trial_sha256 must be a nonempty tuple")
        hashes = tuple(sorted(set(self.trial_sha256)))
        if any(
            not isinstance(value, str)
            or len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
            for value in hashes
        ):
            raise ValueError("trial_sha256 entries must be lowercase SHA-256")
        object.__setattr__(self, "maximum_p95_latency_ms", maximum_p95)
        object.__setattr__(self, "eligible_concurrency", eligible)
        object.__setattr__(self, "rejected", dict(sorted(rejected.items())))
        object.__setattr__(self, "trial_sha256", hashes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "workload_class": self.workload_class,
            "selected_concurrency": self.selected_concurrency,
            "minimum_verified_rate_ppm": self.minimum_verified_rate_ppm,
            "maximum_p95_latency_ms": self.maximum_p95_latency_ms,
            "eligible_concurrency": list(self.eligible_concurrency),
            "rejected": {
                str(concurrency): reason
                for concurrency, reason in self.rejected.items()
            },
            "trial_sha256": list(self.trial_sha256),
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "ResourceConcurrencyRecommendation":
        if not isinstance(value, Mapping) or frozenset(value) != _RECOMMENDATION_FIELDS:
            raise ValueError("resource concurrency recommendation has incorrect fields")
        eligible = value["eligible_concurrency"]
        rejected = value["rejected"]
        hashes = value["trial_sha256"]
        if not isinstance(eligible, list) or not isinstance(rejected, Mapping) or not isinstance(
            hashes, list
        ):
            raise TypeError("recommendation collections have incorrect types")
        normalized_rejected: dict[int, str] = {}
        for concurrency, reason in rejected.items():
            if (
                not isinstance(concurrency, str)
                or not concurrency.isascii()
                or not concurrency.isdecimal()
                or concurrency.startswith("0")
            ):
                raise ValueError("rejected concurrency keys must be canonical positive decimal strings")
            normalized_rejected[int(concurrency)] = reason
        return cls(
            schema_version=value["schema_version"],
            workload_class=value["workload_class"],
            selected_concurrency=value["selected_concurrency"],
            minimum_verified_rate_ppm=value["minimum_verified_rate_ppm"],
            maximum_p95_latency_ms=value["maximum_p95_latency_ms"],
            eligible_concurrency=tuple(eligible),
            rejected=normalized_rejected,
            trial_sha256=tuple(hashes),
        )

    @classmethod
    def from_json(
        cls,
        data: bytes | str,
    ) -> "ResourceConcurrencyRecommendation":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


class ResourceAdmissionRecovery:
    """Pressure hysteresis below an explicit ceiling, not a learned profile.

    The caller serializes access and binds each instance to one route generation.
    Active work drains normally. Only new dispatches are reduced, and healthy
    observations restore at most one slot per interval; elapsed idle time alone
    never restores capacity. Actual resource admission remains authoritative.
    """

    def __init__(self, ceiling: int) -> None:
        self.ceiling = _positive_int(ceiling, "ceiling", maximum=MAX_BENCHMARK_CONCURRENCY)
        self.limit = self.ceiling
        self.active = 0
        self._pressured = False
        self._recover_after = 0.0

    def observe(self, *, pressured: bool, now: float) -> None:
        if not isinstance(pressured, bool):
            raise TypeError("pressured must be boolean")
        now = _metric(now, "observation time")
        if pressured:
            if not self._pressured:
                self.limit = max(1, self.limit // 2)
            self._pressured = True
            self._recover_after = now + 10.0
        else:
            self._pressured = False
            if self.limit < self.ceiling and now >= self._recover_after:
                self.limit += 1
                self._recover_after = now + 10.0

    def acquire(self) -> bool:
        if self.active >= self.limit:
            return False
        self.active += 1
        return True

    def release(self) -> None:
        if self.active < 1:
            raise RuntimeError("resource admission permit was not owned")
        self.active -= 1


class AdaptiveResourceConcurrencyController:
    """Apply qualified concurrency with explicit pressure/quality degradation."""

    def __init__(
        self,
        recommendation: ResourceConcurrencyRecommendation,
    ) -> None:
        if not isinstance(recommendation, ResourceConcurrencyRecommendation):
            raise TypeError(
                "recommendation must be a ResourceConcurrencyRecommendation"
            )
        self.recommendation = recommendation

    def admission_limit(
        self,
        *,
        active_workload_count: int,
        pressure_state: str,
        recent_verified_rate_ppm: int = 1_000_000,
        recent_throughput_ratio_ppm: int = 1_000_000,
    ) -> int:
        active_workload_count = _non_negative_int(
            active_workload_count,
            "active_workload_count",
            maximum=MAX_BENCHMARK_WORK_ITEMS,
        )
        recent_verified_rate_ppm = _non_negative_int(
            recent_verified_rate_ppm,
            "recent_verified_rate_ppm",
            maximum=1_000_000,
        )
        recent_throughput_ratio_ppm = _non_negative_int(
            recent_throughput_ratio_ppm,
            "recent_throughput_ratio_ppm",
            maximum=1_000_000,
        )
        if pressure_state not in {"within_budget", "at_capacity", "over_budget"}:
            raise ValueError("pressure_state is unsupported")
        target = self.recommendation.selected_concurrency
        if pressure_state == "over_budget":
            target = 1
        elif pressure_state == "at_capacity":
            target = max(1, target // 2)
        if (
            recent_verified_rate_ppm
            < self.recommendation.minimum_verified_rate_ppm
            or recent_throughput_ratio_ppm < 500_000
        ):
            target = 1
        elif recent_throughput_ratio_ppm < 800_000:
            target = max(1, target // 2)
        return max(0, target - active_workload_count)


def select_resource_concurrency(
    trials: Sequence[ResourceConcurrencyTrial],
    *,
    minimum_verified_rate_ppm: int = 1_000_000,
    maximum_p95_latency_ms: float,
) -> ResourceConcurrencyRecommendation:
    """Select the best worst-phase verified throughput; never extrapolate."""

    if isinstance(trials, (str, bytes, bytearray)) or not isinstance(
        trials, Sequence
    ):
        raise TypeError("trials must be a sequence")
    normalized = tuple(
        trial
        if isinstance(trial, ResourceConcurrencyTrial)
        else ResourceConcurrencyTrial.from_dict(trial)
        for trial in trials
    )
    if not normalized:
        raise ValueError("trials must not be empty")
    minimum_verified_rate_ppm = _positive_int(
        minimum_verified_rate_ppm,
        "minimum_verified_rate_ppm",
        maximum=1_000_000,
    )
    maximum_p95_latency_ms = _metric(
        maximum_p95_latency_ms,
        "maximum_p95_latency_ms",
        allow_zero=False,
    )
    workload_classes = {trial.workload_class for trial in normalized}
    if len(workload_classes) != 1:
        raise ValueError("all trials must use one workload_class")
    grouped: dict[int, dict[str, ResourceConcurrencyTrial]] = {}
    for trial in normalized:
        phases = grouped.setdefault(trial.concurrency, {})
        if trial.phase in phases:
            raise ValueError("duplicate cold/warm trial for one concurrency")
        phases[trial.phase] = trial

    eligible: dict[int, float] = {}
    rejected: dict[int, str] = {}
    for concurrency, phases in sorted(grouped.items()):
        if set(phases) != set(BENCHMARK_PHASES):
            rejected[concurrency] = "missing_cold_or_warm_trial"
            continue
        if any(
            trial.verified_rate_ppm < minimum_verified_rate_ppm
            for trial in phases.values()
        ):
            rejected[concurrency] = "verified_rate_below_gate"
            continue
        if any(
            trial.latency_p95_ms > maximum_p95_latency_ms
            for trial in phases.values()
        ):
            rejected[concurrency] = "p95_latency_above_gate"
            continue
        eligible[concurrency] = min(
            trial.verified_per_second for trial in phases.values()
        )
    if not eligible:
        raise ValueError("no concurrency has qualifying cold and warm evidence")
    selected = min(
        eligible,
        key=lambda concurrency: (-eligible[concurrency], concurrency),
    )
    return ResourceConcurrencyRecommendation(
        schema_version=RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION,
        workload_class=next(iter(workload_classes)),
        selected_concurrency=selected,
        minimum_verified_rate_ppm=minimum_verified_rate_ppm,
        maximum_p95_latency_ms=maximum_p95_latency_ms,
        eligible_concurrency=tuple(eligible),
        rejected=rejected,
        trial_sha256=tuple(trial.sha256() for trial in normalized),
    )


def build_resource_concurrency_trial(
    *,
    trial_id: str,
    workload_class: str,
    phase: str,
    concurrency: int,
    latencies_ms: Sequence[float],
    verified_count: int,
    elapsed_ms: float,
    resource_observation: ResourceObservation | None = None,
) -> ResourceConcurrencyTrial:
    """Build exact percentile evidence from one bounded completed trial."""

    if isinstance(latencies_ms, (str, bytes, bytearray)) or not isinstance(
        latencies_ms,
        Sequence,
    ):
        raise TypeError("latencies_ms must be a sequence")
    if not latencies_ms or len(latencies_ms) > MAX_BENCHMARK_WORK_ITEMS:
        raise ValueError("latencies_ms is empty or exceeds its limit")
    ordered = sorted(_metric(value, "latency") for value in latencies_ms)
    verified_count = _non_negative_int(
        verified_count,
        "verified_count",
        maximum=len(ordered),
    )
    elapsed = _metric(elapsed_ms, "elapsed_ms", allow_zero=False)

    def percentile(numerator: int, denominator: int) -> float:
        rank = math.ceil(numerator * len(ordered) / denominator)
        return ordered[max(0, rank - 1)]

    return ResourceConcurrencyTrial(
        schema_version=RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION,
        trial_id=trial_id,
        workload_class=workload_class,
        phase=phase,
        concurrency=concurrency,
        attempted_count=len(ordered),
        verified_count=verified_count,
        failure_count=len(ordered) - verified_count,
        elapsed_ms=elapsed,
        latency_p50_ms=percentile(50, 100),
        latency_p95_ms=percentile(95, 100),
        latency_p99_ms=percentile(99, 100),
        verified_per_second=verified_count / (elapsed / 1_000),
        resource_observation=resource_observation,
    )


__all__ = [
    "RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION",
    "MAX_BENCHMARK_CONCURRENCY",
    "MAX_BENCHMARK_WORK_ITEMS",
    "BENCHMARK_PHASES",
    "ResourceConcurrencyTrial",
    "ResourceConcurrencyRecommendation",
    "AdaptiveResourceConcurrencyController",
    "build_resource_concurrency_trial",
    "select_resource_concurrency",
]
