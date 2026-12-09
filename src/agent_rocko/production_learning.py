"""Production capture of content-free model-turn learning trajectories.

The recorder deliberately accepts structural receipts rather than prompts or
model output.  A completed provider call is useful evidence, but it is not
treated as a quality or user-acceptance signal and cannot promote itself.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .learning_trajectory import (
    LearningTrajectory,
    LearningTrajectoryConflict,
    LearningTrajectoryNormalizer,
    LearningTrajectoryStep,
    LearningTrajectoryStore,
)


PRODUCTION_MODEL_TURN_FIXTURE_ID = "production-model-turn-v1"
# Production rows are write-only evidence; only the newest are kept (benchmark splits are never pruned).
MAX_PRODUCTION_TRAJECTORIES = 500


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _canonical_sha256(value: Mapping[str, Any]) -> str:
    return _sha256(
        json.dumps(
            dict(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )


def _required_text(value: Any, field: str, *, maximum: int = 512) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
    ):
        raise ValueError(f"{field} must be bounded nonempty text")
    return value


def _required_sha256(value: Any, field: str) -> str:
    value = _required_text(value, field, maximum=64)
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _metric(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return min(value, 2**63 - 1)


def _opaque(prefix: str, value: str) -> str:
    return f"{prefix}-{_sha256(value.encode('utf-8'))[:40]}"


class ProductionLearningTrajectoryRecorder:
    """Normalize successful ordinary model turns into immutable evidence.

    ``record_completed_turn`` is intentionally explicit instead of accepting a
    generic event dictionary.  This keeps raw prompt/result fields outside the
    API by construction.
    """

    def __init__(
        self,
        database_path: str | Path,
        *,
        max_production_trajectories: int = MAX_PRODUCTION_TRAJECTORIES,
    ) -> None:
        if (
            isinstance(max_production_trajectories, bool)
            or not isinstance(max_production_trajectories, int)
            or max_production_trajectories < 1
        ):
            raise ValueError("max_production_trajectories must be a positive integer")
        self.store = LearningTrajectoryStore(database_path)
        self.max_production_trajectories = max_production_trajectories

    def record_completed_turn(
        self,
        *,
        service_id: str,
        build_id: str,
        instance_id: str,
        session_id: str,
        request_id: str,
        phase: str,
        provider_id: str,
        requested_model: str,
        policy_id: str,
        policy_sha256: str,
        role_id: str,
        selected_skill_ids: tuple[str, ...],
        prompt_sha256: str,
        routing_receipt_sha256: str,
        response_sha256: str,
        started_at_ns: int,
        completed_at_ns: int,
        latency_us: int,
        cpu_time_us: int | None,
        peak_rss_bytes: int | None,
        provider_tokens: int,
    ) -> tuple[LearningTrajectory, bool]:
        service_id = _required_text(service_id, "service_id")
        build_id = _required_text(build_id, "build_id")
        instance_id = _required_text(instance_id, "instance_id")
        session_id = _required_text(session_id, "session_id")
        request_id = _required_text(request_id, "request_id")
        phase = _required_text(phase, "phase", maximum=128)
        provider_id = _required_text(provider_id, "provider_id")
        requested_model = _required_text(requested_model, "requested_model")
        policy_id = _required_text(policy_id, "policy_id")
        role_id = _required_text(role_id, "role_id")
        policy_sha256 = _required_sha256(policy_sha256, "policy_sha256")
        prompt_sha256 = _required_sha256(prompt_sha256, "prompt_sha256")
        routing_receipt_sha256 = _required_sha256(
            routing_receipt_sha256, "routing_receipt_sha256"
        )
        response_sha256 = _required_sha256(response_sha256, "response_sha256")
        if not isinstance(selected_skill_ids, tuple) or any(
            not isinstance(item, str) or not item for item in selected_skill_ids
        ):
            raise TypeError("selected_skill_ids must be a tuple of nonempty text")
        if len(selected_skill_ids) > 256 or len(set(selected_skill_ids)) != len(
            selected_skill_ids
        ):
            raise ValueError("selected_skill_ids exceeds its bound or has duplicates")
        started_at_ns = _metric(started_at_ns, "started_at_ns")
        completed_at_ns = _metric(completed_at_ns, "completed_at_ns")
        if started_at_ns < 1 or completed_at_ns < started_at_ns:
            raise ValueError("model turn timestamps are invalid")
        latency_us = _metric(latency_us, "latency_us")
        cpu_time_us = None if cpu_time_us is None else _metric(cpu_time_us, "cpu_time_us")
        peak_rss_bytes = None if peak_rss_bytes is None else _metric(peak_rss_bytes, "peak_rss_bytes")
        provider_tokens = _metric(provider_tokens, "provider_tokens")

        turn_identity = "\0".join(
            (service_id, build_id, instance_id, session_id, request_id, phase)
        )
        action_sha256 = _canonical_sha256(
            {
                "phase": phase,
                "provider_id": provider_id,
                "requested_model": requested_model,
                "policy_sha256": policy_sha256,
                "role_id": role_id,
                "selected_skill_ids": sorted(selected_skill_ids),
            }
        )
        step = LearningTrajectoryStep(
            2,
            "model-turn",
            1,
            "model.execute",
            action_sha256,
            "completed",
            (response_sha256, routing_receipt_sha256),
            latency_us,
            cpu_time_us,
            peak_rss_bytes,
            0,
            provider_tokens,
            0,
            False,
            0,
        )
        trajectory = LearningTrajectoryNormalizer.normalize(
            trajectory_id=_opaque("live-turn", turn_identity),
            fixture_id=PRODUCTION_MODEL_TURN_FIXTURE_ID,
            split="production",
            workload_kind=f"model-{_opaque('phase', phase)[6:]}",
            session_id=_opaque("session", session_id),
            operation_id=None,
            capsule_id=_opaque("capsule", session_id),
            build_id=_opaque("build", build_id),
            policy_artifact_id=_opaque("policy", policy_id + "\0" + policy_sha256),
            policy_revision=1,
            source_event_sha256=(prompt_sha256, routing_receipt_sha256),
            artifact_sha256=(response_sha256,),
            steps=(step,),
            outcome="completed",
            # Transport completion is not independent quality or user acceptance.
            accepted=False,
            quality_micros=0,
            elapsed_us=max((completed_at_ns - started_at_ns) // 1_000, latency_us),
            user_acceptance="not_observed",
            reviewer_ids=(),
            started_at_ns=started_at_ns,
            completed_at_ns=completed_at_ns,
        )
        try:
            recorded = self.store.record(trajectory)
            self.store.prune_split("production", keep_latest=self.max_production_trajectories)
            return recorded
        except LearningTrajectoryConflict:
            # Replaying an old persisted turn must preserve its v1 bytes. Only
            # the former CPU/RSS attribution and schema version may differ.
            # Every identity, source/result hash and other measurement still
            # has to match; unrelated ID reuse remains an immutable conflict.
            existing = self.store.load(trajectory.trajectory_id)
            if (existing.schema_version != 1 or any(
                    step.cpu_time_us is not None or step.peak_rss_bytes is not None
                    for step in trajectory.steps)):
                raise
            prior = existing.as_dict()
            current = trajectory.as_dict()
            prior["schema_version"] = current["schema_version"]
            for step in prior["steps"]:
                step.update(schema_version=2, cpu_time_us=None, peak_rss_bytes=None)
            if prior != current:
                raise
            return existing, True


__all__ = [
    "MAX_PRODUCTION_TRAJECTORIES",
    "PRODUCTION_MODEL_TURN_FIXTURE_ID",
    "ProductionLearningTrajectoryRecorder",
]
