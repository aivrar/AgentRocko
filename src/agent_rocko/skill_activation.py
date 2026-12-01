"""C3: the person records canary results, activates a fully passed canary, then publishes the active skill.

Each action is a thin wrapper over the existing authorities, which keep every lifecycle rule: the learned-artifact
authority owns canary results and activation (every assignment passed, the stored gate binding, an unchanged
baseline), and the skill-package authority owns publication (an active artifact equal to the package, an
independent reviewer who is the gate's reviewer, only requested tools). Requests are checked by pattern and bound
before any disk access. Recording a result never activates; activating never publishes. Nothing here writes to
a database itself, and nothing here keeps a store of its own.

Activation and publication share one in-process lock, held for the whole of each call, so an activation can never
run between a publication's active check and the package authority's write. A publication review is built from
saved data alone: its time is the saved time of the artifact's canary-to-active transition, so identical requests
always build the same review and the later one is answered as a replay, also when they arrive together.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Mapping
from typing import Any

from . import skill_review_binding as _binding
from .agent_skill_packages import SkillPublicationReview
from .learned_artifact_authority import LearnedArtifactConflict
from .skill_qualification import _ID, _id_array, _match, _owned_skill

CANARY_RESULT_FIELDS = frozenset({"action", "capsule_id", "artifact_id", "assignment_id", "passed",
                                  "evidence_sha256"})
ACTIVATE_FIELDS = frozenset({"action", "capsule_id", "artifact_id"})
PUBLISH_FIELDS = frozenset({"action", "capsule_id", "package_id", "artifact_id", "allowed_roles",
                            "required_authorities", "approved_tools"})
PUBLISH_REVIEW_FIELDS = PUBLISH_FIELDS | set(_binding.REVIEW_FIELDS)  # C5: the optional saved independent review
MAX_PUBLISH_ROLES = 16
MAX_PUBLISH_AUTHORITIES = 16
MAX_PUBLISH_TOOLS = 16
MAX_REVIEW_EVIDENCE_HASHES = 256  # the publication review's own bound

_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
# The skill-package authority's own identifier and tool-name shapes, so a request it would refuse is refused here.
_PACKAGE_ID = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_TOOL = re.compile(r"\A[A-Za-z0-9_.-]{1,128}\Z")

# One lock for activation and publication in this process, held for the whole of each call. This module is the
# only product caller of the learned authority's activate, so no activation can slip between a publication's
# active check and its write. It is re-entrant and nothing waits on another thread while holding it.
_LIFECYCLE_LOCK = threading.RLock()


def _lower_ids(value: Any, field: str, maximum: int) -> tuple[str, ...]:
    items = _id_array(value, field, 1, maximum)
    for item in items:
        if _PACKAGE_ID.fullmatch(item) is None:
            raise ValueError(f"{field} must contain bounded lowercase identifiers")
    return items


def _tool_array(value: Any, field: str, maximum: int) -> tuple[str, ...]:
    # The length is checked first, so an oversized array is refused without walking it.
    if not isinstance(value, (list, tuple)) or len(value) > maximum:
        raise ValueError(f"{field} must be an array of 0 to {maximum} tool identifiers")
    items = tuple(sorted(_match(_TOOL, item, field) for item in value))
    if len(items) != len(set(items)):
        raise ValueError(f"{field} must not repeat an identifier")
    return items


def validate_canary_result_request(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Check every field by pattern and type alone; nothing is read from disk here."""
    passed = payload.get("passed")
    if type(passed) is not bool:
        raise ValueError("passed must be true or false")
    evidence = payload.get("evidence_sha256")
    if not isinstance(evidence, str) or _SHA256.fullmatch(evidence) is None:
        raise ValueError("evidence_sha256 must be 64 lowercase hexadecimal characters")
    return {"capsule_id": _match(_ID, payload.get("capsule_id"), "capsule_id"),
            "artifact_id": _match(_ID, payload.get("artifact_id"), "artifact_id"),
            "assignment_id": _match(_ID, payload.get("assignment_id"), "assignment_id"),
            "passed": passed, "evidence_sha256": evidence}


def validate_activate_request(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Check both identifiers by pattern alone; nothing is read from disk here."""
    return {"capsule_id": _match(_ID, payload.get("capsule_id"), "capsule_id"),
            "artifact_id": _match(_ID, payload.get("artifact_id"), "artifact_id")}


def validate_publish_request(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Check every identifier and array by pattern and bound alone; nothing is read from disk here."""
    return {"capsule_id": _match(_ID, payload.get("capsule_id"), "capsule_id"),
            "package_id": _match(_PACKAGE_ID, payload.get("package_id"), "package_id"),
            "artifact_id": _match(_ID, payload.get("artifact_id"), "artifact_id"),
            "allowed_roles": _lower_ids(payload.get("allowed_roles"), "allowed_roles", MAX_PUBLISH_ROLES),
            "required_authorities": _lower_ids(payload.get("required_authorities"), "required_authorities",
                                               MAX_PUBLISH_AUTHORITIES),
            "approved_tools": _tool_array(payload.get("approved_tools"), "approved_tools", MAX_PUBLISH_TOOLS)}


def _canary_counts(rows) -> dict[str, int]:
    return {"assignment_count": len(rows),
            "pending_assignments": sum(row["status"] == "pending" for row in rows),
            "passed_assignments": sum(row["status"] == "passed" for row in rows),
            "failed_assignments": sum(row["status"] == "failed" for row in rows)}


def record_canary_result(packages: Any, *, capsule_id: Any, artifact_id: Any, assignment_id: Any, passed: Any,
                         evidence_sha256: Any, clock_ns: Any = time.time_ns) -> dict[str, Any]:
    request = validate_canary_result_request({"capsule_id": capsule_id, "artifact_id": artifact_id,
                                              "assignment_id": assignment_id, "passed": passed,
                                              "evidence_sha256": evidence_sha256})
    artifact_id, assignment_id = request["artifact_id"], request["assignment_id"]
    learned, _ = _owned_skill(packages, request["capsule_id"], artifact_id)
    earlier = [row for row in learned.canary_snapshot(artifact_id) if row["assignment_id"] == assignment_id]
    replayed = bool(earlier) and earlier[0]["status"] != "pending"
    # The authority owns the result: only an assignment of this canary, one result per assignment, a repeat
    # only for the same result and evidence, and a failing result rejects the candidate.
    updated = learned.record_canary_result(artifact_id, assignment_id, passed=request["passed"],
                                           evidence_sha256=request["evidence_sha256"],
                                           observed_at_ns=max(int(clock_ns()), 1))
    counts = _canary_counts(learned.canary_snapshot(artifact_id))
    ready = updated.status == "canary" and counts["passed_assignments"] == counts["assignment_count"] > 0
    if updated.status == "rejected":
        next_step = ("A failing canary result rejected this candidate. It cannot be activated; propose a "
                     "changed candidate to try again.")
    elif ready:
        next_step = "Every assignment passed. Activation is a separate step and has not been performed."
    else:
        next_step = "Every remaining assignment must report a passing result before activation."
    return {"schema_version": 1, "artifact_id": artifact_id, "assignment_id": assignment_id,
            "passed": request["passed"], "evidence_sha256": request["evidence_sha256"],
            "status": updated.status, "revision": updated.revision, "replayed": replayed, **counts,
            "ready_to_activate": ready, "activation_performed": False, "publication_performed": False,
            "next_step": next_step}


def activate_skill(packages: Any, *, capsule_id: Any, artifact_id: Any,
                   clock_ns: Any = time.time_ns) -> dict[str, Any]:
    with _LIFECYCLE_LOCK:
        return _activate_locked(packages, capsule_id=capsule_id, artifact_id=artifact_id, clock_ns=clock_ns)


def _activate_locked(packages: Any, *, capsule_id: Any, artifact_id: Any, clock_ns: Any) -> dict[str, Any]:
    request = validate_activate_request({"capsule_id": capsule_id, "artifact_id": artifact_id})
    artifact_id = request["artifact_id"]
    learned, record = _owned_skill(packages, request["capsule_id"], artifact_id)
    if record.status not in ("canary", "active"):
        raise ValueError("Only a skill candidate in canary can be activated; this one is " + record.status)
    replayed = record.status == "active"
    # The authority owns the transition: every assignment passed, the stored gate binding still holds and the
    # baseline that was active when the canary began is still the active one.
    updated = learned.activate(artifact_id, observed_at_ns=max(int(clock_ns()), 1))
    counts = _canary_counts(learned.canary_snapshot(artifact_id))
    if replayed:
        # Say what this request did. Whether the skill has been published since is not this action's to report.
        next_step = ("No new activation was performed: this skill was already active. Publication is a separate "
                     "step with its own review of roles, authorities and tools.")
    else:
        next_step = ("The skill is now active. Publication is a separate step with its own review of roles, "
                     "authorities and tools, and this request did not perform it.")
    return {"schema_version": 1, "artifact_id": artifact_id, "status": updated.status,
            "revision": updated.revision, "evaluation_sha256": updated.evaluation_sha256, "replayed": replayed,
            **counts, "activation_performed": updated.status == "active", "publication_performed": False,
            "next_step": next_step}


def publication_evidence(learned: Any, artifact_id: str) -> tuple[str, ...]:
    """The host's own evidence for a publication review: the stored outcome and regression hashes and every
    canary assignment's evidence hash. Nothing a caller sends takes part."""
    snapshot = learned.evaluation_snapshot(artifact_id)
    rows = learned.canary_snapshot(artifact_id)
    base = {snapshot["outcome_sha256"], snapshot["regression_sha256"]}
    canary = {row["evidence_sha256"] for row in rows if row["evidence_sha256"]}
    if len(base | canary) > MAX_REVIEW_EVIDENCE_HASHES:
        # A review holds at most 256 hashes. A larger canary is bound by one hash over its ordered rows.
        encoded = json.dumps([[row["assignment_id"], row["status"], row["evidence_sha256"]] for row in rows],
                             ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        canary = {hashlib.sha256(encoded).hexdigest()}
    return tuple(sorted(base | canary))


def saved_activation_ns(learned: Any, artifact_id: str) -> int:
    """The saved time of this artifact's canary-to-active transition, read from the learned store's own ledger."""
    times = [item["observed_at_ns"] for item in learned.transition_snapshot(artifact_id)
             if item["from_status"] == "canary" and item["to_status"] == "active"]
    if not times:
        raise ValueError("This skill has no saved canary activation, so it cannot be published here")
    return int(times[-1])


def publish_active_skill(packages: Any, *, capsule_id: Any, package_id: Any, artifact_id: Any, allowed_roles: Any,
                         required_authorities: Any, approved_tools: Any, reviewer_id: Any,
                         review_operation_id: Any = None, review_workload_id: Any = None,
                         review_reader: Any = None) -> dict[str, Any]:
    with _LIFECYCLE_LOCK:
        return _publish_locked(packages, capsule_id=capsule_id, package_id=package_id, artifact_id=artifact_id,
                               allowed_roles=allowed_roles, required_authorities=required_authorities,
                               approved_tools=approved_tools, reviewer_id=reviewer_id,
                               bound=(review_operation_id, review_workload_id), review_reader=review_reader)


def _publish_locked(packages: Any, *, capsule_id: Any, package_id: Any, artifact_id: Any, allowed_roles: Any,
                    required_authorities: Any, approved_tools: Any, reviewer_id: Any,
                    bound: tuple = (None, None), review_reader: Any = None) -> dict[str, Any]:
    request = validate_publish_request({"capsule_id": capsule_id, "package_id": package_id,
                                        "artifact_id": artifact_id, "allowed_roles": allowed_roles,
                                        "required_authorities": required_authorities,
                                        "approved_tools": approved_tools})
    bound_review = _binding.review_ref(*bound)  # by pattern, before any disk read
    # C5: the digest an independent publication review must approve, as approve-publish:<publication_sha256>;
    # pure, so a refusal can hand the exact token to the person.
    publication_sha256 = _binding.publication_sha256(request)
    if bound_review is None and (not isinstance(reviewer_id, str) or _PACKAGE_ID.fullmatch(reviewer_id) is None
                                 or reviewer_id in _binding.RESERVED_REVIEWERS):
        # The publication review can only name a bounded lowercase reviewer; say so before reading anything.
        raise PermissionError("This sign-in cannot be named as a skill publication reviewer; nominate an independent "
                              "reviewer_capsule_id when evaluating. Send the review_operation_id and "
                              "review_workload_id of the gate reviewer's saved, approved review whose summary "
                              "contains exactly "
                              + _binding.approval_token("publication_sha256", publication_sha256))
    artifact_id, package_id = request["artifact_id"], request["package_id"]
    learned, record = _owned_skill(packages, request["capsule_id"], artifact_id)
    if record.status != "active":
        raise ValueError("Only an active skill can be published; this one is " + record.status)
    package = packages.load(package_id)
    if artifact_id != f"skill.{package.skill_name}.{package.package_manifest_sha256[:16]}":
        raise ValueError("The skill package does not belong to this learned skill")
    # C5: the caller is never the reviewer. The gate's reviewer capsule signs, and only through its own saved,
    # approved workflow review holding the approve-publish token of exactly this publication. Even a caller who
    # is that reviewer must bind that saved review; nothing is written before this.
    if bound_review is None:
        raise PermissionError("Publishing is only for the skill's gate reviewer, through its saved, approved review: "
                              "send review_operation_id and review_workload_id of a review whose summary contains "
                              "exactly " + _binding.approval_token("publication_sha256", publication_sha256))
    reviewer_id = _binding.require_review(
        review_reader, bound_review, reviewer_id=learned.evaluation_snapshot(artifact_id)["gate"]["reviewer_id"],
        cited_sha256=publication_sha256, cited_name="publication_sha256")
    # Every value of the review is the request's or saved data. Its time is the saved activation time, never
    # the clock, so an identical request always builds the same review and the authority answers the later one
    # as a replay; a request that differs in any reviewed value builds another review and is refused.
    review = SkillPublicationReview(
        schema_version=1, package_id=package_id, learned_artifact_id=artifact_id, reviewer_id=reviewer_id,
        approved=True, allowed_roles=request["allowed_roles"],
        required_authorities=request["required_authorities"], approved_tools=request["approved_tools"],
        evidence_sha256=publication_evidence(learned, artifact_id),
        observed_at_ns=saved_activation_ns(learned, artifact_id))
    # The authority owns publication: an approving reviewer who is not the importer and is the gate's reviewer,
    # only tools the package requested, an active artifact with this package's exact content, and its evidence.
    skill, replayed = packages.publish_active(package_id, review)
    # Look again after the write: the artifact must still be the active one for its skill name.
    updated = learned.state(artifact_id)
    serving = learned.resolve("skill", package.skill_name)
    if updated.status != "active" or serving is None or serving.artifact_id != artifact_id:
        raise LearnedArtifactConflict("The skill stopped being active while it was being published; it is "
                                      + updated.status + " now. Check the skill before relying on it.")
    return {"schema_version": 1, "artifact_id": artifact_id, "package_id": package_id,
            "skill_name": package.skill_name, "skill_version": skill.version, "status": updated.status,
            "revision": updated.revision, "replayed": replayed, "reviewer_id": review.reviewer_id,
            "allowed_roles": list(review.allowed_roles),
            "required_authorities": list(review.required_authorities),
            "approved_tools": list(review.approved_tools), "evidence_count": len(review.evidence_sha256),
            "review_sha256": hashlib.sha256(json.dumps(review.as_dict(), ensure_ascii=False, allow_nan=False,
                                                       sort_keys=True, separators=(",", ":")).encode("utf-8")
                                            ).hexdigest(),
            "observed_at_ns": review.observed_at_ns, "publication_sha256": publication_sha256,
            "activation_performed": False, "publication_performed": True,
            "next_step": "The skill is published for the reviewed roles and authorities. Changing them needs a "
                         "new candidate and its own review."}
