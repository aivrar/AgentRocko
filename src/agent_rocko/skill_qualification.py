"""C2: the person qualifies a shadow skill candidate from one saved suite run, then starts its canary.

Qualifying checks every identifier before any disk access, reads the saved run without creating storage, and
treats the person's call as the gate review of that run's exact result manifests. A run that does not pass the
frozen held-out gate writes nothing. A passing run records one failure replay per named development case and
qualifies the candidate through the existing benchmarked-learning authority. Starting a canary hands the exact
assignment set to the existing learned-artifact authority. Neither action activates or publishes a skill.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import learned_artifact_authority as _learned
from . import skill_review_binding as _binding
from .benchmarked_learning import BenchmarkedLearningAuthority
from .historical_failure_curriculum import HistoricalFailureCurriculum, HistoricalFailureReplay
from .policy_evaluation import HeldOutPolicyEvaluator, PolicyEvaluationOutcome, PolicyGateReview
from .skill_suite_runs import SkillSuiteRun, SkillSuiteRunStore

QUALIFY_FIELDS = frozenset({"action", "capsule_id", "artifact_id", "run_id", "failure_case_ids"})
QUALIFY_REVIEW_FIELDS = QUALIFY_FIELDS | set(_binding.REVIEW_FIELDS)  # C5: the optional saved independent review
CANARY_FIELDS = frozenset({"action", "capsule_id", "artifact_id", "assignment_ids"})
MAX_QUALIFY_FAILURE_CASES = 32
REPLAY_PREFIX = "skill-qualify/"
UNAVAILABLE = "Skill candidate is not available"

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_RUN_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_OUTCOME_FIELDS = ("passed", "reason", "case_count", "wins", "losses", "ties", "acceptance_regressions",
                   "quality_regressions", "baseline_accepted_count", "candidate_accepted_count",
                   "one_sided_sign_p_millionths")


def _match(pattern: re.Pattern, value: Any, field: str) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _id_array(value: Any, field: str, minimum: int, maximum: int) -> tuple[str, ...]:
    # The length is checked first, so an oversized array is refused without walking it.
    if not isinstance(value, (list, tuple)) or not minimum <= len(value) <= maximum:
        raise ValueError(f"{field} must be an array of {minimum} to {maximum} identifiers")
    items = tuple(sorted(_match(_ID, item, field) for item in value))
    if len(items) != len(set(items)):
        raise ValueError(f"{field} must not repeat an identifier")
    return items


def validate_qualify_request(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Check every identifier and the case array by pattern and bound alone; nothing is read from disk here."""
    return {"capsule_id": _match(_ID, payload.get("capsule_id"), "capsule_id"),
            "artifact_id": _match(_ID, payload.get("artifact_id"), "artifact_id"),
            "run_id": _match(_RUN_ID, payload.get("run_id"), "run_id"),
            "failure_case_ids": _id_array(payload.get("failure_case_ids"), "failure_case_ids", 1,
                                          MAX_QUALIFY_FAILURE_CASES)}


def validate_canary_request(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Check every identifier and the assignment array by pattern and bound alone; nothing is read from disk."""
    return {"capsule_id": _match(_ID, payload.get("capsule_id"), "capsule_id"),
            "artifact_id": _match(_ID, payload.get("artifact_id"), "artifact_id"),
            "assignment_ids": _id_array(payload.get("assignment_ids"), "assignment_ids",
                                        _learned.MIN_CANARY_ASSIGNMENTS, _learned.MAX_CANARY_ASSIGNMENTS)}


def replay_id_for(run_id: str, case_id: str) -> str:
    """One replay ID per run and case: a repeat finds the same replay and cannot record a second one."""
    return REPLAY_PREFIX + hashlib.sha256((run_id + "\n" + case_id).encode("utf-8")).hexdigest()


def _canonical(value: Mapping[str, Any]) -> bytes:
    return json.dumps(dict(value), ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _owned_skill(packages: Any, capsule_id: str, artifact_id: str):
    if packages is None:
        raise ValueError("Skill candidate storage is unavailable")
    learned = packages.learned_artifacts
    try:
        record = learned.state(artifact_id)
    except KeyError:
        raise ValueError(UNAVAILABLE) from None
    candidate = record.candidate
    if candidate.artifact_type != "skill" or candidate.proposer_id != capsule_id:
        raise ValueError(UNAVAILABLE)
    return learned, record


def _saved_run(learned: Any, run_id: str) -> SkillSuiteRun:
    """A read-only lookup: it never creates the directory or the database and never changes the journal mode."""
    missing = "No saved skill suite run has this run_id; evaluate the candidate first"
    run_id = _match(_RUN_ID, run_id, "run_id")
    # The same file the store uses. The store itself is not opened: constructing it creates the directory,
    # opens the database for writing, resets its journal mode and creates its table.
    database = Path(os.path.abspath(os.fspath(learned.root))) / "skill-suite-runs.sqlite3"
    if not database.is_file():
        raise ValueError(missing)
    try:
        connection = sqlite3.connect("file:" + urllib.parse.quote(str(database)) + "?mode=ro", uri=True,
                                     timeout=5, isolation_level=None)
    except sqlite3.Error:
        raise ValueError(missing) from None
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        # The store's own read: byte bound, hash, run ID, gate and result-manifest identity are all re-checked.
        run = SkillSuiteRunStore._read(connection, run_id)
    except sqlite3.Error:
        raise ValueError(missing) from None
    finally:
        connection.close()
    if run is None:
        raise ValueError(missing)
    return run


def _curriculum_rows(state_root: Path, case_ids, replay_ids):
    """Read only: each named case's split and any replay already saved under these replay IDs."""
    database = Path(state_root).absolute() / "learning" / "failures" / "curriculum.sqlite3"
    splits: dict[str, str] = {}
    replays: dict[str, HistoricalFailureReplay] = {}
    if not database.is_file():
        return splits, replays
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        for case_id in case_ids:
            row = connection.execute("SELECT split FROM failure_cases WHERE case_id=?", (case_id,)).fetchone()
            if row is not None:
                splits[case_id] = row[0]
        for replay_id in replay_ids:
            row = connection.execute("SELECT replay_json FROM failure_replays WHERE replay_id=?",
                                     (replay_id,)).fetchone()
            if row is not None:
                replays[replay_id] = HistoricalFailureCurriculum._decode_replay(bytes(row[0]))
    finally:
        connection.close()
    return splits, replays


def _outcome_summary(outcome: Mapping[str, Any]) -> dict[str, Any]:
    return {field: outcome[field] for field in _OUTCOME_FIELDS}


def _qualified_result(learned: Any, run: SkillSuiteRun, run_sha256: str, case_ids, *, replayed: bool):
    record = learned.state(run.artifact_id)
    evidence = learned.evaluation_snapshot(run.artifact_id)
    replays = [HistoricalFailureReplay.from_dict(item) for item in evidence["regression"]["replays"]]
    if (record.status != "qualified" or evidence["gate_sha256"] != run.gate_sha256
            or record.evaluation_sha256 != evidence["outcome_sha256"]):
        raise ValueError("This skill candidate was already qualified from a different saved run")
    if (tuple(item.case_id for item in replays) != tuple(case_ids)
            or any(item.replay_id != replay_id_for(run.run_id, item.case_id)
                   or run_sha256 not in item.evidence_sha256
                   or evidence["outcome_sha256"] not in item.evidence_sha256 for item in replays)):
        raise ValueError("This skill candidate was already qualified with different failure cases")
    return {"schema_version": 1, "artifact_id": run.artifact_id, "run_id": run.run_id, "qualified": True,
            "status": record.status, "revision": record.revision, "replayed": replayed,
            "reviewer_id": run.gate.reviewer_id,
            "gate_id": run.gate.gate_id, "gate_sha256": evidence["gate_sha256"], "run_sha256": run_sha256,
            "outcome_sha256": evidence["outcome_sha256"], "regression_sha256": evidence["regression_sha256"],
            "outcome": _outcome_summary(evidence["outcome"]),
            "failure_case_ids": [item.case_id for item in replays],
            "replay_ids": [item.replay_id for item in replays],
            "replay_sha256": [item.sha256() for item in replays],
            "canary_started": False, "activation_performed": False, "publication_performed": False,
            "next_step": "The candidate is qualified only. A canary with explicit assignments, activation and "
                         "an independently reviewed publication are separate later steps."}


def qualify_candidate(packages: Any, *, capsule_id: Any, artifact_id: Any, run_id: Any, failure_case_ids: Any,
                      reviewer_id: Any, review_operation_id: Any = None, review_workload_id: Any = None,
                      review_reader: Any = None, clock_ns: Any = time.time_ns) -> dict[str, Any]:
    request = validate_qualify_request({"capsule_id": capsule_id, "artifact_id": artifact_id, "run_id": run_id,
                                        "failure_case_ids": failure_case_ids})
    review = _binding.review_ref(review_operation_id, review_workload_id)  # by pattern, before any disk read
    artifact_id, run_id, case_ids = request["artifact_id"], request["run_id"], request["failure_case_ids"]
    learned, record = _owned_skill(packages, request["capsule_id"], artifact_id)
    run = _saved_run(learned, run_id)
    if run.artifact_id != artifact_id:
        raise ValueError("The saved skill suite run belongs to a different skill candidate")
    if run.content_sha256 != record.candidate.content_sha256:
        raise ValueError("The saved skill suite run evaluated different skill content")
    gate = run.gate
    run_sha256 = hashlib.sha256(_canonical(run.as_dict())).hexdigest()
    # C5: the gate's reviewer signs, never whoever calls. Every call, even one by that reviewer, must bind that
    # reviewer capsule's saved, approved workflow review holding approve-qualify:<run_sha256> of this exact run.
    # Nothing is written before this.
    if review is None:
        token = _binding.approval_token("run_sha256", run_sha256)
        if reviewer_id != gate.reviewer_id:
            raise PermissionError("The saved skill suite run names a different reviewer; only that reviewer's saved, "
                                  "approved review whose summary contains exactly " + token + " can qualify from it")
        raise PermissionError("Qualifying needs the gate reviewer's saved, approved review whose summary contains "
                              "exactly " + token + "; send review_operation_id and review_workload_id")
    _binding.require_review(review_reader, review, reviewer_id=gate.reviewer_id, cited_sha256=run_sha256,
                            cited_name="run_sha256")
    reviewer_id = gate.reviewer_id
    if record.status == "qualified":
        return _qualified_result(learned, run, run_sha256, case_ids, replayed=True)
    if record.status != "shadow":
        raise ValueError("Only a shadow skill candidate can be qualified; this one is " + record.status)
    state_root = Path(packages.root).parent.parent
    replay_ids = {case_id: replay_id_for(run_id, case_id) for case_id in case_ids}
    splits, saved_replays = _curriculum_rows(state_root, case_ids, replay_ids.values())
    # An earlier call may have saved replays and then been refused (for example, the baseline was no longer
    # active). Its review time is reused, so this call rebuilds the same outcome and the same replays.
    earlier = [saved_replays[replay_ids[case_id]] for case_id in case_ids if replay_ids[case_id] in saved_replays]
    observed_at_ns = earlier[0].observed_at_ns if earlier else max(int(clock_ns()), 1)
    manifests = run.manifests()
    # The gate review approves exactly this saved run's two result manifests, in the gate reviewer's name.
    review = PolicyGateReview(1, gate.gate_id, artifact_id, reviewer_id, True,
                              manifests["baseline_results_sha256"], manifests["candidate_results_sha256"],
                              run_sha256, observed_at_ns)
    outcome: PolicyEvaluationOutcome = HeldOutPolicyEvaluator.evaluate(
        gate, run.baseline, run.candidate, review, completed_at_ns=observed_at_ns)
    outcome_sha256 = outcome.sha256()
    if not outcome.passed:
        # Nothing was written: no replay, no qualification, no storage created.
        return {"schema_version": 1, "artifact_id": artifact_id, "run_id": run_id, "qualified": False,
                "status": record.status, "revision": record.revision, "replayed": False,
                "gate_id": gate.gate_id, "gate_sha256": run.gate_sha256, "run_sha256": run_sha256,
                "outcome_sha256": outcome_sha256, "outcome": _outcome_summary(outcome.as_dict()),
                "failure_case_ids": list(case_ids), "replay_ids": [], "replay_sha256": [],
                "canary_started": False, "activation_performed": False, "publication_performed": False,
                "next_step": "The saved run did not pass the held-out gate, so nothing was recorded. "
                             "Evaluate again under a new run_id after changing the candidate or the model route."}
    for case_id in case_ids:
        if case_id not in splits:
            raise ValueError("failure_case_ids names a case that was not admitted: " + case_id)
        if splits[case_id] == "held_out":
            raise ValueError("failure_case_ids names a held_out case; only development cases can be attested: "
                             + case_id)
    curriculum = HistoricalFailureCurriculum(state_root, operation_log=getattr(packages, "operation_log", None))
    # The person's attestation, bound to a passing held-out run: no fixture is re-executed here. Each replay
    # says that this person, as the gate's reviewer, accepts the named development failure as covered by the
    # candidate on the strength of the passing run, and carries the saved run's hash and the outcome's hash so
    # the claim can never stand for another run or another outcome.
    replays = []
    for case_id in case_ids:
        replay, _ = curriculum.record_replay(HistoricalFailureReplay(
            schema_version=1, replay_id=replay_ids[case_id], case_id=case_id, policy_artifact_id=artifact_id,
            evaluator_id=gate.evaluator_id, passed=True, evidence_sha256=(run_sha256, outcome_sha256),
            observed_at_ns=observed_at_ns))
        replays.append(replay)
    # The authority picks each case's passing replay itself; qualify only when it picks the ones just attested.
    if curriculum.require_passing_replays(artifact_id, case_ids) != tuple(replays):
        raise ValueError("A failure case already has a passing replay from a different run for this candidate; "
                         "qualify from that run or name other failure cases")
    BenchmarkedLearningAuthority(learned, curriculum).qualify_candidate(
        artifact_id, gate, outcome, required_failure_case_ids=case_ids, observed_at_ns=observed_at_ns)
    return _qualified_result(learned, run, run_sha256, case_ids, replayed=False)


def begin_canary(packages: Any, *, capsule_id: Any, artifact_id: Any, assignment_ids: Any,
                 clock_ns: Any = time.time_ns) -> dict[str, Any]:
    request = validate_canary_request({"capsule_id": capsule_id, "artifact_id": artifact_id,
                                       "assignment_ids": assignment_ids})
    artifact_id, assignments = request["artifact_id"], request["assignment_ids"]
    learned, record = _owned_skill(packages, request["capsule_id"], artifact_id)
    if record.status not in ("qualified", "canary"):
        raise ValueError("Only a qualified skill candidate can enter canary; this one is " + record.status)
    replayed = record.status == "canary"
    # The authority owns the transition: it re-checks the stored gate binding, allows one canary per skill
    # name, and answers a repeat only for the same assignment set.
    updated = learned.begin_canary(artifact_id, assignments, observed_at_ns=max(int(clock_ns()), 1))
    rows = learned.canary_snapshot(artifact_id)
    return {"schema_version": 1, "artifact_id": artifact_id, "status": updated.status,
            "revision": updated.revision, "evaluation_sha256": updated.evaluation_sha256, "replayed": replayed,
            "assignment_ids": [row["assignment_id"] for row in rows], "assignment_count": len(rows),
            "pending_assignments": sum(row["status"] == "pending" for row in rows),
            "activation_performed": False, "publication_performed": False,
            "next_step": "Only these explicit assignments observe the candidate. Every assignment must report a "
                         "result before activation, and publication needs its own independent review."}
