"""Frozen held-out, paired statistical gates for learned harness artifacts."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any


POLICY_EVALUATION_SCHEMA_VERSION = 1
POLICY_OUTCOME_SCHEMA_VERSION = 2
MIN_HELD_OUT_POLICY_CASES = 20
MAX_HELD_OUT_POLICY_CASES = 10_000
MAX_POLICY_EVIDENCE_HASHES = 256
POLICY_ARTIFACT_TYPES = (
    "context_policy",
    "model_policy",
    "planner_policy",
    "routing_policy",
    "skill",
)
POLICY_EVALUATION_REASONS = (
    "acceptance_regression",
    "benefit_not_statistically_credible",
    "candidate_not_better",
    "held_out_gate_passed",
    "independent_review_rejected",
    "insufficient_non_tied_pairs",
    "quality_regression",
)

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


class PolicyEvaluationError(RuntimeError):
    """Raised when held-out evaluation evidence is incomplete or inconsistent."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _metric(value: Any, field: str, *, maximum: int = 2**63 - 1) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= maximum
    ):
        raise ValueError(f"{field} is outside its metric bound")
    return value


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def held_out_case_manifest_sha256(case_ids: Sequence[str]) -> str:
    if isinstance(case_ids, (str, bytes, bytearray)) or not isinstance(
        case_ids, Sequence
    ):
        raise TypeError("case_ids must be an array")
    normalized = tuple(sorted(_identifier(item, "case_id") for item in case_ids))
    if len(normalized) != len(set(normalized)):
        raise ValueError("case_ids contains duplicates")
    return hashlib.sha256(
        json.dumps(normalized, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _hashes(value: Sequence[str]) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError("evidence_sha256 must be an array")
    result = tuple(sorted(_sha256(item, "evidence_sha256") for item in value))
    if (
        not result
        or len(result) > MAX_POLICY_EVIDENCE_HASHES
        or len(result) != len(set(result))
    ):
        raise ValueError("evidence_sha256 is empty, oversized, or duplicated")
    return result


def policy_result_manifest_sha256(results: Sequence["PolicyCaseResult"]) -> str:
    """Hash a complete, canonically ordered policy-result manifest."""

    if isinstance(results, (str, bytes, bytearray)) or not isinstance(
        results, Sequence
    ):
        raise TypeError("policy results must be an array")
    if not results or len(results) > MAX_HELD_OUT_POLICY_CASES:
        raise ValueError("policy result manifest is outside its case bound")
    ordered: list[PolicyCaseResult] = []
    seen: set[str] = set()
    for item in results:
        if not isinstance(item, PolicyCaseResult):
            raise TypeError("policy result contains an invalid value")
        if item.case_id in seen:
            raise ValueError("policy result manifest contains a duplicate case")
        seen.add(item.case_id)
        ordered.append(item)
    ordered.sort(key=lambda item: item.case_id)
    return hashlib.sha256(
        _canonical_json({"results": [item.as_dict() for item in ordered]})
    ).hexdigest()


@dataclass(frozen=True)
class HeldOutPolicyGate:
    schema_version: int
    gate_id: str
    artifact_type: str
    baseline_artifact_id: str
    candidate_artifact_id: str
    proposer_id: str
    evaluator_id: str
    reviewer_id: str
    case_ids: tuple[str, ...]
    case_manifest_sha256: str
    held_out_fixture_sha256: str
    minimum_non_tied_pairs: int
    alpha_millionths: int
    quality_regression_tolerance_micros: int
    minimum_speed_improvement_millionths: int
    minimum_cost_improvement_millionths: int
    created_at_ns: int

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != POLICY_EVALUATION_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in (
            "gate_id",
            "baseline_artifact_id",
            "candidate_artifact_id",
            "proposer_id",
            "evaluator_id",
            "reviewer_id",
        ):
            _identifier(getattr(self, field), field)
        if self.artifact_type not in POLICY_ARTIFACT_TYPES:
            raise ValueError("artifact_type is unsupported")
        if self.baseline_artifact_id == self.candidate_artifact_id:
            raise ValueError("candidate must differ from baseline")
        if len({self.proposer_id, self.evaluator_id, self.reviewer_id}) != 3:
            raise ValueError("proposer, evaluator, and reviewer must be independent")
        if isinstance(self.case_ids, (str, bytes, bytearray)) or not isinstance(self.case_ids, Sequence):
            raise TypeError("case_ids must be an array")
        if not MIN_HELD_OUT_POLICY_CASES <= len(self.case_ids) <= MAX_HELD_OUT_POLICY_CASES:
            raise ValueError("held-out case count or uniqueness is invalid")
        normalized_cases = tuple(sorted(_identifier(item, "case_id") for item in self.case_ids))
        if (
            not MIN_HELD_OUT_POLICY_CASES
            <= len(normalized_cases)
            <= MAX_HELD_OUT_POLICY_CASES
            or len(normalized_cases) != len(set(normalized_cases))
        ):
            raise ValueError("held-out case count or uniqueness is invalid")
        object.__setattr__(self, "case_ids", normalized_cases)
        _sha256(self.case_manifest_sha256, "case_manifest_sha256")
        if self.case_manifest_sha256 != held_out_case_manifest_sha256(normalized_cases):
            raise ValueError("case manifest hash differs from frozen case IDs")
        _sha256(self.held_out_fixture_sha256, "held_out_fixture_sha256")
        if (
            isinstance(self.minimum_non_tied_pairs, bool)
            or not isinstance(self.minimum_non_tied_pairs, int)
            or not MIN_HELD_OUT_POLICY_CASES
            <= self.minimum_non_tied_pairs
            <= len(normalized_cases)
        ):
            raise ValueError("minimum_non_tied_pairs is outside its bound")
        _metric(self.alpha_millionths, "alpha_millionths", maximum=1_000_000)
        if self.alpha_millionths < 1:
            raise ValueError("alpha_millionths must be positive")
        _metric(
            self.quality_regression_tolerance_micros,
            "quality_regression_tolerance_micros",
            maximum=1_000_000,
        )
        for field in (
            "minimum_speed_improvement_millionths",
            "minimum_cost_improvement_millionths",
        ):
            _metric(getattr(self, field), field, maximum=1_000_000)
        if (
            self.minimum_speed_improvement_millionths == 0
            and self.minimum_cost_improvement_millionths == 0
        ):
            raise ValueError("a performance improvement floor is required")
        if isinstance(self.created_at_ns, bool) or not isinstance(
            self.created_at_ns, int
        ) or self.created_at_ns < 1:
            raise ValueError("created_at_ns must be positive")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "gate_id": self.gate_id,
            "artifact_type": self.artifact_type,
            "baseline_artifact_id": self.baseline_artifact_id,
            "candidate_artifact_id": self.candidate_artifact_id,
            "proposer_id": self.proposer_id,
            "evaluator_id": self.evaluator_id,
            "reviewer_id": self.reviewer_id,
            "case_ids": list(self.case_ids),
            "case_manifest_sha256": self.case_manifest_sha256,
            "held_out_fixture_sha256": self.held_out_fixture_sha256,
            "minimum_non_tied_pairs": self.minimum_non_tied_pairs,
            "alpha_millionths": self.alpha_millionths,
            "quality_regression_tolerance_micros": (
                self.quality_regression_tolerance_micros
            ),
            "minimum_speed_improvement_millionths": (
                self.minimum_speed_improvement_millionths
            ),
            "minimum_cost_improvement_millionths": (
                self.minimum_cost_improvement_millionths
            ),
            "created_at_ns": self.created_at_ns,
        }


@dataclass(frozen=True)
class PolicyCaseResult:
    schema_version: int
    gate_id: str
    case_id: str
    policy_artifact_id: str
    evaluator_id: str
    accepted: bool
    quality_micros: int
    elapsed_us: int
    provider_cost_microunits: int
    peak_memory_bytes: int
    evidence_sha256: tuple[str, ...]
    observed_at_ns: int

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != POLICY_EVALUATION_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("gate_id", "case_id", "policy_artifact_id", "evaluator_id"):
            _identifier(getattr(self, field), field)
        if not isinstance(self.accepted, bool):
            raise TypeError("accepted must be boolean")
        _metric(self.quality_micros, "quality_micros", maximum=1_000_000)
        for field in ("elapsed_us", "provider_cost_microunits", "peak_memory_bytes"):
            _metric(getattr(self, field), field)
        object.__setattr__(self, "evidence_sha256", _hashes(self.evidence_sha256))
        if isinstance(self.observed_at_ns, bool) or not isinstance(
            self.observed_at_ns, int
        ) or self.observed_at_ns < 1:
            raise ValueError("observed_at_ns must be positive")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "gate_id": self.gate_id,
            "case_id": self.case_id,
            "policy_artifact_id": self.policy_artifact_id,
            "evaluator_id": self.evaluator_id,
            "accepted": self.accepted,
            "quality_micros": self.quality_micros,
            "elapsed_us": self.elapsed_us,
            "provider_cost_microunits": self.provider_cost_microunits,
            "peak_memory_bytes": self.peak_memory_bytes,
            "evidence_sha256": list(self.evidence_sha256),
            "observed_at_ns": self.observed_at_ns,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


@dataclass(frozen=True)
class PolicyGateReview:
    schema_version: int
    gate_id: str
    candidate_artifact_id: str
    reviewer_id: str
    approved: bool
    baseline_results_sha256: str
    candidate_results_sha256: str
    evidence_sha256: str
    observed_at_ns: int

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != POLICY_EVALUATION_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("gate_id", "candidate_artifact_id", "reviewer_id"):
            _identifier(getattr(self, field), field)
        if not isinstance(self.approved, bool):
            raise TypeError("approved must be boolean")
        _sha256(self.baseline_results_sha256, "baseline_results_sha256")
        _sha256(self.candidate_results_sha256, "candidate_results_sha256")
        _sha256(self.evidence_sha256, "evidence_sha256")
        if isinstance(self.observed_at_ns, bool) or not isinstance(
            self.observed_at_ns, int
        ) or self.observed_at_ns < 1:
            raise ValueError("observed_at_ns must be positive")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "gate_id": self.gate_id,
            "candidate_artifact_id": self.candidate_artifact_id,
            "reviewer_id": self.reviewer_id,
            "approved": self.approved,
            "baseline_results_sha256": self.baseline_results_sha256,
            "candidate_results_sha256": self.candidate_results_sha256,
            "evidence_sha256": self.evidence_sha256,
            "observed_at_ns": self.observed_at_ns,
        }


@dataclass(frozen=True)
class PolicyEvaluationOutcome:
    schema_version: int
    gate_id: str
    baseline_artifact_id: str
    candidate_artifact_id: str
    case_count: int
    wins: int
    losses: int
    ties: int
    acceptance_regressions: int
    quality_regressions: int
    baseline_accepted_count: int
    candidate_accepted_count: int
    baseline_mean_quality_micros: int
    candidate_mean_quality_micros: int
    one_sided_sign_p_millionths: int
    passed: bool
    reason: str
    case_evidence_sha256: tuple[str, ...]
    review: PolicyGateReview
    completed_at_ns: int
    gate_sha256: str | None = None

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version not in (1, POLICY_OUTCOME_SCHEMA_VERSION):
            raise ValueError("schema_version is unsupported")
        if self.schema_version == POLICY_OUTCOME_SCHEMA_VERSION:
            _sha256(self.gate_sha256, "gate_sha256")
        elif self.gate_sha256 is not None:
            raise ValueError("legacy outcome cannot claim exact gate binding")
        for field in ("gate_id", "baseline_artifact_id", "candidate_artifact_id"):
            _identifier(getattr(self, field), field)
        for field in (
            "case_count",
            "wins",
            "losses",
            "ties",
            "acceptance_regressions",
            "quality_regressions",
            "baseline_accepted_count",
            "candidate_accepted_count",
        ):
            _metric(getattr(self, field), field, maximum=MAX_HELD_OUT_POLICY_CASES)
        if self.case_count < MIN_HELD_OUT_POLICY_CASES:
            raise ValueError("case_count is below the held-out minimum")
        for field in (
            "baseline_mean_quality_micros",
            "candidate_mean_quality_micros",
            "one_sided_sign_p_millionths",
        ):
            _metric(getattr(self, field), field, maximum=1_000_000)
        if self.wins + self.losses + self.ties != self.case_count:
            raise ValueError("win/loss/tie counts differ from case_count")
        for field in (
            "acceptance_regressions",
            "quality_regressions",
            "baseline_accepted_count",
            "candidate_accepted_count",
        ):
            if getattr(self, field) > self.case_count:
                raise ValueError(f"{field} exceeds case_count")
        if not isinstance(self.passed, bool):
            raise TypeError("passed must be boolean")
        if self.reason not in POLICY_EVALUATION_REASONS:
            raise ValueError("policy evaluation reason is unsupported")
        if self.passed != (self.reason == "held_out_gate_passed"):
            raise ValueError("policy evaluation pass state differs from reason")
        object.__setattr__(self, "case_evidence_sha256", _hashes(self.case_evidence_sha256))
        if len(self.case_evidence_sha256) != 2:
            raise ValueError("policy evaluation requires two result manifests")
        if not isinstance(self.review, PolicyGateReview):
            raise TypeError("review must be a PolicyGateReview")
        if (
            self.review.gate_id != self.gate_id
            or self.review.candidate_artifact_id != self.candidate_artifact_id
            or frozenset(
                (
                    self.review.baseline_results_sha256,
                    self.review.candidate_results_sha256,
                )
            )
            != frozenset(self.case_evidence_sha256)
        ):
            raise ValueError("policy review differs from outcome evidence")
        if isinstance(self.completed_at_ns, bool) or not isinstance(
            self.completed_at_ns, int
        ) or self.completed_at_ns < 1:
            raise ValueError("completed_at_ns must be positive")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "gate_id": self.gate_id,
            "baseline_artifact_id": self.baseline_artifact_id,
            "candidate_artifact_id": self.candidate_artifact_id,
            "case_count": self.case_count,
            "wins": self.wins,
            "losses": self.losses,
            "ties": self.ties,
            "acceptance_regressions": self.acceptance_regressions,
            "quality_regressions": self.quality_regressions,
            "baseline_accepted_count": self.baseline_accepted_count,
            "candidate_accepted_count": self.candidate_accepted_count,
            "baseline_mean_quality_micros": self.baseline_mean_quality_micros,
            "candidate_mean_quality_micros": self.candidate_mean_quality_micros,
            "one_sided_sign_p_millionths": self.one_sided_sign_p_millionths,
            "passed": self.passed,
            "reason": self.reason,
            "case_evidence_sha256": list(self.case_evidence_sha256),
            "review": self.review.as_dict(),
            "completed_at_ns": self.completed_at_ns,
            **({"gate_sha256": self.gate_sha256} if self.schema_version == 2 else {}),
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


def validate_policy_gate_binding(gate: HeldOutPolicyGate, outcome: PolicyEvaluationOutcome) -> None:
    """Require a new evaluation's exact frozen gate; legacy bytes remain historical."""
    if (outcome.schema_version != POLICY_OUTCOME_SCHEMA_VERSION
            or outcome.gate_sha256 != hashlib.sha256(_canonical_json(gate.as_dict())).hexdigest()):
        raise PolicyEvaluationError("held-out outcome lacks exact frozen gate binding")
    if (outcome.gate_id != gate.gate_id
            or outcome.baseline_artifact_id != gate.baseline_artifact_id
            or outcome.candidate_artifact_id != gate.candidate_artifact_id
            or outcome.review.reviewer_id != gate.reviewer_id
            or outcome.case_count != len(gate.case_ids)):
        raise PolicyEvaluationError("held-out outcome identity differs from frozen gate")
    p_value = _sign_test_p_millionths(outcome.wins, outcome.losses)
    if (outcome.one_sided_sign_p_millionths != p_value
            or outcome.passed and (not outcome.review.approved
                or outcome.acceptance_regressions or outcome.quality_regressions
                or outcome.wins + outcome.losses < gate.minimum_non_tied_pairs
                or outcome.wins <= outcome.losses or p_value > gate.alpha_millionths)):
        raise PolicyEvaluationError("held-out outcome decision differs from frozen gate")


def _improvement_millionths(baseline: int, candidate: int) -> int:
    if baseline <= 0 or candidate >= baseline:
        return 0
    return ((baseline - candidate) * 1_000_000) // baseline


def _sign_test_p_millionths(wins: int, losses: int) -> int:
    non_ties = wins + losses
    if non_ties == 0 or wins <= losses:
        return 1_000_000
    numerator = sum(math.comb(non_ties, value) for value in range(wins, non_ties + 1))
    probability = Fraction(numerator, 2**non_ties)
    return min(1_000_000, math.ceil(probability * 1_000_000))


class HeldOutPolicyEvaluator:
    """Compare exact paired results; quality non-regression precedes speed/cost."""

    @staticmethod
    def evaluate(
        gate: HeldOutPolicyGate,
        baseline_results: Sequence[PolicyCaseResult],
        candidate_results: Sequence[PolicyCaseResult],
        review: PolicyGateReview,
        *,
        completed_at_ns: int,
    ) -> PolicyEvaluationOutcome:
        if not isinstance(gate, HeldOutPolicyGate):
            raise TypeError("gate must be a HeldOutPolicyGate")
        if not isinstance(review, PolicyGateReview):
            raise TypeError("review must be a PolicyGateReview")
        if (
            review.gate_id != gate.gate_id
            or review.candidate_artifact_id != gate.candidate_artifact_id
            or review.reviewer_id != gate.reviewer_id
        ):
            raise PolicyEvaluationError("review identity differs from held-out gate")
        baseline = HeldOutPolicyEvaluator._results(
            gate, baseline_results, gate.baseline_artifact_id
        )
        candidate = HeldOutPolicyEvaluator._results(
            gate, candidate_results, gate.candidate_artifact_id
        )
        baseline_manifest = policy_result_manifest_sha256(tuple(baseline.values()))
        candidate_manifest = policy_result_manifest_sha256(tuple(candidate.values()))
        if (
            review.baseline_results_sha256 != baseline_manifest
            or review.candidate_results_sha256 != candidate_manifest
        ):
            raise PolicyEvaluationError("independent review does not bind exact results")
        wins = losses = ties = 0
        acceptance_regressions = quality_regressions = 0
        for case_id in gate.case_ids:
            before = baseline[case_id]
            after = candidate[case_id]
            if before.accepted and not after.accepted:
                acceptance_regressions += 1
                losses += 1
                continue
            if after.accepted and not before.accepted:
                wins += 1
                continue
            if not before.accepted and not after.accepted:
                # A faster or cheaper failure is never evidence of improvement.
                ties += 1
                continue
            quality_delta = after.quality_micros - before.quality_micros
            tolerance = gate.quality_regression_tolerance_micros
            if quality_delta < -tolerance:
                quality_regressions += 1
                losses += 1
                continue
            if quality_delta > tolerance:
                wins += 1
                continue
            speed = _improvement_millionths(before.elapsed_us, after.elapsed_us)
            reverse_speed = _improvement_millionths(after.elapsed_us, before.elapsed_us)
            # A zero floor disables that dimension; no improvement is not a win.
            speed_floor = gate.minimum_speed_improvement_millionths
            if speed_floor > 0 and speed >= speed_floor:
                wins += 1
                continue
            if speed_floor > 0 and reverse_speed >= speed_floor:
                losses += 1
                continue
            cost = _improvement_millionths(
                before.provider_cost_microunits,
                after.provider_cost_microunits,
            )
            reverse_cost = _improvement_millionths(
                after.provider_cost_microunits,
                before.provider_cost_microunits,
            )
            cost_floor = gate.minimum_cost_improvement_millionths
            if cost_floor > 0 and cost >= cost_floor:
                wins += 1
            elif cost_floor > 0 and reverse_cost >= cost_floor:
                losses += 1
            else:
                ties += 1

        non_ties = wins + losses
        p_value = _sign_test_p_millionths(wins, losses)
        baseline_quality = sum(item.quality_micros for item in baseline.values()) // len(
            gate.case_ids
        )
        candidate_quality = sum(item.quality_micros for item in candidate.values()) // len(
            gate.case_ids
        )
        baseline_accepted = sum(item.accepted for item in baseline.values())
        candidate_accepted = sum(item.accepted for item in candidate.values())
        if not review.approved:
            reason = "independent_review_rejected"
        elif acceptance_regressions:
            reason = "acceptance_regression"
        elif quality_regressions:
            reason = "quality_regression"
        elif non_ties < gate.minimum_non_tied_pairs:
            reason = "insufficient_non_tied_pairs"
        elif wins <= losses:
            reason = "candidate_not_better"
        elif p_value > gate.alpha_millionths:
            reason = "benefit_not_statistically_credible"
        else:
            reason = "held_out_gate_passed"
        passed = reason == "held_out_gate_passed"
        evidence = (baseline_manifest, candidate_manifest)
        return PolicyEvaluationOutcome(
            POLICY_OUTCOME_SCHEMA_VERSION,
            gate.gate_id,
            gate.baseline_artifact_id,
            gate.candidate_artifact_id,
            len(gate.case_ids),
            wins,
            losses,
            ties,
            acceptance_regressions,
            quality_regressions,
            baseline_accepted,
            candidate_accepted,
            baseline_quality,
            candidate_quality,
            p_value,
            passed,
            reason,
            evidence,
            review,
            completed_at_ns,
            hashlib.sha256(_canonical_json(gate.as_dict())).hexdigest(),
        )

    @staticmethod
    def _results(
        gate: HeldOutPolicyGate,
        values: Sequence[PolicyCaseResult],
        policy_artifact_id: str,
    ) -> dict[str, PolicyCaseResult]:
        if isinstance(values, (str, bytes, bytearray)) or not isinstance(
            values, Sequence
        ):
            raise TypeError("policy results must be an array")
        result: dict[str, PolicyCaseResult] = {}
        for item in values:
            if not isinstance(item, PolicyCaseResult):
                raise TypeError("policy result contains an invalid value")
            if (
                item.gate_id != gate.gate_id
                or item.policy_artifact_id != policy_artifact_id
                or item.evaluator_id != gate.evaluator_id
            ):
                raise PolicyEvaluationError("policy result identity differs from gate")
            if item.case_id in result:
                raise PolicyEvaluationError("policy results contain a duplicate case")
            result[item.case_id] = item
        if tuple(sorted(result)) != gate.case_ids:
            raise PolicyEvaluationError("policy results differ from frozen case set")
        return result


__all__ = [
    "MAX_HELD_OUT_POLICY_CASES",
    "MAX_POLICY_EVIDENCE_HASHES",
    "MIN_HELD_OUT_POLICY_CASES",
    "POLICY_ARTIFACT_TYPES",
    "POLICY_EVALUATION_REASONS",
    "POLICY_EVALUATION_SCHEMA_VERSION",
    "HeldOutPolicyEvaluator",
    "HeldOutPolicyGate",
    "PolicyCaseResult",
    "PolicyEvaluationError",
    "PolicyEvaluationOutcome",
    "PolicyGateReview",
    "held_out_case_manifest_sha256",
    "policy_result_manifest_sha256",
]
