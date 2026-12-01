"""Read-only host-truth readers for orchestrators.read: skill_suite_run and skill_artifact_state.

Both answer only from the host's saved stores and change nothing. A record is returned only when host data binds it
to the asking capsule (the learned artifact's proposer); anything else, including a missing store, a tampered row, a
wrong storage type or a database in WAL mode, gives the same not_found answer. Every database is opened as a
`file:` URI with mode=ro (the package database is ATTACHed the same way), is never created, and is read in one
BEGIN..ROLLBACK transaction on one connection. SQL bounds are byte-safe for each column's writer storage type.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import learned_artifact_authority as _learned
from .bounded_json import loads_bounded_json
from .policy_evaluation import (
    POLICY_EVALUATION_SCHEMA_VERSION,
    HeldOutPolicyEvaluator,
    HeldOutPolicyGate,
    PolicyEvaluationError,
    PolicyEvaluationOutcome,
    PolicyGateReview,
    validate_policy_gate_binding,
)
from .skill_suite_runs import SkillSuiteRun, _canonical

SUITE_RUN_FIELDS = frozenset({"action", "capsule_id", "run_id", "artifact_id"})
ARTIFACT_STATE_FIELDS = frozenset({"action", "capsule_id", "artifact_id"})
NOT_FOUND = {"found": False, "status": "not_found"}
MAX_CANARY_ROWS = 256

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_RUN_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_SKILL_NAME = re.compile(r"\A[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_STATUS = re.compile(r"\A[a-z_]{1,32}\Z")
_SQLITE_MAGIC = b"SQLite format 3\x00"


class _Unavailable(Exception):
    """Internal: the record cannot be bound, verified or read; always answered as not_found."""


def _not_found() -> dict[str, Any]:
    return dict(NOT_FOUND)


def _limit() -> int:
    return _learned.MAX_LEARNED_ARTIFACT_BYTES


def _validated(payload: Mapping[str, Any], allowed: frozenset[str], required: tuple[str, ...],
               optional: tuple[str, ...] = ()) -> dict[str, str]:
    """Bounded inputs, checked before any storage is touched; unknown fields are rejected."""
    if not isinstance(payload, Mapping):
        raise ValueError("request must be an object")
    unexpected = sorted(str(name) for name in set(payload) - allowed)
    if unexpected:
        raise ValueError("Request contains unsupported fields: " + ", ".join(unexpected)
                         + ". Allowed: " + ", ".join(sorted(allowed)))
    values: dict[str, str] = {}
    for name in required + optional:
        value = payload.get(name)
        if value is None and name in optional:
            continue
        pattern = _RUN_ID if name == "run_id" else _ID
        if not isinstance(value, str) or pattern.fullmatch(value) is None:
            raise ValueError(f"{name} must be a bounded opaque identifier")
        values[name] = value
    return values


# ---- byte-safe SQL bounds -------------------------------------------------------------------------------------

def _text_sql(column: str, cap: int) -> str:
    """A TEXT column the writer stored as text: bounded in bytes (not characters), so an embedded NUL or a
    multibyte value over the cap yields NULL instead of its bytes."""
    return (f"CASE WHEN typeof({column})='text' AND length(CAST({column} AS BLOB)) BETWEEN 1 AND {int(cap)} "
            f"THEN {column} END")


def _blob_sql(column: str, cap: int) -> str:
    """A BLOB column the writer stored as a blob, within the byte cap."""
    return f"CASE WHEN typeof({column})='blob' AND length({column}) BETWEEN 1 AND {int(cap)} THEN {column} END"


def _text(value: Any, pattern: re.Pattern) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise _Unavailable("text")
    return value


def _blob(value: Any) -> bytes:
    if not isinstance(value, bytes) or not 1 <= len(value) <= _limit():
        raise _Unavailable("blob")
    return value


def _sha256(value: Any) -> str:
    return _text(value, _SHA256)


# ---- read-only opens --------------------------------------------------------------------------------------------

def _readable_database(path: Path) -> bool:
    """True only for an existing regular SQLite file that is not WAL (header bytes 18 and 19 are not 2) and has no
    -wal or -shm sibling. Raw file reads only: no SQLite connection is made here."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        return False
    for suffix in ("-wal", "-shm"):
        if Path(str(path) + suffix).exists() or Path(str(path) + suffix).is_symlink():
            raise _Unavailable("wal")
    try:
        with path.open("rb") as stream:
            header = stream.read(100)
    except OSError:
        raise _Unavailable("header") from None
    if len(header) < 100 or not header.startswith(_SQLITE_MAGIC):
        raise _Unavailable("header")
    if header[18] == 2 or header[19] == 2:
        raise _Unavailable("wal")
    return True


def _uri(path: Path) -> str:
    return "file:" + urllib.parse.quote(str(Path(path).absolute()), safe="/") + "?mode=ro"


class _Snapshot:
    """One mode=ro connection (with optional mode=ro ATTACHes) holding one BEGIN..ROLLBACK read transaction."""

    def __init__(self, primary: Path, attach: Mapping[str, Path] | None = None) -> None:
        self.connection = None
        self.attached: set[str] = set()
        if not _readable_database(primary):
            raise _Unavailable("missing")
        extras = {}
        for alias, target in (attach or {}).items():
            if _readable_database(target):
                extras[alias] = target
        self.connection = sqlite3.connect(_uri(primary), uri=True, timeout=5, isolation_level=None)
        try:
            self.connection.execute("PRAGMA query_only=ON")
            for alias, target in extras.items():  # ATTACH cannot run inside a transaction, so it comes first
                self.connection.execute(f"ATTACH DATABASE ? AS {alias}", (_uri(target),))
                self.attached.add(alias)
            self.connection.execute("BEGIN")
        except BaseException:
            self.connection.close()
            raise

    def __enter__(self) -> "_Snapshot":
        return self

    def __exit__(self, *_exc: Any) -> None:
        try:
            self.connection.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        finally:
            self.connection.close()

    def one(self, sql: str, parameters: tuple = ()) -> tuple | None:
        return self.connection.execute(sql, parameters).fetchone()

    def many(self, sql: str, parameters: tuple = ()) -> list[tuple]:
        return self.connection.execute(sql, parameters).fetchall()


def _paths(packages: Any) -> tuple[Path, Path, Path]:
    """The three databases, derived from the package authority's root like the failure-case reader does."""
    root = getattr(packages, "root", None)
    if root is None:
        raise _Unavailable("storage")
    state_root = Path(root).parent.parent
    return (state_root / "learning" / "learned-artifacts.sqlite3",
            state_root / "learning" / "skill-suite-runs.sqlite3",
            Path(root) / "skill-packages.sqlite3")


# ---- learned artifact rows --------------------------------------------------------------------------------------

def _artifact(snapshot: _Snapshot, schema: str, artifact_id: str, capsule_id: str):
    """The learned skill artifact's record, only when its host data binds it to capsule_id."""
    table = f"{schema}learned_artifacts"
    row = snapshot.one(
        "SELECT " + ", ".join((
            _text_sql("artifact_id", 256), _text_sql("artifact_type", 32), _text_sql("scope_id", 256),
            _text_sql("status", 32), "typeof(evaluation_sha256)", _text_sql("evaluation_sha256", 64),
            _blob_sql("candidate_json", _limit()))) + f" FROM {table} WHERE artifact_id=?", (artifact_id,))
    if row is None:
        raise _Unavailable("unknown")
    stored_id, kind, scope_id, status, evaluation_kind, evaluation, encoded = row
    if _text(stored_id, _ID) != artifact_id or _text(kind, _STATUS) != "skill":
        raise _Unavailable("identity")
    if _text(status, _STATUS) not in _learned.LEARNED_ARTIFACT_STATUSES:  # F5
        raise _Unavailable("status")
    if evaluation_kind == "null":
        evaluation = None
    elif evaluation_kind != "text" or _sha256(evaluation) != evaluation:
        raise _Unavailable("evaluation")
    try:
        candidate = _learned.LearnedArtifactCandidate.from_dict(
            loads_bounded_json(_blob(encoded), max_bytes=_limit()))
    except (LookupError, TypeError, ValueError):
        raise _Unavailable("candidate") from None
    if (candidate.artifact_id != artifact_id or candidate.artifact_type != "skill"
            or candidate.scope_id != _text(scope_id, _ID) or candidate.proposer_id != capsule_id):
        raise _Unavailable("not bound to this capsule")
    return candidate, status, evaluation


# ---- skill_suite_run --------------------------------------------------------------------------------------------

def read_skill_suite_run(packages: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    request = _validated(payload, SUITE_RUN_FIELDS, ("capsule_id", "run_id"), ("artifact_id",))
    try:
        learned_db, runs_db, _ = _paths(packages)
        with _Snapshot(runs_db, {"learned": learned_db}) as snapshot:
            if "learned" not in snapshot.attached:
                raise _Unavailable("no learned store")
            return _suite_run(snapshot, request)
    except (_Unavailable, sqlite3.Error, LookupError, TypeError, ValueError, OSError, PolicyEvaluationError):
        return _not_found()


def _suite_run(snapshot: _Snapshot, request: dict[str, str]) -> dict[str, Any]:
    limit = _limit()
    row = snapshot.one(
        "SELECT " + ", ".join((
            _text_sql("run_id", 128), _text_sql("gate_sha256", 64), _text_sql("baseline_results_sha256", 64),
            _text_sql("candidate_results_sha256", 64), _text_sql("record_sha256", 64),
            _blob_sql("record_json", limit))) + " FROM skill_suite_runs WHERE run_id=?", (request["run_id"],))
    if row is None:
        raise _Unavailable("unknown")
    run_id, gate_sha, baseline_sha, candidate_sha, record_sha, encoded = row
    encoded = _blob(encoded)
    if (_text(run_id, _RUN_ID) != request["run_id"]
            or hashlib.sha256(encoded).hexdigest() != _sha256(record_sha)):
        raise _Unavailable("record hash")
    # F3: the same checks SkillSuiteRunStore._read makes: schema version and fields, gate, case sequence, result
    # manifests and canonical bytes. The constructor rejects swapped or foreign case results.
    run = SkillSuiteRun.from_dict(loads_bounded_json(encoded, max_bytes=limit))
    manifests = run.manifests()
    if (run.run_id != request["run_id"] or _canonical(run.as_dict()) != encoded
            or run.gate_sha256 != _sha256(gate_sha)
            or manifests["baseline_results_sha256"] != _sha256(baseline_sha)
            or manifests["candidate_results_sha256"] != _sha256(candidate_sha)):
        raise _Unavailable("run differs from its hashes")
    if "artifact_id" in request and request["artifact_id"] != run.artifact_id:
        raise _Unavailable("artifact")
    gate = run.gate
    candidate, _status, _evaluation = _artifact(snapshot, "learned.", run.artifact_id, request["capsule_id"])
    if (gate.proposer_id != candidate.proposer_id or gate.baseline_artifact_id != candidate.baseline_artifact_id
            or gate.candidate_artifact_id != candidate.artifact_id
            or run.content_sha256 != candidate.content_sha256):
        raise _Unavailable("run differs from its artifact")
    # The statistical gate on the saved results. No independent review is applied here, so `passed` is the
    # numbers' verdict only; qualification still needs the review (see skill_artifact_state).
    review = PolicyGateReview(POLICY_EVALUATION_SCHEMA_VERSION, gate.gate_id, gate.candidate_artifact_id,
                              gate.reviewer_id, True, manifests["baseline_results_sha256"],
                              manifests["candidate_results_sha256"], record_sha, run.created_at_ns)
    outcome = HeldOutPolicyEvaluator.evaluate(gate, run.baseline, run.candidate, review,
                                              completed_at_ns=run.created_at_ns)
    return {
        "found": True, "action": "skill_suite_run", "run_id": run.run_id, "artifact_id": run.artifact_id,
        "model_route_ref": run.model_route_ref, "content_sha256": run.content_sha256, "run_sha256": record_sha,
        "gate": {"gate_id": gate.gate_id, "reviewer_id": gate.reviewer_id,
                 "baseline_artifact_id": gate.baseline_artifact_id, "proposer_id": gate.proposer_id,
                 "held_out_fixture_sha256": gate.held_out_fixture_sha256,
                 "case_manifest_sha256": gate.case_manifest_sha256, "case_ids": list(gate.case_ids)},
        "evaluation": {
            "case_count": outcome.case_count, "baseline_accepted": outcome.baseline_accepted_count,
            "candidate_accepted": outcome.candidate_accepted_count, "wins": outcome.wins, "losses": outcome.losses,
            "ties": outcome.ties, "acceptance_regressions": outcome.acceptance_regressions,
            "quality_regressions": outcome.quality_regressions,
            "one_sided_sign_p_millionths": outcome.one_sided_sign_p_millionths, "passed": outcome.passed,
            "reason": outcome.reason, "independent_review_applied": False},
        "cases": [{"case_id": before.case_id, "baseline_passed": before.accepted, "candidate_passed": after.accepted}
                  for before, after in zip(run.baseline, run.candidate)],
    }


# ---- skill_artifact_state ---------------------------------------------------------------------------------------

def read_skill_artifact_state(packages: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    request = _validated(payload, ARTIFACT_STATE_FIELDS, ("capsule_id", "artifact_id"))
    try:
        learned_db, _, packages_db = _paths(packages)
        with _Snapshot(learned_db, {"pkg": packages_db}) as snapshot:
            return _artifact_state(snapshot, request)
    except (_Unavailable, sqlite3.Error, LookupError, TypeError, ValueError, OSError, PolicyEvaluationError):
        return _not_found()


def _qualification(snapshot: _Snapshot, artifact_id: str, record_evaluation: str | None) -> dict[str, Any] | None:
    limit = _limit()
    row = snapshot.one(
        "SELECT " + ", ".join((
            _text_sql("artifact_id", 256), _text_sql("gate_sha256", 64), _text_sql("outcome_sha256", 64),
            _blob_sql("gate_json", limit), _blob_sql("outcome_json", limit)))
        + " FROM learned_evaluations WHERE artifact_id=?", (artifact_id,))
    if row is None:
        return None
    stored_id, gate_sha, outcome_sha, gate_json, outcome_json = row
    if _text(stored_id, _ID) != artifact_id:
        raise _Unavailable("evaluation identity")
    gate_json, outcome_json = _blob(gate_json), _blob(outcome_json)
    if (hashlib.sha256(gate_json).hexdigest() != _sha256(gate_sha)
            or hashlib.sha256(outcome_json).hexdigest() != _sha256(outcome_sha)):
        raise _Unavailable("evaluation hash")
    try:
        gate = HeldOutPolicyGate(**loads_bounded_json(gate_json, max_bytes=limit))
        raw = dict(loads_bounded_json(outcome_json, max_bytes=limit))
        raw["review"] = PolicyGateReview(**raw["review"])
        outcome = PolicyEvaluationOutcome(**raw)
        validate_policy_gate_binding(gate, outcome)
        exact = outcome.candidate_artifact_id == artifact_id and gate.candidate_artifact_id == artifact_id
    except (PolicyEvaluationError, LookupError, TypeError, ValueError):
        exact = False
        gate = outcome = None
    # F4: qualified only when the record names this very outcome (evaluation_sha256 == outcome_sha256).
    bound = bool(exact and record_evaluation is not None and record_evaluation == outcome_sha)
    value: dict[str, Any] = {"bound": bound, "passed": bool(bound and outcome.passed),
                             "gate_sha256": gate_sha, "outcome_sha256": outcome_sha}
    if bound:
        value.update(gate_id=gate.gate_id, reviewer_id=gate.reviewer_id, evaluation={
            "case_count": outcome.case_count, "wins": outcome.wins, "losses": outcome.losses, "ties": outcome.ties,
            "acceptance_regressions": outcome.acceptance_regressions,
            "quality_regressions": outcome.quality_regressions,
            "one_sided_sign_p_millionths": outcome.one_sided_sign_p_millionths, "passed": outcome.passed,
            "reason": outcome.reason})
    return value


def _canary(snapshot: _Snapshot, artifact_id: str) -> dict[str, Any]:
    rows = snapshot.many(
        "SELECT " + ", ".join((
            _text_sql("assignment_id", 256), _text_sql("status", 16), "typeof(evidence_sha256)",
            _text_sql("evidence_sha256", 64)))
        + f" FROM learned_canary_assignments WHERE artifact_id=? ORDER BY assignment_id LIMIT {MAX_CANARY_ROWS + 1}",
        (artifact_id,))
    if len(rows) > MAX_CANARY_ROWS:
        raise _Unavailable("canary bound")
    assignments = []
    for assignment_id, status, kind, evidence in rows:
        if _text(status, _STATUS) not in {"pending", "passed", "failed"}:
            raise _Unavailable("canary status")
        if kind == "null":
            evidence = None
        elif kind != "text":
            raise _Unavailable("canary evidence")
        else:
            _sha256(evidence)
        assignments.append({"assignment_id": _text(assignment_id, _ID), "status": status,
                            "passed": status == "passed", "failed": status == "failed", "evidence_sha256": evidence})
    return {"assignments": assignments,
            **{name: sum(item["status"] == name for item in assignments) for name in ("pending", "passed", "failed")}}


def _publication(snapshot: _Snapshot, candidate: Any, status: str) -> dict[str, Any] | None:
    """F6 and F7: the pointer names this artifact, the artifact is active, and the attached package database holds
    its verified published_skills row. Anything missing or different is no publication."""
    if status != "active" or "pkg" not in snapshot.attached or _SKILL_NAME.fullmatch(candidate.scope_id) is None:
        return None
    pointer = snapshot.one(
        "SELECT " + _text_sql("artifact_id", 256)
        + " FROM learned_active_artifacts WHERE artifact_type=? AND scope_id=?", ("skill", candidate.scope_id))
    if pointer is None or pointer[0] != candidate.artifact_id:
        return None
    limit = _limit()
    try:
        row = snapshot.one(
            "SELECT " + ", ".join((
                _text_sql("package_id", 256), _text_sql("skill_name", 256), _text_sql("learned_artifact_id", 256),
                _text_sql("review_sha256", 64), _text_sql("skill_sha256", 64),
                _blob_sql("review_json", limit), _blob_sql("skill_json", limit)))
            + " FROM pkg.published_skills WHERE learned_artifact_id=? AND skill_name=?",
            (candidate.artifact_id, candidate.scope_id))
        if row is None:
            return None
        package_id, skill_name, artifact_id, review_sha, skill_sha, review_json, skill_json = row
        review_json, skill_json = _blob(review_json), _blob(skill_json)
        if (_text(skill_name, _SKILL_NAME) != candidate.scope_id or artifact_id != candidate.artifact_id
                or hashlib.sha256(review_json).hexdigest() != _sha256(review_sha)
                or hashlib.sha256(skill_json).hexdigest() != _sha256(skill_sha)):
            return None
        review = loads_bounded_json(review_json, max_bytes=limit)
        skill = loads_bounded_json(skill_json, max_bytes=limit)
        if (not isinstance(review, dict) or not isinstance(skill, dict) or skill.get("skill_id") != skill_name
                or review.get("approved") is not True
                or review.get("learned_artifact_id") != candidate.artifact_id
                or review.get("package_id") != _text(package_id, _ID)):
            return None
    except (_Unavailable, sqlite3.Error, LookupError, TypeError, ValueError):
        return None
    return {"package_id": package_id, "skill_name": skill_name, "review_sha256": review_sha,
            "skill_sha256": skill_sha}


def _artifact_state(snapshot: _Snapshot, request: dict[str, str]) -> dict[str, Any]:
    candidate, status, evaluation = _artifact(snapshot, "", request["artifact_id"], request["capsule_id"])
    return {
        "found": True, "action": "skill_artifact_state", "artifact_id": candidate.artifact_id, "status": status,
        "baseline_artifact_id": candidate.baseline_artifact_id, "proposer_id": candidate.proposer_id,
        "content_sha256": candidate.content_sha256, "evaluation_sha256": evaluation,
        "qualification": _qualification(snapshot, candidate.artifact_id, evaluation),
        "canary": _canary(snapshot, candidate.artifact_id),
        "current_publication": _publication(snapshot, candidate, status),
    }
