from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.historical_failure_curriculum import (
    FailureCurriculumConflict,
    FailureCurriculumError,
    HeldOutLeakageError,
    HistoricalFailureCase,
    HistoricalFailureCurriculum,
    HistoricalFailureReplay,
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _case(case_id: str, split: str, fixture: bytes) -> HistoricalFailureCase:
    return HistoricalFailureCase(
        1,
        case_id,
        split,
        _hash(f"trajectory:{case_id}"),
        (_hash(f"failure:{case_id}"),),
        _hash(f"repair:{case_id}"),
        hashlib.sha256(fixture).hexdigest(),
        1,
    )


def test_frozen_splits_block_training_leakage_and_provenance_reuse(tmp_path: Path):
    curriculum = HistoricalFailureCurriculum(tmp_path)
    development_fixture = b'{"case":"development"}'
    held_out_fixture = b'{"case":"held-out"}'
    development = _case("failure-development", "development", development_fixture)
    held_out = _case("failure-held-out", "held_out", held_out_fixture)
    curriculum.admit(development, development_fixture)
    curriculum.admit(held_out, held_out_fixture)

    assert curriculum.load_fixture(
        development.case_id,
        purpose="training",
        consumer_id="candidate-builder",
        observed_at_ns=2,
    ) == (development, development_fixture)
    assert curriculum.load_fixture(
        held_out.case_id,
        purpose="evaluation",
        consumer_id="independent-evaluator",
        observed_at_ns=3,
    ) == (held_out, held_out_fixture)
    with pytest.raises(HeldOutLeakageError, match="cannot be used for training"):
        curriculum.load_fixture(
            held_out.case_id,
            purpose="training",
            consumer_id="candidate-builder",
            observed_at_ns=4,
        )
    with pytest.raises(HeldOutLeakageError, match="held-out evidence"):
        curriculum.assert_training_provenance_clean(
            (held_out.source_trajectory_sha256,)
        )
    curriculum.assert_training_provenance_clean(
        (development.source_trajectory_sha256,)
    )

    reused = HistoricalFailureCase(
        **{
            **_case("another-case", "development", b"another").__dict__,
            "failure_evidence_sha256": held_out.failure_evidence_sha256,
        }
    )
    with pytest.raises(FailureCurriculumConflict, match="provenance"):
        curriculum.admit(reused, b"another")


def test_passing_historical_replays_are_exact_complete_and_restartable(tmp_path: Path):
    curriculum = HistoricalFailureCurriculum(tmp_path)
    case_ids = []
    for index in range(3):
        fixture = f'{{"case":{index}}}'.encode()
        case = _case(f"failure-{index}", "held_out", fixture)
        curriculum.admit(case, fixture)
        curriculum.load_fixture(
            case.case_id,
            purpose="evaluation",
            consumer_id="independent-evaluator",
            observed_at_ns=10 + index,
        )
        replay = HistoricalFailureReplay(
            1,
            f"replay-{index}",
            case.case_id,
            "planner-candidate",
            "independent-evaluator",
            True,
            (_hash(f"result:{index}"),),
            20 + index,
        )
        assert curriculum.record_replay(replay) == (replay, False)
        assert curriculum.record_replay(replay) == (replay, True)
        case_ids.append(case.case_id)

    restarted = HistoricalFailureCurriculum(tmp_path)
    replays = restarted.require_passing_replays("planner-candidate", case_ids)
    assert tuple(item.case_id for item in replays) == tuple(sorted(case_ids))
    with pytest.raises(FailureCurriculumError, match="no passing replay"):
        restarted.require_passing_replays(
            "another-policy", (case_ids[0],)
        )
    assert len(restarted.split_manifest_sha256("held_out")) == 64


def test_fixture_mutation_and_replay_identity_collision_fail_closed(tmp_path: Path):
    curriculum = HistoricalFailureCurriculum(tmp_path)
    fixture = b'{"case":"immutable"}'
    case = _case("failure-immutable", "held_out", fixture)
    curriculum.admit(case, fixture)
    path = curriculum.content_root / case.replay_fixture_sha256
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    path.write_bytes(b"mutated")
    with pytest.raises(FailureCurriculumError, match="hash mismatch"):
        curriculum.load_fixture(
            case.case_id,
            purpose="evaluation",
            consumer_id="independent-evaluator",
            observed_at_ns=2,
        )

    clean_root = tmp_path / "clean"
    clean = HistoricalFailureCurriculum(clean_root)
    clean.admit(case, fixture)
    clean.load_fixture(
        case.case_id,
        purpose="evaluation",
        consumer_id="independent-evaluator",
        observed_at_ns=2,
    )
    replay = HistoricalFailureReplay(
        1,
        "replay-1",
        case.case_id,
        "planner-candidate",
        "independent-evaluator",
        True,
        (_hash("result"),),
        3,
    )
    clean.record_replay(replay)
    collision = HistoricalFailureReplay(
        **{**replay.__dict__, "passed": False}
    )
    with pytest.raises(FailureCurriculumConflict, match="replay ID"):
        clean.record_replay(collision)


def test_failure_curriculum_contracts_validate(tmp_path: Path):
    fixture = b"fixture"
    case = _case("schema-case", "development", fixture)
    replay = HistoricalFailureReplay(
        1,
        "schema-replay",
        case.case_id,
        "planner-candidate",
        "evaluator",
        True,
        (_hash("result"),),
        2,
    )
    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/historical-failure-curriculum.schema.json"
        ).read_text()
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate(case.as_dict())
    validator.validate(replay.as_dict())


def test_curriculum_rejects_bool_schema_version_and_dict_evidence_hashes():
    fixture = b"fixture"
    case_dict = _case("bool-case", "development", fixture).as_dict()
    with pytest.raises(ValueError, match="schema_version"):
        HistoricalFailureCase.from_dict({**case_dict, "schema_version": True})
    with pytest.raises(TypeError, match="array"):
        HistoricalFailureCase.from_dict(
            {**case_dict, "failure_evidence_sha256": {_hash("x"): 1}}
        )

    replay_dict = HistoricalFailureReplay(
        1,
        "bool-replay",
        "bool-case",
        "planner-candidate",
        "evaluator",
        True,
        (_hash("result"),),
        2,
    ).as_dict()
    with pytest.raises(ValueError, match="schema_version"):
        HistoricalFailureReplay.from_dict({**replay_dict, "schema_version": True})
    with pytest.raises(TypeError, match="array"):
        HistoricalFailureReplay.from_dict(
            {**replay_dict, "evidence_sha256": {_hash("result"): 1}}
        )
