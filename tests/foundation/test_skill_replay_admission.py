"""Learned skills need real historical receipts even without the benchmark wrapper."""

from dataclasses import replace

import pytest

from agent_rocko.historical_failure_curriculum import HistoricalFailureCurriculum, HistoricalFailureReplay
from agent_rocko.learned_artifact_authority import LearnedArtifactAuthority, LearnedArtifactError
from .test_historical_failure_curriculum import _case
from .test_learned_artifact_authority import _evidence, _hash


@pytest.fixture
def skill_candidate(tmp_path):
    # The outcome is evaluated against the skill gate itself: replacing the gate afterwards would break its binding.
    gate, outcome = _evidence(artifact_type="skill")
    authority = LearnedArtifactAuthority(tmp_path)
    authority.propose(
        artifact_id=gate.baseline_artifact_id, artifact_type="skill", scope_id="bounded-skill",
        version=1, content=b"baseline", proposer_id="bootstrap", provenance_sha256=(_hash("baseline"),),
        baseline_artifact_id=None, created_at_ns=1)
    authority.bootstrap_active(gate.baseline_artifact_id, observed_at_ns=2)
    authority.propose(
        artifact_id=gate.candidate_artifact_id, artifact_type="skill", scope_id="bounded-skill",
        version=2, content=b"candidate", proposer_id=gate.proposer_id,
        provenance_sha256=(_hash("candidate"),), baseline_artifact_id=gate.baseline_artifact_id,
        created_at_ns=3)
    curriculum = HistoricalFailureCurriculum(tmp_path)
    fixture = b'{"case":"prior failure"}'
    case = _case("skill-regression", "held_out", fixture)
    curriculum.admit(case, fixture)
    curriculum.load_fixture(case.case_id, purpose="evaluation", consumer_id=gate.evaluator_id, observed_at_ns=4)
    replay = HistoricalFailureReplay(1, "replay-original", case.case_id, gate.candidate_artifact_id,
                                     gate.evaluator_id, True, (_hash("replay-output"),), 55)
    curriculum.record_replay(replay)
    return authority, curriculum, gate, outcome, replay


@pytest.mark.parametrize("invalid", [
    "omitted", "empty", "unknown", "duplicate", "failed", "foreign_artifact", "foreign_evaluator",
    "altered_evidence", "altered_case", "malformed",
])
def test_direct_skill_qualification_refuses_missing_or_mismatched_replay(skill_candidate, invalid):
    authority, _curriculum, gate, outcome, replay = skill_candidate
    values = [replay.as_dict()]
    if invalid == "empty":
        values = []
    elif invalid == "duplicate":
        values *= 2
    elif invalid == "unknown":
        values[0]["replay_id"] = "unrecorded"
    elif invalid == "failed":
        values[0]["passed"] = False
    elif invalid == "foreign_artifact":
        values[0]["policy_artifact_id"] = "other-candidate"
    elif invalid == "foreign_evaluator":
        values[0]["evaluator_id"] = "other-evaluator"
    elif invalid == "altered_evidence":
        values[0]["evidence_sha256"] = [_hash("invented-proof")]
    elif invalid == "altered_case":
        values[0]["case_id"] = "other-case"
    elif invalid == "malformed":
        values = [{"passed": True}]
    kwargs = {} if invalid == "omitted" else {"regression_evidence": values}
    with pytest.raises(LearnedArtifactError, match="exact passing historical replay evidence"):
        authority.qualify(gate.candidate_artifact_id, gate, outcome, observed_at_ns=60, **kwargs)
    assert authority.state(gate.candidate_artifact_id).status == "shadow"
    assert authority.resolve("skill", "bounded-skill").artifact_id == gate.baseline_artifact_id


def test_exact_skill_replay_survives_restart_and_unrelated_newer_receipts(skill_candidate, tmp_path):
    authority, curriculum, gate, outcome, replay = skill_candidate
    authority.qualify(gate.candidate_artifact_id, gate, outcome,
                      regression_evidence=[replay.as_dict()], observed_at_ns=60)
    newer = replace(replay, replay_id="z-later-replay", evidence_sha256=(_hash("later-proof"),), observed_at_ns=61)
    curriculum.record_replay(newer)
    restarted = LearnedArtifactAuthority(tmp_path)
    evidence = restarted.evaluation_snapshot(gate.candidate_artifact_id)
    restarted.require_skill_replay_evidence(gate.candidate_artifact_id, evidence["gate"], evidence["regression"])
    assert evidence["regression"]["replays"] == [replay.as_dict()]
    assert restarted.qualify(gate.candidate_artifact_id, gate, outcome,
                             regression_evidence=[replay.as_dict()], observed_at_ns=62).status == "qualified"
