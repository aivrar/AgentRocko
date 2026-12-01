"""Strict, advisory-only contract for opt-in bounded workflow reviews."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from collections.abc import Sequence
from typing import Any

from .reviewer_contract import parse_strict_reviewer_verdict

REVIEW_OUTPUT_INSTRUCTIONS = """Return exactly one JSON object, without fences:
{"schema_version":2,"plan_sha256":"<supplied lowercase SHA-256>","verdict":"approved","summary":"Objective satisfied.","evidence_sha256":["<dependency artifact SHA-256>"],"blocking_findings":[],"suggested_tasks":[]}
The exact fields above are required. You receive the full plan identity and exact
identity-bound dependency evidence; cite every supplied dependency artifact hash
exactly once and no others. Copy the supplied plan_sha256 exactly. Your original
worker dependency assignments define scope, even when the full plan is visible.
Approve iff there are no blocking findings; otherwise reject with blockers.
Each blocker has exactly {"workload_id":"<original worker ID>","kind":"repairable","detail":"<defect>"}.
Kinds: repairable, harness, authorization, scope, stale_evidence. Classify runtime
or infrastructure failures as harness, missing permission as authorization,
out-of-scope work as scope, and stale evidence as stale_evidence; do not describe
these as worker-repairable defects. Maximum 32 blockers, with no exact duplicates.
Each optional suggestion has exactly {"title":"<title>","reason":"<reason>","workload_ids":["<original worker ID>"]}.
At most 8 suggestions; each references a unique nonempty subset of your original
worker dependencies. Suggestions are advisory only and never expand execution
authority. Do not create task lists or execute or schedule repairs as a reviewer.
All text must be nonblank. UTF-8 limits: entire JSON 65536 bytes, summary 16384,
blocker detail and suggestion reason 1024, suggestion title 160. Use strict JSON,
without duplicate keys, nonfinite numbers, or extra fields.
"""

# Source301 (auditor ruling after trial run 3, "a real bug blocks"): what blocks, word for word for every reviewer,
# own tools or AR's, every round and every later review.
REVIEW_BLOCK_RULE = (
    "What blocks: a bug or regression in the changed code, including any input within the feature's stated purpose "
    "that the code handles wrongly, or the change not doing what was asked. Suggestions only: new features, scope "
    "growth and style; put them in suggested_tasks (title and reason); the lead decides each one, and the person "
    "sees its decision and reason. Approve when nothing blocks.")

_FIELDS = {
    "schema_version", "plan_sha256", "verdict", "summary", "evidence_sha256",
    "blocking_findings", "suggested_tasks",
}
_KINDS = {"repairable", "harness", "authorization", "scope", "stale_evidence"}


def workflow_review_schema() -> dict[str, Any]:
    """Provider wire guard; identity and evidence remain the parser's authority."""
    def text(maximum):
        return {"type":"string", "minLength":1, "maxLength":maximum}
    def exact(properties):
        return {"type":"object", "additionalProperties":False,
                "properties":properties, "required":list(properties)}
    digest = {"type":"string", "pattern":"^[0-9a-f]{64}$"}
    return exact({
        "schema_version":{"type":"integer", "enum":[2]},
        "plan_sha256":digest, "verdict":{"type":"string", "enum":["approved","rejected"]},
        "summary":text(16384),
        "evidence_sha256":{"type":"array", "maxItems":64, "items":digest},
        "blocking_findings":{"type":"array", "maxItems":32, "items":exact({
            "workload_id":text(128), "kind":{"type":"string", "enum":sorted(_KINDS)}, "detail":text(1024)})},
        "suggested_tasks":{"type":"array", "maxItems":8, "items":exact({
            "title":text(160), "reason":text(1024),
            "workload_ids":{"type":"array", "minItems":1, "maxItems":64, "items":text(128)}})},
    })


@lru_cache(maxsize=1)
def _wire_validator():
    from jsonschema import Draft202012Validator
    return Draft202012Validator(workflow_review_schema())


def validate_workflow_review_shape(content: str) -> None:
    """Reject fake tool calls/extra fields before a no-tool review is retained."""
    if not isinstance(content, str) or len(content.encode('utf-8')) > 65536:
        raise ValueError('invalid review content or byte bound')
    try:
        value = json.loads(content, object_pairs_hook=_object,
                           parse_constant=_reject_number, parse_float=_reject_number)
        if not _wire_validator().is_valid(value):
            raise ValueError('review response shape is invalid')
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError('review response shape is invalid') from error


def _hash(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _text(value: Any, maximum: int) -> bool:
    return (isinstance(value, str) and bool(value.strip())
            and len(value.encode("utf-8")) <= maximum)


def _sequence(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_number(value: str) -> None:
    raise ValueError("only integer numbers are permitted")


def parse_workflow_review(
    content: str, expected_evidence_sha256: Sequence[str], *,
    plan_sha256: str, worker_ids: Sequence[str],
) -> dict[str, Any]:
    """Validate v2 identity and scope, then reuse the unchanged v1 validator."""
    if not _hash(plan_sha256):
        raise ValueError("invalid expected plan hash")
    if not _sequence(expected_evidence_sha256):
        raise ValueError("invalid expected evidence hashes")
    expected = tuple(expected_evidence_sha256)
    if any(not _hash(item) for item in expected):
        raise ValueError("invalid expected evidence hash")
    if not _sequence(worker_ids) or len(worker_ids) > 64:
        raise ValueError("invalid worker IDs")
    workers = tuple(worker_ids)
    if any(not isinstance(item, str) or not item.strip() for item in workers):
        raise ValueError("invalid worker ID")
    if len(set(workers)) != len(workers):
        raise ValueError("duplicate worker IDs")
    if not isinstance(content, str) or len(content.encode("utf-8")) > 65536:
        raise ValueError("invalid review content or byte bound")
    try:
        value = json.loads(content, object_pairs_hook=_object,
                           parse_constant=_reject_number, parse_float=_reject_number)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("invalid finite JSON review") from exc
    if not isinstance(value, dict) or set(value) != _FIELDS:
        raise ValueError("review fields differ from exact v2 contract")
    if type(value["schema_version"]) is not int or value["schema_version"] != 2:
        raise ValueError("schema_version must be integer 2")
    if not _hash(value["plan_sha256"]) or value["plan_sha256"] != plan_sha256:
        raise ValueError("plan identity mismatch")
    findings = value["blocking_findings"]
    if not isinstance(findings, list) or len(findings) > 32:
        raise ValueError("invalid blocking findings")
    seen = set()
    for finding in findings:
        if not isinstance(finding, dict) or set(finding) != {"workload_id", "kind", "detail"}:
            raise ValueError("invalid finding fields")
        if (not isinstance(finding["workload_id"], str)
                or finding["workload_id"] not in workers
                or not isinstance(finding["kind"], str) or finding["kind"] not in _KINDS
                or not _text(finding["detail"], 1024)):
            raise ValueError("invalid finding scope, kind, or detail")
        identity = (finding["workload_id"], finding["kind"], finding["detail"])
        if identity in seen:
            raise ValueError("duplicate finding")
        seen.add(identity)
    suggestions = value["suggested_tasks"]
    if not isinstance(suggestions, list) or len(suggestions) > 8:
        raise ValueError("invalid suggested tasks")
    for task in suggestions:
        if not isinstance(task, dict) or set(task) != {"title", "reason", "workload_ids"}:
            raise ValueError("invalid suggestion fields")
        ids = task["workload_ids"]
        if (not _text(task["title"], 160) or not _text(task["reason"], 1024)
                or not isinstance(ids, list) or not ids or len(ids) > len(workers)
                or any(not isinstance(item, str) or item not in workers for item in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("invalid suggestion text or scope")
    common = {key: value[key] for key in ("verdict", "summary", "evidence_sha256")}
    common["blocking_findings"] = [finding["detail"] for finding in findings]
    strict = parse_strict_reviewer_verdict(json.dumps(common, ensure_ascii=False), expected)
    value["evidence_sha256"] = strict["evidence_sha256"]
    return value


__all__ = ["REVIEW_BLOCK_RULE", "REVIEW_OUTPUT_INSTRUCTIONS", "parse_workflow_review"]
