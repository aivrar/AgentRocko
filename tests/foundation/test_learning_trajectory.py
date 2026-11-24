from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.learning_trajectory import (
    LearningTrajectory,
    LearningTrajectoryConflict,
    LearningTrajectoryNormalizer,
    LearningTrajectoryStep,
    LearningTrajectoryStore,
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _step(sequence: int = 1, *, cost: int = 7) -> LearningTrajectoryStep:
    return LearningTrajectoryStep(
        1,
        f"step-{sequence}",
        sequence,
        "tool.execute",
        _hash(f"action-{sequence}"),
        "completed",
        (_hash(f"evidence-{sequence}"),),
        100,
        20,
        4096,
        0,
        5,
        cost,
        False,
        0,
    )


def _trajectory(trajectory_id: str = "trajectory-1") -> LearningTrajectory:
    return LearningTrajectoryNormalizer.normalize(
        trajectory_id=trajectory_id,
        fixture_id="fixture-held-out-1",
        split="held_out",
        workload_kind="repository",
        session_id="session-1",
        operation_id="operation-1",
        capsule_id="capsule-worker",
        build_id="build-1",
        policy_artifact_id="policy-baseline",
        policy_revision=1,
        source_event_sha256=(_hash("event"),),
        artifact_sha256=(_hash("artifact"),),
        steps=(_step(),),
        outcome="completed",
        accepted=True,
        quality_micros=900_000,
        elapsed_us=150,
        user_acceptance="accepted",
        reviewer_ids=("reviewer-1",),
        started_at_ns=1,
        completed_at_ns=2,
    )


def test_normalized_trajectory_is_content_free_strict_and_schema_valid():
    trajectory = _trajectory()
    assert trajectory.provider_cost_microunits == 7
    assert trajectory.steps[0].sequence == 1
    assert LearningTrajectory.from_dict(trajectory.as_dict()) == trajectory
    serialized = json.dumps(trajectory.as_dict(), sort_keys=True)
    assert "prompt" not in serialized
    assert "result_inline" not in serialized

    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/learning-trajectory.schema.json"
        ).read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(trajectory.as_dict())


def test_normalizer_rejects_noncontiguous_steps_and_cost_disagreement():
    value = _trajectory().as_dict()
    value["steps"][0]["sequence"] = 2
    with pytest.raises(ValueError, match="contiguous"):
        LearningTrajectory.from_dict(value)

    value = _trajectory().as_dict()
    value["provider_cost_microunits"] = 8
    with pytest.raises(ValueError, match="differs from its steps"):
        LearningTrajectory.from_dict(value)


def test_store_is_immutable_replayable_and_hash_verified(tmp_path: Path):
    store = LearningTrajectoryStore(tmp_path / "learning.sqlite3")
    trajectory = _trajectory()
    assert store.record(trajectory) == (trajectory, False)
    assert store.record(trajectory) == (trajectory, True)
    assert store.load(trajectory.trajectory_id) == trajectory
    assert store.list_ids(split="held_out") == (trajectory.trajectory_id,)
    assert store.integrity_check() == {"trajectory_count": 1}
    assert store.count() == 1
    assert store.count(split="held_out") == 1
    assert store.count(split="production") == 0

    changed = LearningTrajectory.from_dict(
        {**trajectory.as_dict(), "quality_micros": 899_999}
    )
    with pytest.raises(LearningTrajectoryConflict):
        store.record(changed)

    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute(
            "UPDATE learning_trajectories SET record_json=? WHERE trajectory_id=?",
            (b"{}", trajectory.trajectory_id),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(RuntimeError, match="hash mismatch"):
        store.load(trajectory.trajectory_id)


def test_failed_or_rejected_evidence_cannot_claim_acceptance():
    value = _trajectory().as_dict()
    value["outcome"] = "failed"
    with pytest.raises(ValueError, match="only a completed"):
        LearningTrajectory.from_dict(value)

    value = _trajectory().as_dict()
    value["accepted"] = False
    with pytest.raises(ValueError, match="user acceptance"):
        LearningTrajectory.from_dict(value)
