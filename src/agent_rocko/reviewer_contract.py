"""Shared strict reviewer JSON contract for newly executed reviews."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

REVIEWER_OUTPUT_INSTRUCTIONS = (
    "Return exactly one JSON object with keys verdict, summary, evidence_sha256, "
    "and blocking_findings. Verdict must be approved or rejected. Summary must be "
    "bounded nonempty text. evidence_sha256 must be a unique array that cites every "
    "supplied dependency artifact SHA-256 and no other value. blocking_findings must "
    "be an array of at most 32 bounded nonempty defect descriptions; it is empty if "
    "and only if the verdict is approved. Approve only when blocking_findings is empty "
    "and the result addresses the objective using all of the supplied, identity-bound "
    "evidence. Rejected reviews must list at least one blocker."
)

_MAX_REVIEW_BYTES = 64 * 1024
_MAX_SUMMARY_BYTES = 16 * 1024
_MAX_FINDINGS = 32
_MAX_FINDING_BYTES = 1024

REVIEWER_VERDICT_REASON_CODES = frozenset(
    {
        "not_json",
        "duplicate_key",
        "fields",
        "verdict",
        "summary",
        "citations_format",
        "citations_mismatch",
        "findings",
        "verdict_findings_mismatch",
    }
)


class ReviewerVerdictError(ValueError):
    """A strict reviewer verdict rejection with a closed, bounded reason code."""

    def __init__(self, reason_code: str, message: str) -> None:
        if reason_code not in REVIEWER_VERDICT_REASON_CODES:
            raise ValueError("unknown reviewer verdict reason code")
        super().__init__(message)
        self.reason_code = reason_code


def _bounded_text(value: Any, maximum: int, label: str, code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReviewerVerdictError(code, label)
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ReviewerVerdictError(code, label) from exc
    if size > maximum:
        raise ReviewerVerdictError(code, label)
    return value


def parse_strict_reviewer_verdict(
    content: str,
    expected_evidence_sha256: Sequence[str],
) -> dict[str, Any]:
    if not isinstance(content, str):
        raise ReviewerVerdictError(
            "not_json", "reviewer verdict must be one finite JSON object"
        )
    try:
        content_bytes = len(content.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ReviewerVerdictError(
            "not_json", "reviewer verdict must be one finite JSON object"
        ) from exc
    if content_bytes > _MAX_REVIEW_BYTES:
        raise ReviewerVerdictError("not_json", "reviewer verdict exceeds its byte bound")

    def reject_constant(value: str) -> None:
        raise ReviewerVerdictError(
            "not_json", f"reviewer verdict contains non-finite number: {value}"
        )

    def unique_object(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                raise ReviewerVerdictError(
                    "duplicate_key", "reviewer verdict contains a duplicate JSON key"
                )
            result[key] = item
        return result

    try:
        value = json.loads(
            content,
            parse_constant=reject_constant,
            object_pairs_hook=unique_object,
        )
    except (TypeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        code = exc.reason_code if isinstance(exc, ReviewerVerdictError) else "not_json"
        raise ReviewerVerdictError(
            code, "reviewer verdict must be one finite JSON object"
        ) from exc
    if not isinstance(value, dict) or set(value) != {
        "verdict",
        "summary",
        "evidence_sha256",
        "blocking_findings",
    }:
        raise ReviewerVerdictError(
            "fields", "reviewer verdict fields differ from the exact contract"
        )
    verdict = value["verdict"]
    if not isinstance(verdict, str) or verdict not in {"approved", "rejected"}:
        raise ReviewerVerdictError(
            "verdict", "reviewer verdict must be approved or rejected"
        )
    summary = _bounded_text(
        value["summary"], _MAX_SUMMARY_BYTES, "reviewer summary is invalid", "summary"
    )
    citations = value["evidence_sha256"]
    if not isinstance(citations, list) or any(
        not isinstance(item, str)
        or len(item) != 64
        or any(character not in "0123456789abcdef" for character in item)
        for item in citations
    ):
        raise ReviewerVerdictError(
            "citations_format",
            "reviewer evidence_sha256 must be an array of lowercase SHA-256",
        )
    citations = list(dict.fromkeys(citations))
    expected = tuple(sorted(set(expected_evidence_sha256)))
    if tuple(sorted(citations)) != expected:
        raise ReviewerVerdictError(
            "citations_mismatch",
            "reviewer evidence citations do not match dependency artifacts",
        )
    findings = value["blocking_findings"]
    if not isinstance(findings, list) or len(findings) > _MAX_FINDINGS:
        raise ReviewerVerdictError("findings", "reviewer blocking_findings is invalid")
    blocking_findings = [
        _bounded_text(
            item, _MAX_FINDING_BYTES, "reviewer blocking_findings is invalid", "findings"
        )
        for item in findings
    ]
    if (verdict == "approved") != (len(blocking_findings) == 0):
        raise ReviewerVerdictError(
            "verdict_findings_mismatch",
            "reviewer verdict does not match blocking_findings",
        )
    return {
        "verdict": verdict,
        "summary": summary,
        "evidence_sha256": list(citations),
        "blocking_findings": blocking_findings,
    }


__all__ = [
    "REVIEWER_OUTPUT_INSTRUCTIONS",
    "ReviewerVerdictError",
    "parse_strict_reviewer_verdict",
]
