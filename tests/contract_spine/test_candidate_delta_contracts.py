"""Runtime contract tests for immutable self-improvement candidates."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.contract_spine import (
    MAX_CANDIDATE_PAYLOAD_BYTES,
    CandidateDelta,
    CandidateQualification,
    candidate_content_hash,
    validate_candidate_delta,
    validate_candidate_evaluation,
    validate_candidate_qualification,
    validate_candidate_review,
)


PAYLOAD = {"rules": ["bounded", "reviewed"]}
DELTA = {
    "schema_version": 1,
    "candidate_id": "candidate-1",
    "candidate_type": "routing_policy",
    "base_version": "routing-1",
    "candidate_version": "routing-2",
    "proposer_id": "worker-1",
    "created_at_ms": 1_000,
    "content_hash": candidate_content_hash(PAYLOAD),
    "payload": PAYLOAD,
    "provenance_ids": ["event-1"],
}
EVALUATION = {
    "schema_version": 1,
    "evaluation_id": "evaluation-1",
    "candidate_id": "candidate-1",
    "evaluator_id": "verifier-1",
    "passed": True,
    "case_ids": ["case-success", "case-failure"],
    "evidence_ids": ["evidence-1"],
    "observed_at_ms": 1_100,
}
REVIEW = {
    "schema_version": 1,
    "review_id": "review-1",
    "candidate_id": "candidate-1",
    "reviewer_id": "reviewer-1",
    "verdict": "approved",
    "evidence_ids": ["evidence-1"],
    "observed_at_ms": 1_200,
}
ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = ROOT / "contracts" / "spine"


def _load_schema(name: str) -> dict:
    return json.loads((SCHEMA_ROOT / name).read_text(encoding="utf-8"))


def _schema_registry() -> Registry:
    return Registry().with_resources(
        (
            path.relative_to(ROOT).as_posix(),
            Resource.from_contents(
                _load_schema(path.name), default_specification=DRAFT202012
            ),
        )
        for path in SCHEMA_ROOT.glob("*.schema.json")
    )


@pytest.mark.parametrize(
    ("filename", "payload"),
    [
        ("candidate-delta.schema.json", DELTA),
        ("candidate-evaluation.schema.json", EVALUATION),
        ("candidate-review.schema.json", REVIEW),
        (
            "candidate-qualification.schema.json",
            {
                "schema_version": 1,
                "delta": DELTA,
                "status": "proposed",
                "revision": 0,
                "evaluations": [],
                "review": None,
                "prior_active_candidate_id": None,
                "replacement_candidate_id": None,
            },
        ),
    ],
)
def test_json_schemas_accept_canonical_contracts(filename, payload):
    schema = _load_schema(filename)
    Draft202012Validator.check_schema(schema)
    assert Draft202012Validator(
        schema, registry=_schema_registry()
    ).is_valid(payload)


def test_delta_round_trip_is_immutable_and_content_addressed():
    mutable = json.loads(json.dumps(DELTA))
    delta = CandidateDelta.from_dict(mutable)
    mutable["payload"]["rules"].append("mutated")

    assert delta.as_dict() == DELTA
    assert candidate_content_hash(delta.payload) == delta.content_hash
    with pytest.raises(TypeError):
        delta.payload["rules"] = ()


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"candidate_type": "code"}, "unsupported candidate delta type"),
        ({"content_hash": "0" * 64}, "does not match canonical payload"),
        ({"provenance_ids": []}, "must not be empty"),
        ({"provenance_ids": ["event-1", "event-1"]}, "duplicate id"),
        ({"created_at_ms": True}, "nonnegative integer"),
        ({"candidate_version": "routing-1"}, "must differ from base_version"),
    ],
)
def test_delta_rejects_invalid_identity_and_provenance(changes, expected):
    assert expected in "; ".join(validate_candidate_delta({**DELTA, **changes}))


def test_delta_rejects_cyclic_and_oversized_payloads():
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    cyclic_delta = {**DELTA, "payload": cyclic}
    assert "cyclic values" in "; ".join(validate_candidate_delta(cyclic_delta))

    oversized = "é" * MAX_CANDIDATE_PAYLOAD_BYTES
    oversized_delta = {
        **DELTA,
        "payload": oversized,
        "content_hash": candidate_content_hash(oversized),
    }
    assert f"exceeds {MAX_CANDIDATE_PAYLOAD_BYTES} bytes" in "; ".join(
        validate_candidate_delta(oversized_delta)
    )


def test_evaluation_and_review_require_typed_evidence():
    assert validate_candidate_evaluation(EVALUATION) == ()
    assert validate_candidate_review(REVIEW) == ()
    assert "must be a boolean" in "; ".join(
        validate_candidate_evaluation({**EVALUATION, "passed": 1})
    )
    assert "unsupported review verdict" in "; ".join(
        validate_candidate_review({**REVIEW, "verdict": "maybe"})
    )


def test_qualification_round_trip_sorts_evaluations():
    later = {**EVALUATION, "evaluation_id": "evaluation-2"}
    qualification = CandidateQualification(
        schema_version=1,
        delta=DELTA,
        status="qualified",
        revision=3,
        evaluations=(later, EVALUATION),
        review=REVIEW,
        prior_active_candidate_id=None,
        replacement_candidate_id=None,
    )
    assert [item.evaluation_id for item in qualification.evaluations] == [
        "evaluation-1",
        "evaluation-2",
    ]
    assert CandidateQualification.from_json(qualification.to_json()) == qualification


@pytest.mark.parametrize(
    ("status", "evaluations", "review", "expected"),
    [
        ("proposed", [EVALUATION], None, "cannot contain qualification results"),
        ("evaluating", [], None, "requires passing evaluations"),
        ("qualified", [EVALUATION], None, "requires passing evaluations and approved review"),
        ("rejected", [EVALUATION], None, "requires failed evaluation or rejected review"),
    ],
)
def test_qualification_rejects_incoherent_recovery_state(
    status, evaluations, review, expected
):
    issues = validate_candidate_qualification(
        {
            "schema_version": 1,
            "delta": DELTA,
            "status": status,
            "revision": 0,
            "evaluations": evaluations,
            "review": review,
            "prior_active_candidate_id": None,
            "replacement_candidate_id": None,
        }
    )
    assert expected in "; ".join(issues)


def test_qualification_binds_evaluation_and_review_to_delta():
    issues = validate_candidate_qualification(
        {
            "schema_version": 1,
            "delta": DELTA,
            "status": "qualified",
            "revision": 2,
            "evaluations": [{**EVALUATION, "candidate_id": "other"}],
            "review": {**REVIEW, "candidate_id": "other"},
            "prior_active_candidate_id": None,
            "replacement_candidate_id": None,
        }
    )
    joined = "; ".join(issues)
    assert "$.evaluations[0].candidate_id: must match delta" in joined
    assert "$.review.candidate_id: must match delta" in joined
