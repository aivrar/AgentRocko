"""Canonical composition for leakage-safe, benchmarked learned-artifact promotion."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .historical_failure_curriculum import HistoricalFailureCurriculum
from .learned_artifact_authority import (
    LearnedArtifactAuthority,
    LearnedArtifactRecord,
)
from .policy_evaluation import HeldOutPolicyGate, PolicyEvaluationOutcome


@dataclass(frozen=True)
class BenchmarkedQualificationReceipt:
    artifact: LearnedArtifactRecord
    required_failure_case_ids: tuple[str, ...]
    replay_sha256: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.artifact, LearnedArtifactRecord):
            raise TypeError("artifact must be a LearnedArtifactRecord")
        if self.artifact.status != "qualified":
            raise ValueError("qualification receipt requires a qualified artifact")
        if not self.required_failure_case_ids or not self.replay_sha256:
            raise ValueError("qualification receipt requires historical replays")
        if len(self.required_failure_case_ids) != len(self.replay_sha256):
            raise ValueError("historical case and replay counts differ")


class BenchmarkedLearningAuthority:
    """Join candidate provenance, historical replay, and held-out qualification."""

    def __init__(
        self,
        artifacts: LearnedArtifactAuthority,
        curriculum: HistoricalFailureCurriculum,
    ) -> None:
        if not isinstance(artifacts, LearnedArtifactAuthority):
            raise TypeError("artifacts must be a LearnedArtifactAuthority")
        if not isinstance(curriculum, HistoricalFailureCurriculum):
            raise TypeError("curriculum must be a HistoricalFailureCurriculum")
        self.artifacts = artifacts
        self.curriculum = curriculum

    def propose_candidate(self, **values: Any) -> tuple[LearnedArtifactRecord, bool]:
        provenance = values.get("provenance_sha256")
        if not isinstance(provenance, Sequence) or isinstance(
            provenance, (str, bytes, bytearray)
        ):
            raise TypeError("provenance_sha256 must be an array")
        self.curriculum.assert_training_provenance_clean(provenance)
        return self.artifacts.propose(**values)

    def qualify_candidate(
        self,
        artifact_id: str,
        gate: HeldOutPolicyGate,
        outcome: PolicyEvaluationOutcome,
        *,
        required_failure_case_ids: Sequence[str],
        observed_at_ns: int,
    ) -> BenchmarkedQualificationReceipt:
        if isinstance(required_failure_case_ids, (str, bytes, bytearray)) or not isinstance(
            required_failure_case_ids, Sequence
        ):
            raise TypeError("required_failure_case_ids must be an array")
        case_ids = tuple(sorted(required_failure_case_ids))
        if not case_ids or len(case_ids) != len(set(case_ids)):
            raise ValueError("required historical failure cases are empty or duplicated")
        replays = self.curriculum.require_passing_replays(artifact_id, case_ids)
        if any(item.evaluator_id != gate.evaluator_id for item in replays):
            raise ValueError("historical failure evaluator differs from held-out gate")
        replay_values = tuple(item.as_dict() for item in replays)
        artifact = self.artifacts.qualify(
            artifact_id,
            gate,
            outcome,
            regression_evidence=replay_values,
            observed_at_ns=observed_at_ns,
        )
        return BenchmarkedQualificationReceipt(
            artifact,
            case_ids,
            tuple(item.sha256() for item in replays),
        )


__all__ = ["BenchmarkedLearningAuthority", "BenchmarkedQualificationReceipt"]
