"""Immutable candidate-delta contracts for qualified self-improvement."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .json_value import (
    encoded_json_size,
    freeze_json_value,
    thaw_json_value,
    validate_json_value,
)


CANDIDATE_DELTA_SCHEMA_VERSION = 1
CANDIDATE_DELTA_TYPES = (
    "code_build",
    "memory_policy",
    "prompt_supplement",
    "routing_policy",
    "skill",
    "subagent_spec",
)
CANDIDATE_QUALIFICATION_STATES = (
    "proposed",
    "evaluating",
    "qualified",
    "rejected",
    "active",
    "disabled",
    "superseded",
    "rolled_back",
)
CANDIDATE_REVIEW_VERDICTS = ("approved", "rejected")
MAX_CANDIDATE_PAYLOAD_BYTES = 65_536

_ID_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_HASH_PATTERN = re.compile(r"\A[0-9a-f]{64}\Z")
_DELTA_FIELDS = (
    "schema_version",
    "candidate_id",
    "candidate_type",
    "base_version",
    "candidate_version",
    "proposer_id",
    "created_at_ms",
    "content_hash",
    "payload",
    "provenance_ids",
)
_EVALUATION_FIELDS = (
    "schema_version",
    "evaluation_id",
    "candidate_id",
    "evaluator_id",
    "passed",
    "case_ids",
    "evidence_ids",
    "observed_at_ms",
)
_REVIEW_FIELDS = (
    "schema_version",
    "review_id",
    "candidate_id",
    "reviewer_id",
    "verdict",
    "evidence_ids",
    "observed_at_ms",
)
_QUALIFICATION_FIELDS = (
    "schema_version",
    "delta",
    "status",
    "revision",
    "evaluations",
    "review",
    "prior_active_candidate_id",
    "replacement_candidate_id",
)


def _integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, int):
        return value
    if not math.isfinite(value) or not value.is_integer():
        return None
    return int(value)


def _exact_fields(
    value: Any, expected: tuple[str, ...], kind: str
) -> tuple[Mapping[str, Any] | None, tuple[str, ...]]:
    if not isinstance(value, Mapping):
        return None, (f"$: must be a {kind} object",)
    if any(not isinstance(name, str) for name in value):
        return None, ("$: field names must be strings",)
    issues = tuple(
        f"$.{name}: unexpected field"
        for name in sorted(value)
        if name not in expected
    ) + tuple(f"$.{name}: is required" for name in expected if name not in value)
    return (None, issues) if issues else (value, ())


def _prefix(issues: Sequence[str], path: str) -> tuple[str, ...]:
    return tuple(
        path + issue[1:] if issue.startswith("$") else f"{path}: {issue}"
        for issue in issues
    )


def _schema_issues(value: Any) -> tuple[str, ...]:
    integer = _integer(value)
    if integer is None:
        return ("$.schema_version: must be an integer",)
    if integer != CANDIDATE_DELTA_SCHEMA_VERSION:
        return (
            f"$.schema_version: expected {CANDIDATE_DELTA_SCHEMA_VERSION}, got {value!r}",
        )
    return ()


def _id_issues(value: Any, path: str) -> tuple[str, ...]:
    if not isinstance(value, str) or not value:
        return (f"{path}: must be a nonempty string",)
    if not _ID_PATTERN.fullmatch(value):
        return (f"{path}: must match {_ID_PATTERN.pattern}",)
    return ()


def _string_tuple_issues(value: Any, path: str, *, required: bool) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return (f"{path}: must be an array",)
    issues: list[str] = []
    if required and not value:
        issues.append(f"{path}: must not be empty")
    seen: set[str] = set()
    for index, item in enumerate(value):
        issues.extend(_id_issues(item, f"{path}[{index}]"))
        if isinstance(item, str) and item in seen:
            issues.append(f"{path}[{index}]: duplicate id")
        elif isinstance(item, str):
            seen.add(item)
    return tuple(issues)


def candidate_content_hash(payload: Any) -> str:
    """Return the canonical SHA-256 identity of a finite JSON payload."""

    return hashlib.sha256(
        json.dumps(
            thaw_json_value(freeze_json_value(payload)),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class CandidateDelta:
    schema_version: int
    candidate_id: str
    candidate_type: str
    base_version: str
    candidate_version: str
    proposer_id: str
    created_at_ms: int
    content_hash: str
    payload: Any
    provenance_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "provenance_ids", tuple(self.provenance_ids))
        issues = validate_candidate_delta(
            {
                **{name: getattr(self, name) for name in _DELTA_FIELDS if name != "payload"},
                "payload": self.payload,
            }
        )
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        object.__setattr__(self, "created_at_ms", int(self.created_at_ms))
        object.__setattr__(self, "payload", freeze_json_value(self.payload))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "candidate_id": self.candidate_id,
            "candidate_type": self.candidate_type,
            "base_version": self.base_version,
            "candidate_version": self.candidate_version,
            "proposer_id": self.proposer_id,
            "created_at_ms": self.created_at_ms,
            "content_hash": self.content_hash,
            "payload": thaw_json_value(self.payload),
            "provenance_ids": list(self.provenance_ids),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "CandidateDelta":
        if isinstance(value, cls):
            return value
        issues = validate_candidate_delta(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("candidate delta must be an object")
        return cls(**{**dict(value), "provenance_ids": tuple(value["provenance_ids"])})


def validate_candidate_delta(value: Any) -> tuple[str, ...]:
    if isinstance(value, CandidateDelta):
        fields: Mapping[str, Any] = value.as_dict()
    else:
        fields, issues = _exact_fields(value, _DELTA_FIELDS, "candidate delta")
        if fields is None:
            return issues
    issues = list(_schema_issues(fields["schema_version"]))
    for name in ("candidate_id", "base_version", "candidate_version", "proposer_id"):
        issues.extend(_id_issues(fields[name], f"$.{name}"))
    if fields["base_version"] == fields["candidate_version"]:
        issues.append("$.candidate_version: must differ from base_version")
    if fields["candidate_type"] not in CANDIDATE_DELTA_TYPES:
        issues.append("$.candidate_type: unsupported candidate delta type")
    created = _integer(fields["created_at_ms"])
    if created is None or created < 0:
        issues.append("$.created_at_ms: must be a nonnegative integer")
    content_hash = fields["content_hash"]
    if not isinstance(content_hash, str) or not _HASH_PATTERN.fullmatch(content_hash):
        issues.append("$.content_hash: must be a lowercase SHA-256 hex digest")
    payload_issues = validate_json_value(fields["payload"], "$.payload")
    issues.extend(payload_issues)
    if not payload_issues:
        if encoded_json_size(fields["payload"]) > MAX_CANDIDATE_PAYLOAD_BYTES:
            issues.append(
                f"$.payload: encoded size exceeds {MAX_CANDIDATE_PAYLOAD_BYTES} bytes"
            )
        elif isinstance(content_hash, str) and _HASH_PATTERN.fullmatch(content_hash):
            if candidate_content_hash(fields["payload"]) != content_hash:
                issues.append("$.content_hash: does not match canonical payload")
    issues.extend(
        _string_tuple_issues(fields["provenance_ids"], "$.provenance_ids", required=True)
    )
    return tuple(issues)


@dataclass(frozen=True)
class CandidateEvaluation:
    schema_version: int
    evaluation_id: str
    candidate_id: str
    evaluator_id: str
    passed: bool
    case_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    observed_at_ms: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "case_ids", tuple(self.case_ids))
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        issues = validate_candidate_evaluation(self)
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        object.__setattr__(self, "observed_at_ms", int(self.observed_at_ms))

    def as_dict(self) -> dict[str, Any]:
        return {name: list(getattr(self, name)) if name in ("case_ids", "evidence_ids") else getattr(self, name) for name in _EVALUATION_FIELDS}

    @classmethod
    def from_dict(cls, value: Any) -> "CandidateEvaluation":
        if isinstance(value, cls):
            return value
        issues = validate_candidate_evaluation(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("candidate evaluation must be an object")
        return cls(
            **{
                **dict(value),
                "case_ids": tuple(value["case_ids"]),
                "evidence_ids": tuple(value["evidence_ids"]),
            }
        )


def validate_candidate_evaluation(value: Any) -> tuple[str, ...]:
    if isinstance(value, CandidateEvaluation):
        fields: Mapping[str, Any] = value.as_dict()
    else:
        fields, issues = _exact_fields(value, _EVALUATION_FIELDS, "candidate evaluation")
        if fields is None:
            return issues
    issues = list(_schema_issues(fields["schema_version"]))
    for name in ("evaluation_id", "candidate_id", "evaluator_id"):
        issues.extend(_id_issues(fields[name], f"$.{name}"))
    if not isinstance(fields["passed"], bool):
        issues.append("$.passed: must be a boolean")
    issues.extend(_string_tuple_issues(fields["case_ids"], "$.case_ids", required=True))
    issues.extend(
        _string_tuple_issues(fields["evidence_ids"], "$.evidence_ids", required=True)
    )
    observed = _integer(fields["observed_at_ms"])
    if observed is None or observed < 0:
        issues.append("$.observed_at_ms: must be a nonnegative integer")
    return tuple(issues)


@dataclass(frozen=True)
class CandidateReview:
    schema_version: int
    review_id: str
    candidate_id: str
    reviewer_id: str
    verdict: str
    evidence_ids: tuple[str, ...]
    observed_at_ms: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        issues = validate_candidate_review(self)
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        object.__setattr__(self, "observed_at_ms", int(self.observed_at_ms))

    def as_dict(self) -> dict[str, Any]:
        return {
            **{name: getattr(self, name) for name in _REVIEW_FIELDS},
            "evidence_ids": list(self.evidence_ids),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "CandidateReview":
        if isinstance(value, cls):
            return value
        issues = validate_candidate_review(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("candidate review must be an object")
        return cls(**{**dict(value), "evidence_ids": tuple(value["evidence_ids"])})


def validate_candidate_review(value: Any) -> tuple[str, ...]:
    if isinstance(value, CandidateReview):
        fields: Mapping[str, Any] = value.as_dict()
    else:
        fields, issues = _exact_fields(value, _REVIEW_FIELDS, "candidate review")
        if fields is None:
            return issues
    issues = list(_schema_issues(fields["schema_version"]))
    for name in ("review_id", "candidate_id", "reviewer_id"):
        issues.extend(_id_issues(fields[name], f"$.{name}"))
    if fields["verdict"] not in CANDIDATE_REVIEW_VERDICTS:
        issues.append("$.verdict: unsupported review verdict")
    issues.extend(
        _string_tuple_issues(fields["evidence_ids"], "$.evidence_ids", required=True)
    )
    observed = _integer(fields["observed_at_ms"])
    if observed is None or observed < 0:
        issues.append("$.observed_at_ms: must be a nonnegative integer")
    return tuple(issues)


@dataclass(frozen=True)
class CandidateQualification:
    schema_version: int
    delta: CandidateDelta
    status: str
    revision: int
    evaluations: tuple[CandidateEvaluation, ...] = ()
    review: CandidateReview | None = None
    prior_active_candidate_id: str | None = None
    replacement_candidate_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "delta", CandidateDelta.from_dict(self.delta))
        object.__setattr__(
            self,
            "evaluations",
            tuple(CandidateEvaluation.from_dict(item) for item in self.evaluations),
        )
        if self.review is not None:
            object.__setattr__(self, "review", CandidateReview.from_dict(self.review))
        issues = validate_candidate_qualification(self)
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        object.__setattr__(self, "revision", int(self.revision))
        object.__setattr__(
            self,
            "evaluations",
            tuple(sorted(self.evaluations, key=lambda item: item.evaluation_id)),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "delta": self.delta.as_dict(),
            "status": self.status,
            "revision": self.revision,
            "evaluations": [item.as_dict() for item in self.evaluations],
            "review": None if self.review is None else self.review.as_dict(),
            "prior_active_candidate_id": self.prior_active_candidate_id,
            "replacement_candidate_id": self.replacement_candidate_id,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "CandidateQualification":
        if isinstance(value, cls):
            return value
        issues = validate_candidate_qualification(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("candidate qualification must be an object")
        return cls(
            schema_version=value["schema_version"],
            delta=CandidateDelta.from_dict(value["delta"]),
            status=value["status"],
            revision=value["revision"],
            evaluations=tuple(
                CandidateEvaluation.from_dict(item) for item in value["evaluations"]
            ),
            review=(
                None
                if value["review"] is None
                else CandidateReview.from_dict(value["review"])
            ),
            prior_active_candidate_id=value["prior_active_candidate_id"],
            replacement_candidate_id=value["replacement_candidate_id"],
        )

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> "CandidateQualification":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        return cls.from_dict(json.loads(decoded))


def validate_candidate_qualification(value: Any) -> tuple[str, ...]:
    if isinstance(value, CandidateQualification):
        fields: Mapping[str, Any] = value.as_dict()
    else:
        fields, issues = _exact_fields(value, _QUALIFICATION_FIELDS, "candidate qualification")
        if fields is None:
            return issues
    issues = list(_schema_issues(fields["schema_version"]))
    delta_issues = validate_candidate_delta(fields["delta"])
    issues.extend(_prefix(delta_issues, "$.delta"))
    candidate_id = (
        fields["delta"].candidate_id
        if isinstance(fields["delta"], CandidateDelta)
        else fields["delta"].get("candidate_id")
        if isinstance(fields["delta"], Mapping)
        else None
    )
    if fields["status"] not in CANDIDATE_QUALIFICATION_STATES:
        issues.append("$.status: unsupported qualification state")
    revision = _integer(fields["revision"])
    if revision is None or revision < 0:
        issues.append("$.revision: must be a nonnegative integer")
    evaluations = fields["evaluations"]
    if not isinstance(evaluations, Sequence) or isinstance(
        evaluations, (str, bytes, bytearray)
    ):
        issues.append("$.evaluations: must be an array")
    else:
        ids: set[str] = set()
        for index, evaluation in enumerate(evaluations):
            evaluation_issues = validate_candidate_evaluation(evaluation)
            issues.extend(_prefix(evaluation_issues, f"$.evaluations[{index}]"))
            payload = evaluation.as_dict() if isinstance(evaluation, CandidateEvaluation) else evaluation
            if isinstance(payload, Mapping):
                if payload.get("candidate_id") != candidate_id:
                    issues.append(f"$.evaluations[{index}].candidate_id: must match delta")
                evaluation_id = payload.get("evaluation_id")
                if isinstance(evaluation_id, str) and evaluation_id in ids:
                    issues.append(f"$.evaluations[{index}].evaluation_id: duplicate id")
                elif isinstance(evaluation_id, str):
                    ids.add(evaluation_id)
    review = fields["review"]
    if review is not None:
        review_issues = validate_candidate_review(review)
        issues.extend(_prefix(review_issues, "$.review"))
        review_payload = review.as_dict() if isinstance(review, CandidateReview) else review
        if isinstance(review_payload, Mapping) and review_payload.get("candidate_id") != candidate_id:
            issues.append("$.review.candidate_id: must match delta")
    evaluation_payloads = tuple(
        item.as_dict() if isinstance(item, CandidateEvaluation) else item
        for item in evaluations
    ) if isinstance(evaluations, Sequence) and not isinstance(
        evaluations, (str, bytes, bytearray)
    ) else ()
    passed_evaluations = bool(evaluation_payloads) and all(
        isinstance(item, Mapping) and item.get("passed") is True
        for item in evaluation_payloads
    )
    review_payload = (
        review.as_dict() if isinstance(review, CandidateReview) else review
    )
    approved_review = (
        isinstance(review_payload, Mapping)
        and review_payload.get("verdict") == "approved"
    )
    rejected_evidence = any(
        isinstance(item, Mapping) and item.get("passed") is False
        for item in evaluation_payloads
    ) or (
        isinstance(review_payload, Mapping)
        and review_payload.get("verdict") == "rejected"
    )
    status = fields["status"]
    if status == "proposed" and (evaluation_payloads or review is not None):
        issues.append("$.status: proposed candidate cannot contain qualification results")
    if status == "evaluating" and (not passed_evaluations or review is not None):
        issues.append("$.status: evaluating requires passing evaluations and no review")
    if status in ("qualified", "active", "disabled", "superseded", "rolled_back"):
        if not passed_evaluations or not approved_review:
            issues.append("$.status: qualified lifecycle requires passing evaluations and approved review")
    if status == "rejected" and not rejected_evidence:
        issues.append("$.status: rejected requires failed evaluation or rejected review")
    prior = fields["prior_active_candidate_id"]
    if prior is not None:
        issues.extend(_id_issues(prior, "$.prior_active_candidate_id"))
        if prior == candidate_id:
            issues.append("$.prior_active_candidate_id: cannot equal candidate_id")
    replacement = fields["replacement_candidate_id"]
    if replacement is not None:
        issues.extend(_id_issues(replacement, "$.replacement_candidate_id"))
        if replacement == candidate_id:
            issues.append("$.replacement_candidate_id: cannot equal candidate_id")
    if status == "superseded" and replacement is None:
        issues.append("$.replacement_candidate_id: is required for superseded status")
    if status != "superseded" and replacement is not None:
        issues.append("$.replacement_candidate_id: is only valid for superseded status")
    return tuple(issues)


__all__ = [
    "CANDIDATE_DELTA_SCHEMA_VERSION",
    "CANDIDATE_DELTA_TYPES",
    "CANDIDATE_QUALIFICATION_STATES",
    "CANDIDATE_REVIEW_VERDICTS",
    "MAX_CANDIDATE_PAYLOAD_BYTES",
    "CandidateDelta",
    "CandidateEvaluation",
    "CandidateQualification",
    "CandidateReview",
    "candidate_content_hash",
    "validate_candidate_delta",
    "validate_candidate_evaluation",
    "validate_candidate_qualification",
    "validate_candidate_review",
]
