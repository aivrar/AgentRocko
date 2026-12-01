"""C5: an independent reviewer capsule signs a skill's gate and publication; the person only binds to its review.

The person nominates a workflow reviewer capsule when evaluating. Qualifying and publishing then name that
capsule as reviewer, and only when the host's own saved record of that capsule's workflow review says: role
reviewer, that capsule, verdict approved, and a summary (checked against the recorded summary hash) that holds
the exact approval token for this action and digest: approve-qualify:<run_sha256> to qualify,
approve-publish:<publication_sha256> to publish. A bare digest, a digest mentioned in other text, or the other
action's token approves nothing. Nothing here stores anything; a saved review is read through the fabric's
existing owner-scoped operation output. The package authority's own guards are untouched and still decide.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

NOMINEE_FIELD = "reviewer_capsule_id"
REVIEW_FIELDS = ("review_operation_id", "review_workload_id")
RESERVED_REVIEWERS = frozenset({"user", "rocko"})  # the person and the master agent never review their own skill
MAX_REVIEW_PAGES = 5  # 16000 characters each: more than the largest review a workflow records

REVIEWER_ID = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
# C5c: what a review approves is named by the token, never guessed from a digest that appears in its text.
APPROVAL_ACTIONS = {"run_sha256": "approve-qualify", "publication_sha256": "approve-publish"}


def is_reviewer_id(value: Any) -> bool:
    return isinstance(value, str) and REVIEWER_ID.fullmatch(value) is not None


def is_independent_reviewer_id(value: Any) -> bool:
    """A reviewer id that can sign a skill review: well formed and not the person or the master agent."""
    return is_reviewer_id(value) and value not in RESERVED_REVIEWERS


def nominee(value: Any) -> str | None:
    """The nominated reviewer capsule, by pattern alone. None means the field was omitted."""
    if value is None:
        return None
    if not is_reviewer_id(value):
        raise ValueError(NOMINEE_FIELD + " must be a bounded lowercase identifier")
    if value in RESERVED_REVIEWERS:
        raise PermissionError(NOMINEE_FIELD + " must name an independent reviewer capsule, not " + value)
    return value


def request_nominee(payload: Mapping[str, Any]) -> str | None:
    if NOMINEE_FIELD in payload and payload[NOMINEE_FIELD] is None:
        raise ValueError(NOMINEE_FIELD + " must be a bounded lowercase identifier")
    return nominee(payload.get(NOMINEE_FIELD))


def require_independent(reviewer_id: str, *, proposer_id: Any, importer_id: Any) -> None:
    if reviewer_id == proposer_id or reviewer_id == importer_id:
        raise PermissionError(NOMINEE_FIELD + " must not be the skill's proposer or importer")


def importer_of(packages: Any, content: bytes) -> str | None:
    """The importer of the package this candidate content was made from, when the package store knows it. The
    package authority refuses an importer's publication review whatever this returns."""
    try:
        return packages.load(json.loads(content)["package_id"]).importer_id
    except (AttributeError, LookupError, TypeError, ValueError, RuntimeError):
        return None


def review_ref(operation_id: Any, workload_id: Any) -> tuple[str, str] | None:
    """Both saved-review identifiers or neither, by pattern alone."""
    if operation_id is None and workload_id is None:
        return None
    for value in (operation_id, workload_id):
        if not isinstance(value, str) or _ID.fullmatch(value) is None:
            raise ValueError("review_operation_id and review_workload_id must both be bounded identifiers")
    return operation_id, workload_id


def request_review_ref(payload: Mapping[str, Any]) -> tuple[str, str] | None:
    if any(name in payload and payload[name] is None for name in REVIEW_FIELDS):
        raise ValueError("review_operation_id and review_workload_id must both be bounded identifiers")
    return review_ref(*(payload.get(name) for name in REVIEW_FIELDS))


def publication_sha256(request: Mapping[str, Any]) -> str:
    """The digest a publication review must cite: exactly what would be published, with sorted arrays."""
    body = {"artifact_id": request["artifact_id"], "package_id": request["package_id"],
            **{name: sorted(request[name]) for name in ("allowed_roles", "required_authorities", "approved_tools")}}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, allow_nan=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def approval_token(cited_name: str, cited_sha256: str) -> str:
    """The exact text a reviewer writes in its summary to approve this one action for this one digest."""
    if (cited_name not in APPROVAL_ACTIONS or not isinstance(cited_sha256, str)
            or _SHA256.fullmatch(cited_sha256) is None):
        raise ValueError(str(cited_name) + " is invalid")
    return APPROVAL_ACTIONS[cited_name] + ":" + cited_sha256


def cites_approval(summary: Any, token: str) -> bool:
    """True only when the summary holds the token as a whole token: not the tail of a longer name or of another
    token, and not the head of a longer digest or name ('-pending' suffix approves nothing). Before it: start of
    text, whitespace or one of ( [ " ' ` . After it: end of text, whitespace, one of , ; ) ] " ' ` or a full stop
    that ends the text or is followed by whitespace."""
    return isinstance(summary, str) and re.search(
        r"(?<![^\s(\[\"'`])" + re.escape(token) + r"(?=[\s,;)\]\"'`]|\.(?:\s|\Z)|\Z)", summary) is not None


def read_saved_review(fabric: Any, principal_id: str, operation_id: str, workload_id: str) -> dict[str, Any]:
    """The host's saved record of one workflow review. The caller's read permission is checked first by the
    fabric's own output read; the text must hash to the recorded artifact and its summary to the recorded hash."""
    missing = "No saved workflow review can be read for that review_operation_id and review_workload_id"
    try:
        text, offset, shas = "", 0, set()
        for _ in range(MAX_REVIEW_PAGES):
            page = fabric.operation_output(operation_id, workload_id, principal_id=principal_id,
                                           offset=offset, limit=16000)
            text, offset = text + page["content"], page["next_offset"]
            shas.add(page["artifact"]["sha256"])
            if page["complete"]:
                break
        else:
            raise ValueError("too long")
        receipt = fabric.operation(operation_id)["outputs"][workload_id]
        recorded = receipt.get("review") or {}
        body = json.loads(text)
        summary = body["summary"]
        if (shas != {receipt["artifact"]["sha256"]} or hashlib.sha256(text.encode("utf-8")).hexdigest() not in shas
                or not isinstance(summary, str) or receipt.get("review_error")
                or hashlib.sha256(summary.encode("utf-8")).hexdigest() != recorded.get("summary_sha256")
                or body.get("verdict") != recorded.get("verdict")):
            raise ValueError("unverified")
    except (LookupError, TypeError, ValueError):
        raise PermissionError(missing) from None
    return {"operation_id": operation_id, "workload_id": workload_id, "role": receipt.get("role"),
            "capsule_id": receipt.get("capsule_id"), "verdict": recorded.get("verdict"), "summary": summary,
            "summary_verified": True}


def require_review(reader: Any, review: tuple[str, str] | None, *, reviewer_id: Any, cited_sha256: str,
                   cited_name: str) -> str:
    """Return the gate's reviewer only when its saved, approved review holds this action's exact approval token."""
    if not is_independent_reviewer_id(reviewer_id):
        raise PermissionError("The saved evaluation names a reviewer who cannot sign a skill review. Evaluate "
                              "again under a new run_id and nominate an independent " + NOMINEE_FIELD)
    token = approval_token(cited_name, cited_sha256)
    ask = (f"Ask reviewer capsule '{reviewer_id}' to approve a workflow review whose summary contains exactly "
           f"{token} (the {cited_name} alone is not enough), then send its review_operation_id and "
           "review_workload_id")
    if review is None or not callable(reader):
        raise PermissionError("An independent saved review is required. " + ask)
    record = reader(*review)
    if not isinstance(record, Mapping) or record.get("role") != "reviewer":
        raise PermissionError("That saved output is not a workflow review. " + ask)
    if record.get("capsule_id") != reviewer_id:
        raise PermissionError("That saved review was made by a different capsule. " + ask)
    if record.get("verdict") != "approved":
        raise PermissionError("That saved review did not approve. " + ask)
    summary = record.get("summary")
    if record.get("summary_verified") is not True or not cites_approval(summary, token):
        raise PermissionError("That saved review does not contain the exact approval token for this action. " + ask)
    return reviewer_id
