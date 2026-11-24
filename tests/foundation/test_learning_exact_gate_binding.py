"""A genuine pass cannot qualify against different frozen evaluation criteria."""
from dataclasses import replace
import hashlib
import json

import pytest

from agent_rocko.learned_artifact_authority import LearnedArtifactError
from agent_rocko.policy_evaluation import (
    HeldOutPolicyEvaluator, held_out_case_manifest_sha256, policy_result_manifest_sha256,
)
from .test_learned_artifact_authority import _authority_with_candidates, _evidence, _results


def evidence():
    gate, old = _evidence()
    baseline = _results(gate.baseline_artifact_id, 1000)
    candidate = tuple(replace(item, elapsed_us=700 if i < 16 else 1500)
                      for i, item in enumerate(_results(gate.candidate_artifact_id, 700)))
    review = replace(old.review, candidate_results_sha256=policy_result_manifest_sha256(candidate))
    outcome = HeldOutPolicyEvaluator.evaluate(gate, baseline, candidate, review, completed_at_ns=50)
    assert outcome.passed and outcome.one_sided_sign_p_millionths == 5909
    return gate, outcome


@pytest.mark.parametrize('change', ['threshold', 'fixture', 'evaluator', 'cases'])
def test_different_same_id_gate_refused_without_lifecycle_change(tmp_path, change):
    authority, _, candidate = _authority_with_candidates(tmp_path)
    gate, outcome = evidence()
    if change == 'threshold':
        other = replace(gate, alpha_millionths=1000)
    elif change == 'fixture':
        other = replace(gate, held_out_fixture_sha256='a' * 64)
    elif change == 'evaluator':
        other = replace(gate, evaluator_id='other-evaluator')
    else:
        cases = tuple('other-' + str(i) for i in range(20))
        other = replace(gate, case_ids=cases, case_manifest_sha256=held_out_case_manifest_sha256(cases))
    before = authority.transition_snapshot(gate.candidate_artifact_id)
    with pytest.raises(LearnedArtifactError, match='exact frozen gate'):
        authority.qualify(gate.candidate_artifact_id, other, outcome, observed_at_ns=60)
    assert authority.state(gate.candidate_artifact_id) == candidate
    assert authority.transition_snapshot(gate.candidate_artifact_id) == before
    accepted = authority.qualify(gate.candidate_artifact_id, gate, outcome, observed_at_ns=61)
    assert accepted.status == 'qualified'
    assert authority.qualify(gate.candidate_artifact_id, gate, outcome, observed_at_ns=62) == accepted
    assert authority.require_evaluation_gate_binding(gate.candidate_artifact_id)['outcome_sha256'] == outcome.sha256()


def test_aggregate_pass_cannot_contradict_significance(tmp_path):
    authority, _, _ = _authority_with_candidates(tmp_path)
    gate, outcome = evidence()
    forged = replace(outcome, wins=10, losses=10, one_sided_sign_p_millionths=1_000_000)
    with pytest.raises(LearnedArtifactError, match='decision differs'):
        authority.qualify(gate.candidate_artifact_id, gate, forged, observed_at_ns=60)
    assert authority.state(gate.candidate_artifact_id).status == 'shadow'


def test_legacy_evidence_readable_but_not_new_qualification_or_promotion(tmp_path):
    authority, _, _ = _authority_with_candidates(tmp_path)
    gate, outcome = evidence()
    legacy = replace(outcome, schema_version=1, gate_sha256=None)
    assert 'gate_sha256' not in legacy.as_dict()
    with pytest.raises(LearnedArtifactError, match='exact frozen gate'):
        authority.qualify(gate.candidate_artifact_id, gate, legacy, observed_at_ns=60)
    authority.qualify(gate.candidate_artifact_id, gate, outcome, observed_at_ns=61)
    # Simulate a historical, internally hash-consistent record; preserve its bytes.
    encoded = json.dumps(legacy.as_dict(), ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    connection = authority._connect()
    try:
        connection.execute('UPDATE learned_evaluations SET outcome_json=?,outcome_sha256=? WHERE artifact_id=?',
                           (encoded, digest, gate.candidate_artifact_id))
        connection.execute('UPDATE learned_artifacts SET evaluation_sha256=? WHERE artifact_id=?',
                           (digest, gate.candidate_artifact_id))
    finally:
        connection.close()
    before = authority.evaluation_snapshot(gate.candidate_artifact_id)
    assert before['outcome'] == legacy.as_dict()
    with pytest.raises(LearnedArtifactError, match='exact frozen gate'):
        authority.begin_canary(gate.candidate_artifact_id, ('a', 'b', 'c'), observed_at_ns=70)
    with pytest.raises(LearnedArtifactError, match='exact frozen gate'):
        authority.require_evaluation_gate_binding(gate.candidate_artifact_id)
    assert authority.evaluation_snapshot(gate.candidate_artifact_id) == before

