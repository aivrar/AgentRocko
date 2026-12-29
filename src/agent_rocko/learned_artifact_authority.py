"""Content-addressed shadow, canary, activation, and rollback authority."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json
from .operation_debug_log import OperationDebugLog
from .policy_evaluation import (
    POLICY_ARTIFACT_TYPES,
    HeldOutPolicyGate,
    PolicyEvaluationOutcome,
    PolicyGateReview,
    PolicyEvaluationError,
    validate_policy_gate_binding,
)


LEARNED_ARTIFACT_SCHEMA_VERSION = 1
MAX_LEARNED_ARTIFACT_BYTES = 4 * 1024 * 1024
MAX_LEARNED_PROVENANCE_HASHES = 256
MIN_CANARY_ASSIGNMENTS = 3
MAX_CANARY_ASSIGNMENTS = 256
LEARNED_ARTIFACT_STATUSES = (
    "shadow",
    "qualified",
    "canary",
    "active",
    "inactive",
    "rejected",
    "rolled_back",
)

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


class LearnedArtifactError(RuntimeError):
    """Base learned-artifact lifecycle failure."""


class LearnedArtifactConflict(LearnedArtifactError):
    """Raised when an immutable learned-artifact identity collides."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_LEARNED_ARTIFACT_BYTES:
        raise ValueError("learned-artifact record exceeds its byte limit")
    return encoded


def _hashes(value: Sequence[str]) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError("provenance_sha256 must be an array")
    result = tuple(sorted(_sha256(item, "provenance_sha256") for item in value))
    if (
        not result
        or len(result) > MAX_LEARNED_PROVENANCE_HASHES
        or len(result) != len(set(result))
    ):
        raise ValueError("provenance hashes are empty, oversized, or duplicated")
    return result


@dataclass(frozen=True)
class LearnedArtifactCandidate:
    schema_version: int
    artifact_id: str
    artifact_type: str
    scope_id: str
    version: int
    content_sha256: str
    immutable_path: str
    proposer_id: str
    provenance_sha256: tuple[str, ...]
    baseline_artifact_id: str | None
    created_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != LEARNED_ARTIFACT_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("artifact_id", "scope_id", "proposer_id"):
            _identifier(getattr(self, field), field)
        if self.artifact_type not in POLICY_ARTIFACT_TYPES:
            raise ValueError("artifact_type is unsupported")
        _positive(self.version, "version")
        _sha256(self.content_sha256, "content_sha256")
        path = Path(self.immutable_path)
        if not path.is_absolute() or len(self.immutable_path) > 4096:
            raise ValueError("immutable_path must be a bounded absolute path")
        object.__setattr__(self, "provenance_sha256", _hashes(self.provenance_sha256))
        if self.baseline_artifact_id is not None:
            _identifier(self.baseline_artifact_id, "baseline_artifact_id")
            if self.baseline_artifact_id == self.artifact_id:
                raise ValueError("candidate cannot be its own baseline")
        _positive(self.created_at_ns, "created_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "artifact_id": self.artifact_id,
            "artifact_type": self.artifact_type,
            "scope_id": self.scope_id,
            "version": self.version,
            "content_sha256": self.content_sha256,
            "immutable_path": self.immutable_path,
            "proposer_id": self.proposer_id,
            "provenance_sha256": list(self.provenance_sha256),
            "baseline_artifact_id": self.baseline_artifact_id,
            "created_at_ns": self.created_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "LearnedArtifactCandidate":
        if not isinstance(value, Mapping):
            raise TypeError("learned artifact candidate must be an object")
        if frozenset(value) != frozenset(cls.__dataclass_fields__):
            raise ValueError("learned artifact candidate has incorrect fields")
        return cls(
            **{
                **dict(value),
                "provenance_sha256": tuple(value["provenance_sha256"]),
            }
        )


@dataclass(frozen=True)
class LearnedArtifactRecord:
    candidate: LearnedArtifactCandidate
    status: str
    revision: int
    evaluation_sha256: str | None
    prior_active_artifact_id: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.candidate, LearnedArtifactCandidate):
            raise TypeError("candidate must be a LearnedArtifactCandidate")
        if self.status not in LEARNED_ARTIFACT_STATUSES:
            raise ValueError("learned artifact status is unsupported")
        _positive(self.revision, "revision")
        if self.evaluation_sha256 is not None:
            _sha256(self.evaluation_sha256, "evaluation_sha256")
        if self.prior_active_artifact_id is not None:
            _identifier(self.prior_active_artifact_id, "prior_active_artifact_id")

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.candidate.as_dict(),
            "status": self.status,
            "revision": self.revision,
            "evaluation_sha256": self.evaluation_sha256,
            "prior_active_artifact_id": self.prior_active_artifact_id,
        }


class LearnedArtifactAuthority:
    """Only explicit canary assignments can observe a non-active candidate."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        base_state_root = Path(os.path.abspath(os.fspath(state_root)))
        self.root = base_state_root / "learning"
        self.content_root = self.root / "artifacts" / "sha256"
        self.database_path = self.root / "learned-artifacts.sqlite3"
        for candidate_dir in (base_state_root, self.root, self.root / "artifacts", self.content_root):
            if candidate_dir.is_symlink():
                raise LearnedArtifactError("learned artifact root must be a real directory")
        self.content_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for candidate_dir in (base_state_root, self.root, self.root / "artifacts", self.content_root):
            if candidate_dir.is_symlink() or not candidate_dir.is_dir():
                raise LearnedArtifactError("learned artifact root must be a real directory")
        if self.database_path.is_symlink():
            raise LearnedArtifactError("learned artifact database must not be a symbolic link")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS learned_artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    artifact_type TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    evaluation_sha256 TEXT,
                    prior_active_artifact_id TEXT,
                    candidate_json BLOB NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS learned_one_canary_idx
                    ON learned_artifacts(artifact_type,scope_id)
                    WHERE status='canary';
                CREATE TABLE IF NOT EXISTS learned_active_artifacts (
                    artifact_type TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    artifact_id TEXT NOT NULL,
                    PRIMARY KEY(artifact_type,scope_id)
                );
                CREATE TABLE IF NOT EXISTS learned_canary_assignments (
                    artifact_id TEXT NOT NULL,
                    assignment_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    evidence_sha256 TEXT,
                    observed_at_ns INTEGER,
                    PRIMARY KEY(artifact_id,assignment_id)
                );
                CREATE TABLE IF NOT EXISTS learned_evaluations (
                    artifact_id TEXT PRIMARY KEY,
                    gate_sha256 TEXT NOT NULL,
                    outcome_sha256 TEXT NOT NULL,
                    regression_sha256 TEXT NOT NULL,
                    gate_json BLOB NOT NULL,
                    outcome_json BLOB NOT NULL,
                    regression_json BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS learned_transitions (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    artifact_id TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT NOT NULL,
                    evidence_sha256 TEXT,
                    observed_at_ns INTEGER NOT NULL
                );
                """
            )
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path, timeout=5, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _emit(
        self,
        event_type: str,
        message: str,
        candidate: LearnedArtifactCandidate,
        outcome: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="INFO" if outcome not in {"rejected", "rolled_back"} else "WARNING",
            event_type=event_type,
            component="learning.artifact_authority",
            message=message,
            correlation={"artifact_id": candidate.artifact_id},
            details=details,
            outcome=outcome,
            durable=True,
        )

    def _content_path(self, digest: str) -> Path:
        return self.content_root / _sha256(digest, "content_sha256")

    @staticmethod
    def _transition(
        connection: sqlite3.Connection,
        *,
        artifact_id: str,
        from_status: str | None,
        to_status: str,
        evidence_sha256: str | None,
        observed_at_ns: int,
    ) -> None:
        connection.execute(
            "INSERT INTO learned_transitions "
            "(artifact_id,from_status,to_status,evidence_sha256,observed_at_ns) "
            "VALUES (?,?,?,?,?)",
            (
                artifact_id,
                from_status,
                to_status,
                evidence_sha256,
                observed_at_ns,
            ),
        )

    def propose(
        self,
        *,
        artifact_id: str,
        artifact_type: str,
        scope_id: str,
        version: int,
        content: bytes,
        proposer_id: str,
        provenance_sha256: Sequence[str],
        baseline_artifact_id: str | None,
        created_at_ns: int,
    ) -> tuple[LearnedArtifactRecord, bool]:
        if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_LEARNED_ARTIFACT_BYTES:
            raise ValueError("learned artifact content is outside its byte bound")
        digest = hashlib.sha256(content).hexdigest()
        path = self._content_path(digest)
        candidate = LearnedArtifactCandidate(
            LEARNED_ARTIFACT_SCHEMA_VERSION,
            artifact_id,
            artifact_type,
            scope_id,
            version,
            digest,
            str(path),
            proposer_id,
            tuple(provenance_sha256),
            baseline_artifact_id,
            created_at_ns,
        )
        if path.exists() or path.is_symlink():
            self._verify_candidate(candidate)
        else:
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".learned-artifact-", dir=self.content_root
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                if os.name != "nt":
                    os.chmod(temporary, stat.S_IREAD)
                try:
                    os.replace(temporary, path)
                except PermissionError:
                    if os.name == "nt" and (path.exists() or path.is_symlink()):
                        self._verify_candidate(candidate)
                    else:
                        raise
                else:
                    if os.name == "nt":
                        os.chmod(path, stat.S_IREAD)
            finally:
                if temporary.exists() or temporary.is_symlink():
                    try:
                        if os.name == "nt" and not temporary.is_symlink():
                            os.chmod(temporary, stat.S_IREAD | stat.S_IWRITE)
                        temporary.unlink()
                    except FileNotFoundError:
                        pass
        encoded = _canonical_json(candidate.as_dict())
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM learned_artifacts WHERE artifact_id=?",
                (candidate.artifact_id,),
            ).fetchone()
            if row is not None:
                observed = self._record(row)
                if observed.candidate != candidate:
                    raise LearnedArtifactConflict(
                        "artifact ID already belongs to another candidate"
                    )
                connection.commit()
                return observed, True
            connection.execute(
                "INSERT INTO learned_artifacts VALUES (?,?,?,?,?,?,?,?)",
                (
                    candidate.artifact_id,
                    candidate.artifact_type,
                    candidate.scope_id,
                    "shadow",
                    1,
                    None,
                    None,
                    encoded,
                ),
            )
            self._transition(
                connection,
                artifact_id=candidate.artifact_id,
                from_status=None,
                to_status="shadow",
                evidence_sha256=candidate.content_sha256,
                observed_at_ns=candidate.created_at_ns,
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        record = LearnedArtifactRecord(candidate, "shadow", 1, None, None)
        self._emit(
            "learning.artifact.proposed",
            "Recorded a content-addressed shadow learned artifact.",
            candidate,
            "shadow",
        )
        return record, False

    def bootstrap_active(self, artifact_id: str, *, observed_at_ns: int) -> LearnedArtifactRecord:
        _positive(observed_at_ns, "observed_at_ns")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = self._row(connection, artifact_id)
            record = self._record(row)
            self._verify_candidate(record.candidate)
            if record.status == "active":
                connection.commit()
                return record
            if record.status != "shadow" or record.candidate.baseline_artifact_id is not None:
                raise LearnedArtifactError("only an initial shadow baseline can bootstrap")
            active = connection.execute(
                "SELECT artifact_id FROM learned_active_artifacts WHERE "
                "artifact_type=? AND scope_id=?",
                (record.candidate.artifact_type, record.candidate.scope_id),
            ).fetchone()
            if active is not None:
                raise LearnedArtifactError("scope already has an active artifact")
            connection.execute(
                "UPDATE learned_artifacts SET status='active',revision=revision+1 "
                "WHERE artifact_id=? AND revision=?",
                (artifact_id, record.revision),
            )
            connection.execute(
                "INSERT INTO learned_active_artifacts VALUES (?,?,?)",
                (
                    record.candidate.artifact_type,
                    record.candidate.scope_id,
                    artifact_id,
                ),
            )
            self._transition(
                connection,
                artifact_id=artifact_id,
                from_status="shadow",
                to_status="active",
                evidence_sha256=record.candidate.content_sha256,
                observed_at_ns=observed_at_ns,
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        updated = self.state(artifact_id)
        self._emit(
            "learning.artifact.baseline.bootstrapped",
            "Bootstrapped the explicit active learned-artifact baseline.",
            updated.candidate,
            "active",
        )
        return updated

    @cached_property
    def _failure_curriculum(self):
        from .historical_failure_curriculum import HistoricalFailureCurriculum
        return HistoricalFailureCurriculum(self.root.parent, operation_log=self.operation_log)

    def require_skill_replay_evidence(self, artifact_id, gate, regression):
        """Apply the same proof rule to new qualifications and old publications."""
        from .historical_failure_curriculum import FailureCurriculumError, HistoricalFailureReplay
        try:
            typed_gate = HeldOutPolicyGate(**dict(gate))
            if typed_gate.artifact_type != 'skill' or typed_gate.candidate_artifact_id != artifact_id:
                raise ValueError("replay gate differs from learned skill")
            if not isinstance(regression, Mapping) or set(regression) != {'replays'}:
                raise ValueError("invalid historical replay evidence document")
            values = regression['replays']
            if (not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray))
                    or not 1 <= len(values) <= MAX_LEARNED_PROVENANCE_HASHES):
                raise ValueError("historical replay evidence is empty or oversized")
            replays = tuple(HistoricalFailureReplay.from_dict(value) for value in values)
            self._failure_curriculum.verify_recorded_replays(
                replays, policy_artifact_id=artifact_id, evaluator_id=typed_gate.evaluator_id)
        except (TypeError, ValueError, KeyError, FailureCurriculumError) as exc:
            raise LearnedArtifactError("learned skill requires exact passing historical replay evidence: " + str(exc)) from exc

    def qualify(
        self,
        artifact_id: str,
        gate: HeldOutPolicyGate,
        outcome: PolicyEvaluationOutcome,
        *,
        regression_evidence: Sequence[Mapping[str, Any]] = (),
        observed_at_ns: int,
    ) -> LearnedArtifactRecord:
        _positive(observed_at_ns, "observed_at_ns")
        if not isinstance(gate, HeldOutPolicyGate) or not isinstance(
            outcome, PolicyEvaluationOutcome
        ):
            raise TypeError("gate and outcome must be typed policy evidence")
        try:
            validate_policy_gate_binding(gate, outcome)
        except PolicyEvaluationError as error:
            raise LearnedArtifactError(str(error)) from error
        if not outcome.passed:
            raise LearnedArtifactError("failed held-out outcome cannot qualify")
        gate_encoded = _canonical_json(gate.as_dict())
        outcome_encoded = _canonical_json(outcome.as_dict())
        if isinstance(regression_evidence, (str, bytes, bytearray)) or not isinstance(
            regression_evidence, Sequence
        ):
            raise TypeError("regression_evidence must be an array")
        if any(not isinstance(item, Mapping) for item in regression_evidence):
            raise TypeError("regression_evidence contains a non-object value")
        regression_values = tuple(dict(item) for item in regression_evidence)
        if len(regression_values) > MAX_LEARNED_PROVENANCE_HASHES:
            raise ValueError("regression_evidence exceeds its item bound")
        regression_encoded = _canonical_json({"replays": list(regression_values)})
        gate_sha256 = hashlib.sha256(gate_encoded).hexdigest()
        outcome_sha256 = hashlib.sha256(outcome_encoded).hexdigest()
        regression_sha256 = hashlib.sha256(regression_encoded).hexdigest()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            record = self._record(self._row(connection, artifact_id))
            candidate = record.candidate
            if candidate.artifact_type == "skill":
                self.require_skill_replay_evidence(
                    artifact_id, gate.as_dict(), {"replays": regression_values})
            if record.status == "qualified" and record.evaluation_sha256 == outcome_sha256:
                self._verify_evaluation_row(
                    connection,
                    artifact_id,
                    gate_sha256,
                    outcome_sha256,
                    regression_sha256,
                )
                connection.commit()
                return record
            if record.status != "shadow":
                raise LearnedArtifactError("only a shadow candidate can qualify")
            if (
                gate.candidate_artifact_id != artifact_id
                or outcome.candidate_artifact_id != artifact_id
                or gate.artifact_type != candidate.artifact_type
                or gate.proposer_id != candidate.proposer_id
                or gate.baseline_artifact_id != candidate.baseline_artifact_id
                or outcome.gate_id != gate.gate_id
                or outcome.baseline_artifact_id != gate.baseline_artifact_id
                or outcome.review.gate_id != gate.gate_id
                or outcome.review.candidate_artifact_id != artifact_id
                or outcome.review.reviewer_id != gate.reviewer_id
                or not outcome.review.approved
                or outcome.case_count != len(gate.case_ids)
            ):
                raise LearnedArtifactError("held-out evidence differs from candidate")
            active = connection.execute(
                "SELECT artifact_id FROM learned_active_artifacts WHERE "
                "artifact_type=? AND scope_id=?",
                (candidate.artifact_type, candidate.scope_id),
            ).fetchone()
            if active is None or active["artifact_id"] != candidate.baseline_artifact_id:
                raise LearnedArtifactError("candidate baseline is no longer active")
            self._verify_candidate(candidate)
            connection.execute(
                "UPDATE learned_artifacts SET status='qualified',revision=revision+1,"
                "evaluation_sha256=?,prior_active_artifact_id=? WHERE artifact_id=? "
                "AND revision=?",
                (outcome_sha256, active["artifact_id"], artifact_id, record.revision),
            )
            connection.execute(
                "INSERT INTO learned_evaluations VALUES (?,?,?,?,?,?,?)",
                (
                    artifact_id,
                    gate_sha256,
                    outcome_sha256,
                    regression_sha256,
                    gate_encoded,
                    outcome_encoded,
                    regression_encoded,
                ),
            )
            self._transition(
                connection,
                artifact_id=artifact_id,
                from_status="shadow",
                to_status="qualified",
                evidence_sha256=outcome_sha256,
                observed_at_ns=observed_at_ns,
            )
            updated = self._record(self._row(connection, artifact_id))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        self._emit(
            "learning.artifact.qualified",
            "Qualified a learned artifact through the frozen held-out gate.",
            updated.candidate,
            "qualified",
            {"evaluation_sha256": updated.evaluation_sha256},
        )
        return updated

    def begin_canary(
        self,
        artifact_id: str,
        assignment_ids: Sequence[str],
        *,
        observed_at_ns: int,
    ) -> LearnedArtifactRecord:
        _positive(observed_at_ns, "observed_at_ns")
        if isinstance(assignment_ids, (str, bytes, bytearray)) or not isinstance(
            assignment_ids, Sequence
        ):
            raise TypeError("assignment_ids must be an array")
        assignments = tuple(sorted(_identifier(item, "assignment_id") for item in assignment_ids))
        if (
            not MIN_CANARY_ASSIGNMENTS <= len(assignments) <= MAX_CANARY_ASSIGNMENTS
            or len(assignments) != len(set(assignments))
        ):
            raise ValueError("canary assignments are outside their bound or duplicated")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            record = self._record(self._row(connection, artifact_id))
            if record.status == "canary":
                existing = tuple(
                    row["assignment_id"]
                    for row in connection.execute(
                        "SELECT assignment_id FROM learned_canary_assignments "
                        "WHERE artifact_id=? ORDER BY assignment_id",
                        (artifact_id,),
                    ).fetchall()
                )
                if existing != assignments:
                    raise LearnedArtifactConflict("canary assignment set changed")
                connection.commit()
                return record
            if record.status != "qualified":
                raise LearnedArtifactError("only a qualified candidate can enter canary")
            self.require_evaluation_gate_binding(artifact_id)
            candidate = record.candidate
            active = connection.execute(
                "SELECT artifact_id FROM learned_active_artifacts WHERE "
                "artifact_type=? AND scope_id=?",
                (candidate.artifact_type, candidate.scope_id),
            ).fetchone()
            if active is None or active["artifact_id"] != record.prior_active_artifact_id:
                raise LearnedArtifactError("candidate baseline is no longer active")
            connection.execute(
                "UPDATE learned_artifacts SET status='canary',revision=revision+1 "
                "WHERE artifact_id=? AND revision=?",
                (artifact_id, record.revision),
            )
            connection.executemany(
                "INSERT INTO learned_canary_assignments VALUES (?,?,?,NULL,NULL)",
                ((artifact_id, assignment, "pending") for assignment in assignments),
            )
            self._transition(
                connection,
                artifact_id=artifact_id,
                from_status="qualified",
                to_status="canary",
                evidence_sha256=record.evaluation_sha256,
                observed_at_ns=observed_at_ns,
            )
            connection.commit()
        except sqlite3.IntegrityError as error:
            connection.rollback()
            raise LearnedArtifactConflict(
                "scope already has another active canary"
            ) from error
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        updated = self.state(artifact_id)
        self._emit(
            "learning.artifact.canary.started",
            "Started an explicitly assigned learned-artifact canary.",
            updated.candidate,
            "canary",
            {"assignment_count": len(assignments)},
        )
        return updated

    def resolve(
        self,
        artifact_type: str,
        scope_id: str,
        *,
        assignment_id: str | None = None,
    ) -> LearnedArtifactCandidate | None:
        if artifact_type not in POLICY_ARTIFACT_TYPES:
            raise ValueError("artifact_type is unsupported")
        scope_id = _identifier(scope_id, "scope_id")
        if assignment_id is not None:
            assignment_id = _identifier(assignment_id, "assignment_id")
        connection = self._connect()
        try:
            if assignment_id is not None:
                row = connection.execute(
                    "SELECT a.* FROM learned_artifacts a JOIN "
                    "learned_canary_assignments c ON c.artifact_id=a.artifact_id "
                    "WHERE a.artifact_type=? AND a.scope_id=? AND a.status='canary' "
                    "AND c.assignment_id=?",
                    (artifact_type, scope_id, assignment_id),
                ).fetchone()
                if row is not None:
                    candidate = self._record(row).candidate
                    self._verify_candidate(candidate)
                    return candidate
            active = connection.execute(
                "SELECT a.* FROM learned_artifacts a JOIN learned_active_artifacts p "
                "ON p.artifact_id=a.artifact_id WHERE p.artifact_type=? "
                "AND p.scope_id=? AND a.status='active'",
                (artifact_type, scope_id),
            ).fetchone()
        finally:
            connection.close()
        if active is None:
            return None
        candidate = self._record(active).candidate
        self._verify_candidate(candidate)
        return candidate

    def record_canary_result(
        self,
        artifact_id: str,
        assignment_id: str,
        *,
        passed: bool,
        evidence_sha256: str,
        observed_at_ns: int,
    ) -> LearnedArtifactRecord:
        assignment_id = _identifier(assignment_id, "assignment_id")
        if not isinstance(passed, bool):
            raise TypeError("passed must be boolean")
        evidence_sha256 = _sha256(evidence_sha256, "evidence_sha256")
        _positive(observed_at_ns, "observed_at_ns")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            record = self._record(self._row(connection, artifact_id))
            if record.status not in {"canary", "rejected"}:
                raise LearnedArtifactError("artifact is not in canary lifecycle")
            row = connection.execute(
                "SELECT * FROM learned_canary_assignments WHERE artifact_id=? "
                "AND assignment_id=?",
                (artifact_id, assignment_id),
            ).fetchone()
            if row is None:
                raise LearnedArtifactError("assignment is not in the canary set")
            requested_status = "passed" if passed else "failed"
            if row["status"] != "pending":
                if (
                    row["status"] != requested_status
                    or row["evidence_sha256"] != evidence_sha256
                ):
                    raise LearnedArtifactConflict("canary result identity collision")
                connection.commit()
                return record
            if record.status != "canary":
                raise LearnedArtifactError("rejected canary cannot accept new results")
            connection.execute(
                "UPDATE learned_canary_assignments SET status=?,evidence_sha256=?,"
                "observed_at_ns=? WHERE artifact_id=? AND assignment_id=?",
                (requested_status, evidence_sha256, observed_at_ns, artifact_id, assignment_id),
            )
            if not passed:
                connection.execute(
                    "UPDATE learned_artifacts SET status='rejected',revision=revision+1 "
                    "WHERE artifact_id=? AND revision=?",
                    (artifact_id, record.revision),
                )
                self._transition(
                    connection,
                    artifact_id=artifact_id,
                    from_status="canary",
                    to_status="rejected",
                    evidence_sha256=evidence_sha256,
                    observed_at_ns=observed_at_ns,
                )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        updated = self.state(artifact_id)
        self._emit(
            "learning.artifact.canary.result",
            "Recorded an exact learned-artifact canary result.",
            updated.candidate,
            "passed" if passed else "rejected",
            {"assignment_id": assignment_id, "evidence_sha256": evidence_sha256},
        )
        return updated

    def activate(self, artifact_id: str, *, observed_at_ns: int) -> LearnedArtifactRecord:
        _positive(observed_at_ns, "observed_at_ns")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            record = self._record(self._row(connection, artifact_id))
            if record.status == "active":
                connection.commit()
                return record
            if record.status != "canary":
                raise LearnedArtifactError("only a passing canary can activate")
            self.require_evaluation_gate_binding(artifact_id)
            results = connection.execute(
                "SELECT status FROM learned_canary_assignments WHERE artifact_id=?",
                (artifact_id,),
            ).fetchall()
            if not results or any(row["status"] != "passed" for row in results):
                raise LearnedArtifactError("all canary assignments must pass")
            candidate = record.candidate
            current = connection.execute(
                "SELECT artifact_id FROM learned_active_artifacts WHERE "
                "artifact_type=? AND scope_id=?",
                (candidate.artifact_type, candidate.scope_id),
            ).fetchone()
            if current is None or current["artifact_id"] != record.prior_active_artifact_id:
                raise LearnedArtifactError("active baseline changed during canary")
            self._verify_candidate(candidate)
            connection.execute(
                "UPDATE learned_artifacts SET status='inactive',revision=revision+1 "
                "WHERE artifact_id=? AND status='active'",
                (current["artifact_id"],),
            )
            connection.execute(
                "UPDATE learned_artifacts SET status='active',revision=revision+1 "
                "WHERE artifact_id=? AND revision=?",
                (artifact_id, record.revision),
            )
            connection.execute(
                "UPDATE learned_active_artifacts SET artifact_id=? WHERE "
                "artifact_type=? AND scope_id=?",
                (artifact_id, candidate.artifact_type, candidate.scope_id),
            )
            self._transition(
                connection,
                artifact_id=artifact_id,
                from_status="canary",
                to_status="active",
                evidence_sha256=record.evaluation_sha256,
                observed_at_ns=observed_at_ns,
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        updated = self.state(artifact_id)
        self._emit(
            "learning.artifact.activated",
            "Activated a held-out-qualified, fully passed canary artifact.",
            updated.candidate,
            "active",
        )
        return updated

    def rollback(
        self,
        artifact_id: str,
        *,
        evidence_sha256: str,
        observed_at_ns: int,
    ) -> LearnedArtifactRecord:
        evidence_sha256 = _sha256(evidence_sha256, "evidence_sha256")
        _positive(observed_at_ns, "observed_at_ns")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            record = self._record(self._row(connection, artifact_id))
            if record.status == "rolled_back":
                connection.commit()
                return record
            if record.status != "active":
                raise LearnedArtifactError("only the active artifact can roll back")
            candidate = record.candidate
            pointer = connection.execute(
                "SELECT artifact_id FROM learned_active_artifacts WHERE "
                "artifact_type=? AND scope_id=?",
                (candidate.artifact_type, candidate.scope_id),
            ).fetchone()
            if pointer is None or pointer["artifact_id"] != artifact_id:
                raise LearnedArtifactError("active pointer differs from rollback target")
            prior_id = record.prior_active_artifact_id
            if prior_id is None:
                connection.execute(
                    "DELETE FROM learned_active_artifacts WHERE artifact_type=? "
                    "AND scope_id=?",
                    (candidate.artifact_type, candidate.scope_id),
                )
            else:
                prior = self._record(self._row(connection, prior_id))
                self._verify_candidate(prior.candidate)
                connection.execute(
                    "UPDATE learned_artifacts SET status='active',revision=revision+1 "
                    "WHERE artifact_id=? AND status='inactive'",
                    (prior_id,),
                )
                connection.execute(
                    "UPDATE learned_active_artifacts SET artifact_id=? WHERE "
                    "artifact_type=? AND scope_id=?",
                    (prior_id, candidate.artifact_type, candidate.scope_id),
                )
            connection.execute(
                "UPDATE learned_artifacts SET status='rolled_back',revision=revision+1 "
                "WHERE artifact_id=? AND revision=?",
                (artifact_id, record.revision),
            )
            self._transition(
                connection,
                artifact_id=artifact_id,
                from_status="active",
                to_status="rolled_back",
                evidence_sha256=evidence_sha256,
                observed_at_ns=observed_at_ns,
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        updated = self.state(artifact_id)
        self._emit(
            "learning.artifact.rolled_back",
            "Rolled back the exact active learned artifact to its prior baseline.",
            updated.candidate,
            "rolled_back",
            {"evidence_sha256": evidence_sha256},
        )
        return updated

    def state(self, artifact_id: str) -> LearnedArtifactRecord:
        artifact_id = _identifier(artifact_id, "artifact_id")
        connection = self._connect()
        try:
            row = self._row(connection, artifact_id)
        finally:
            connection.close()
        record = self._record(row)
        self._verify_candidate(record.candidate)
        return record

    def canary_snapshot(self, artifact_id: str) -> tuple[Mapping[str, Any], ...]:
        artifact_id = _identifier(artifact_id, "artifact_id")
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT assignment_id,status,evidence_sha256,observed_at_ns FROM "
                "learned_canary_assignments WHERE artifact_id=? ORDER BY assignment_id",
                (artifact_id,),
            ).fetchall()
        finally:
            connection.close()
        return tuple(dict(row) for row in rows)

    def evaluation_snapshot(self, artifact_id: str) -> Mapping[str, Any]:
        """Return bounded, hash-verified evidence for a qualified artifact."""

        artifact_id = _identifier(artifact_id, "artifact_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM learned_evaluations WHERE artifact_id=?",
                (artifact_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError(artifact_id)
        gate_encoded = bytes(row["gate_json"])
        outcome_encoded = bytes(row["outcome_json"])
        regression_encoded = bytes(row["regression_json"])
        for field, encoded, expected in (
            ("gate", gate_encoded, row["gate_sha256"]),
            ("outcome", outcome_encoded, row["outcome_sha256"]),
            ("regression", regression_encoded, row["regression_sha256"]),
        ):
            if len(encoded) > MAX_LEARNED_ARTIFACT_BYTES:
                raise LearnedArtifactError(f"stored {field} evidence exceeds its limit")
            if hashlib.sha256(encoded).hexdigest() != expected:
                raise LearnedArtifactError(f"stored {field} evidence hash mismatch")
        return {
            "gate_sha256": row["gate_sha256"],
            "outcome_sha256": row["outcome_sha256"],
            "regression_sha256": row["regression_sha256"],
            "gate": loads_bounded_json(
                gate_encoded, max_bytes=MAX_LEARNED_ARTIFACT_BYTES
            ),
            "outcome": loads_bounded_json(
                outcome_encoded, max_bytes=MAX_LEARNED_ARTIFACT_BYTES
            ),
            "regression": loads_bounded_json(
                regression_encoded, max_bytes=MAX_LEARNED_ARTIFACT_BYTES
            ),
        }

    def require_evaluation_gate_binding(self, artifact_id: str) -> Mapping[str, Any]:
        """Validate stored evidence before new promotion; never rewrite old records."""
        evidence = self.evaluation_snapshot(artifact_id)
        try:
            gate = HeldOutPolicyGate(**evidence["gate"])
            raw = dict(evidence["outcome"])
            raw["review"] = PolicyGateReview(**raw["review"])
            outcome = PolicyEvaluationOutcome(**raw)
            validate_policy_gate_binding(gate, outcome)
            record = self.state(artifact_id)
            if (outcome.candidate_artifact_id != artifact_id or not outcome.passed
                    or record.evaluation_sha256 != evidence["outcome_sha256"]):
                raise PolicyEvaluationError("stored outcome differs from learned artifact")
        except (PolicyEvaluationError, TypeError, ValueError, KeyError) as error:
            raise LearnedArtifactError("stored evaluation needs exact frozen gate qualification") from error
        return evidence

    def transition_snapshot(self, artifact_id: str) -> tuple[Mapping[str, Any], ...]:
        """Return the durable, ordered lifecycle ledger for one artifact."""

        artifact_id = _identifier(artifact_id, "artifact_id")
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT sequence,from_status,to_status,evidence_sha256,observed_at_ns "
                "FROM learned_transitions WHERE artifact_id=? ORDER BY sequence",
                (artifact_id,),
            ).fetchall()
        finally:
            connection.close()
        return tuple(dict(row) for row in rows)

    @staticmethod
    def _row(connection: sqlite3.Connection, artifact_id: str) -> sqlite3.Row:
        artifact_id = _identifier(artifact_id, "artifact_id")
        row = connection.execute(
            "SELECT * FROM learned_artifacts WHERE artifact_id=?", (artifact_id,)
        ).fetchone()
        if row is None:
            raise KeyError(artifact_id)
        return row

    @staticmethod
    def _record(row: sqlite3.Row) -> LearnedArtifactRecord:
        encoded = bytes(row["candidate_json"])
        if len(encoded) > MAX_LEARNED_ARTIFACT_BYTES:
            raise LearnedArtifactError("stored candidate exceeds its byte limit")
        candidate = LearnedArtifactCandidate.from_dict(
            loads_bounded_json(encoded, max_bytes=MAX_LEARNED_ARTIFACT_BYTES)
        )
        return LearnedArtifactRecord(
            candidate,
            row["status"],
            int(row["revision"]),
            row["evaluation_sha256"],
            row["prior_active_artifact_id"],
        )

    @staticmethod
    def _verify_evaluation_row(
        connection: sqlite3.Connection,
        artifact_id: str,
        gate_sha256: str,
        outcome_sha256: str,
        regression_sha256: str,
    ) -> None:
        row = connection.execute(
            "SELECT * FROM learned_evaluations WHERE artifact_id=?", (artifact_id,)
        ).fetchone()
        if row is None:
            raise LearnedArtifactError("qualified artifact is missing evaluation evidence")
        if (
            row["gate_sha256"] != gate_sha256
            or row["outcome_sha256"] != outcome_sha256
            or row["regression_sha256"] != regression_sha256
        ):
            raise LearnedArtifactConflict("qualified artifact evaluation evidence changed")
        if (
            hashlib.sha256(bytes(row["gate_json"])).hexdigest() != gate_sha256
            or hashlib.sha256(bytes(row["outcome_json"])).hexdigest()
            != outcome_sha256
            or hashlib.sha256(bytes(row["regression_json"])).hexdigest()
            != regression_sha256
        ):
            raise LearnedArtifactError("qualified artifact evaluation evidence is corrupt")

    def _verify_candidate(self, candidate: LearnedArtifactCandidate) -> None:
        suffix = ["learning", "artifacts", "sha256", candidate.content_sha256]
        if candidate.immutable_path.replace("\\", "/").split("/")[-4:] != suffix:
            raise LearnedArtifactError("learned artifact path escaped its content store")
        # The original path remains provenance. Never follow it after relocation.
        path = self._content_path(candidate.content_sha256)
        if path.is_symlink() or not path.is_file():
            raise LearnedArtifactError("learned artifact content is missing or unsafe")
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_LEARNED_ARTIFACT_BYTES:
                    raise LearnedArtifactError("learned artifact content exceeds its limit")
                digest.update(chunk)
        if digest.hexdigest() != candidate.content_sha256:
            raise LearnedArtifactError("learned artifact content hash mismatch")


__all__ = [
    "LEARNED_ARTIFACT_SCHEMA_VERSION",
    "LEARNED_ARTIFACT_STATUSES",
    "MAX_CANARY_ASSIGNMENTS",
    "MAX_LEARNED_ARTIFACT_BYTES",
    "MAX_LEARNED_PROVENANCE_HASHES",
    "MIN_CANARY_ASSIGNMENTS",
    "LearnedArtifactAuthority",
    "LearnedArtifactCandidate",
    "LearnedArtifactConflict",
    "LearnedArtifactError",
    "LearnedArtifactRecord",
]
