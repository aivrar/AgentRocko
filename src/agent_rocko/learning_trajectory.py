"""Content-free normalized trajectory evidence for qualified harness learning."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json


LEARNING_TRAJECTORY_SCHEMA_VERSION = 2
MAX_LEARNING_TRAJECTORY_BYTES = 4 * 1024 * 1024
MAX_LEARNING_TRAJECTORY_STEPS = 4_096
MAX_LEARNING_EVIDENCE_HASHES = 256
MAX_LEARNING_REVIEWERS = 64
MAX_LEARNING_METRIC = 2**63 - 1
LEARNING_SPLITS = ("development", "validation", "held_out", "production")
LEARNING_OUTCOMES = ("completed", "failed", "cancelled", "rejected")
LEARNING_USER_ACCEPTANCE = ("accepted", "rejected", "not_observed")
LEARNING_STEP_STATUSES = ("completed", "failed", "cancelled", "rejected")

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


class LearningTrajectoryError(RuntimeError):
    """Base normalized-learning trajectory failure."""


class LearningTrajectoryConflict(LearningTrajectoryError):
    """Raised when an immutable trajectory identity is reused differently."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _metric(value: Any, field: str, *, maximum: int = MAX_LEARNING_METRIC) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= maximum
    ):
        raise ValueError(f"{field} is outside its metric bound")
    return value


def _positive(value: Any, field: str) -> int:
    result = _metric(value, field)
    if result < 1:
        raise ValueError(f"{field} must be positive")
    return result


def _identifiers(value: Sequence[str], field: str, maximum: int) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_identifier(item, field) for item in value))
    if len(result) > maximum or len(result) != len(set(result)):
        raise ValueError(f"{field} exceeds its bound or contains duplicates")
    return result


def _hashes(value: Sequence[str], field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_sha256(item, field) for item in value))
    if len(result) > MAX_LEARNING_EVIDENCE_HASHES or len(result) != len(set(result)):
        raise ValueError(f"{field} exceeds its bound or contains duplicates")
    return result


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_LEARNING_TRAJECTORY_BYTES:
        raise ValueError("learning trajectory exceeds its byte limit")
    return encoded


@dataclass(frozen=True)
class LearningTrajectoryStep:
    schema_version: int
    step_id: str
    sequence: int
    action_kind: str
    action_sha256: str
    status: str
    evidence_sha256: tuple[str, ...]
    latency_us: int
    cpu_time_us: int | None
    peak_rss_bytes: int | None
    gpu_time_us: int
    provider_tokens: int
    provider_cost_microunits: int
    repair: bool
    review_finding_count: int

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version not in (1, 2):
            raise ValueError("schema_version is unsupported")
        _identifier(self.step_id, "step_id")
        _positive(self.sequence, "sequence")
        _identifier(self.action_kind, "action_kind")
        _sha256(self.action_sha256, "action_sha256")
        if self.status not in LEARNING_STEP_STATUSES:
            raise ValueError("learning step status is unsupported")
        object.__setattr__(
            self,
            "evidence_sha256",
            _hashes(self.evidence_sha256, "evidence_sha256"),
        )
        for field in (
            "latency_us",
            "gpu_time_us",
            "provider_tokens",
            "provider_cost_microunits",
            "review_finding_count",
        ):
            _metric(getattr(self, field), field)
        for field in ("cpu_time_us", "peak_rss_bytes"):
            value = getattr(self, field)
            if value is None and self.schema_version == 2:
                continue
            _metric(value, field)
        if not isinstance(self.repair, bool):
            raise TypeError("repair must be boolean")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "step_id": self.step_id,
            "sequence": self.sequence,
            "action_kind": self.action_kind,
            "action_sha256": self.action_sha256,
            "status": self.status,
            "evidence_sha256": list(self.evidence_sha256),
            "latency_us": self.latency_us,
            "cpu_time_us": self.cpu_time_us,
            "peak_rss_bytes": self.peak_rss_bytes,
            "gpu_time_us": self.gpu_time_us,
            "provider_tokens": self.provider_tokens,
            "provider_cost_microunits": self.provider_cost_microunits,
            "repair": self.repair,
            "review_finding_count": self.review_finding_count,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "LearningTrajectoryStep":
        if not isinstance(value, Mapping):
            raise TypeError("learning step must be an object")
        expected = frozenset(cls.__dataclass_fields__)
        if frozenset(value) != expected:
            raise ValueError("learning step has incorrect fields")
        evidence = value["evidence_sha256"]
        if isinstance(evidence, (str, bytes, bytearray)) or not isinstance(evidence, Sequence):
            raise TypeError("evidence_sha256 must be an array")
        return cls(
            **{
                **dict(value),
                "evidence_sha256": tuple(evidence),
            }
        )


@dataclass(frozen=True)
class LearningTrajectory:
    schema_version: int
    trajectory_id: str
    fixture_id: str
    split: str
    workload_kind: str
    session_id: str
    operation_id: str | None
    capsule_id: str
    build_id: str
    policy_artifact_id: str
    policy_revision: int
    source_event_sha256: tuple[str, ...]
    artifact_sha256: tuple[str, ...]
    steps: tuple[LearningTrajectoryStep, ...]
    outcome: str
    accepted: bool
    quality_micros: int
    elapsed_us: int
    provider_cost_microunits: int
    user_acceptance: str
    reviewer_ids: tuple[str, ...]
    started_at_ns: int
    completed_at_ns: int

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version not in (1, 2):
            raise ValueError("schema_version is unsupported")
        for field in (
            "trajectory_id",
            "fixture_id",
            "workload_kind",
            "session_id",
            "capsule_id",
            "build_id",
            "policy_artifact_id",
        ):
            _identifier(getattr(self, field), field)
        if self.operation_id is not None:
            _identifier(self.operation_id, "operation_id")
        if self.split not in LEARNING_SPLITS:
            raise ValueError("learning split is unsupported")
        _positive(self.policy_revision, "policy_revision")
        object.__setattr__(
            self,
            "source_event_sha256",
            _hashes(self.source_event_sha256, "source_event_sha256"),
        )
        object.__setattr__(
            self,
            "artifact_sha256",
            _hashes(self.artifact_sha256, "artifact_sha256"),
        )
        if (
            not isinstance(self.steps, tuple)
            or len(self.steps) > MAX_LEARNING_TRAJECTORY_STEPS
            or any(not isinstance(item, LearningTrajectoryStep) for item in self.steps)
        ):
            raise ValueError("steps exceeds its bound or contains invalid values")
        if self.schema_version == 1 and any(item.schema_version != 1 for item in self.steps):
            raise ValueError("version 1 requires version 1 learning steps")
        sequences = tuple(item.sequence for item in self.steps)
        if sequences != tuple(range(1, len(self.steps) + 1)):
            raise ValueError("learning step sequence must be contiguous")
        if len({item.step_id for item in self.steps}) != len(self.steps):
            raise ValueError("learning step IDs must be unique")
        if self.outcome not in LEARNING_OUTCOMES:
            raise ValueError("learning outcome is unsupported")
        if not isinstance(self.accepted, bool):
            raise TypeError("accepted must be boolean")
        if self.accepted and self.outcome != "completed":
            raise ValueError("only a completed trajectory can be accepted")
        _metric(self.quality_micros, "quality_micros", maximum=1_000_000)
        _metric(self.elapsed_us, "elapsed_us")
        _metric(self.provider_cost_microunits, "provider_cost_microunits")
        if self.provider_cost_microunits != sum(
            item.provider_cost_microunits for item in self.steps
        ):
            raise ValueError("trajectory provider cost differs from its steps")
        if self.user_acceptance not in LEARNING_USER_ACCEPTANCE:
            raise ValueError("user_acceptance is unsupported")
        if self.user_acceptance == "accepted" and not self.accepted:
            raise ValueError("user acceptance requires accepted trajectory evidence")
        object.__setattr__(
            self,
            "reviewer_ids",
            _identifiers(self.reviewer_ids, "reviewer_id", MAX_LEARNING_REVIEWERS),
        )
        _positive(self.started_at_ns, "started_at_ns")
        _positive(self.completed_at_ns, "completed_at_ns")
        if self.completed_at_ns < self.started_at_ns:
            raise ValueError("trajectory completion precedes start")
        _canonical_json(self.as_dict())

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "trajectory_id": self.trajectory_id,
            "fixture_id": self.fixture_id,
            "split": self.split,
            "workload_kind": self.workload_kind,
            "session_id": self.session_id,
            "operation_id": self.operation_id,
            "capsule_id": self.capsule_id,
            "build_id": self.build_id,
            "policy_artifact_id": self.policy_artifact_id,
            "policy_revision": self.policy_revision,
            "source_event_sha256": list(self.source_event_sha256),
            "artifact_sha256": list(self.artifact_sha256),
            "steps": [item.as_dict() for item in self.steps],
            "outcome": self.outcome,
            "accepted": self.accepted,
            "quality_micros": self.quality_micros,
            "elapsed_us": self.elapsed_us,
            "provider_cost_microunits": self.provider_cost_microunits,
            "user_acceptance": self.user_acceptance,
            "reviewer_ids": list(self.reviewer_ids),
            "started_at_ns": self.started_at_ns,
            "completed_at_ns": self.completed_at_ns,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "LearningTrajectory":
        if not isinstance(value, Mapping):
            raise TypeError("learning trajectory must be an object")
        expected = frozenset(cls.__dataclass_fields__)
        if frozenset(value) != expected:
            raise ValueError("learning trajectory has incorrect fields")
        for field in ("source_event_sha256", "artifact_sha256", "steps", "reviewer_ids"):
            seq = value[field]
            if isinstance(seq, (str, bytes, bytearray)) or not isinstance(seq, Sequence):
                raise TypeError(f"{field} must be an array")
        return cls(
            **{
                **dict(value),
                "source_event_sha256": tuple(value["source_event_sha256"]),
                "artifact_sha256": tuple(value["artifact_sha256"]),
                "steps": tuple(
                    LearningTrajectoryStep.from_dict(item) for item in value["steps"]
                ),
                "reviewer_ids": tuple(value["reviewer_ids"]),
            }
        )


class LearningTrajectoryNormalizer:
    """Build one normalized, content-free record from already-owned evidence."""

    @staticmethod
    def normalize(
        *,
        trajectory_id: str,
        fixture_id: str,
        split: str,
        workload_kind: str,
        session_id: str,
        operation_id: str | None,
        capsule_id: str,
        build_id: str,
        policy_artifact_id: str,
        policy_revision: int,
        source_event_sha256: Sequence[str],
        artifact_sha256: Sequence[str],
        steps: Sequence[LearningTrajectoryStep],
        outcome: str,
        accepted: bool,
        quality_micros: int,
        elapsed_us: int,
        user_acceptance: str,
        reviewer_ids: Sequence[str],
        started_at_ns: int,
        completed_at_ns: int,
    ) -> LearningTrajectory:
        for field, seq in (
            ("source_event_sha256", source_event_sha256),
            ("artifact_sha256", artifact_sha256),
            ("steps", steps),
            ("reviewer_ids", reviewer_ids),
        ):
            if isinstance(seq, (str, bytes, bytearray)) or not isinstance(seq, Sequence):
                raise TypeError(f"{field} must be an array")
        normalized_steps = tuple(steps)
        return LearningTrajectory(
            LEARNING_TRAJECTORY_SCHEMA_VERSION,
            trajectory_id,
            fixture_id,
            split,
            workload_kind,
            session_id,
            operation_id,
            capsule_id,
            build_id,
            policy_artifact_id,
            policy_revision,
            tuple(source_event_sha256),
            tuple(artifact_sha256),
            normalized_steps,
            outcome,
            accepted,
            quality_micros,
            elapsed_us,
            sum(item.provider_cost_microunits for item in normalized_steps),
            user_acceptance,
            tuple(reviewer_ids),
            started_at_ns,
            completed_at_ns,
        )


class LearningTrajectoryStore:
    """Durable immutable trajectory records; raw prompts/results stay elsewhere."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS learning_trajectories ("
                "trajectory_id TEXT PRIMARY KEY, fixture_id TEXT NOT NULL, "
                "split TEXT NOT NULL, policy_artifact_id TEXT NOT NULL, "
                "record_sha256 TEXT NOT NULL, record_json BLOB NOT NULL)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS learning_trajectory_fixture_idx "
                "ON learning_trajectories(split,fixture_id,policy_artifact_id)"
            )
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path, timeout=5, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def record(self, trajectory: LearningTrajectory) -> tuple[LearningTrajectory, bool]:
        if not isinstance(trajectory, LearningTrajectory):
            raise TypeError("trajectory must be a LearningTrajectory")
        encoded = _canonical_json(trajectory.as_dict())
        digest = hashlib.sha256(encoded).hexdigest()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT record_sha256,record_json FROM learning_trajectories "
                "WHERE trajectory_id=?",
                (trajectory.trajectory_id,),
            ).fetchone()
            if existing is not None:
                if existing["record_sha256"] != digest or bytes(
                    existing["record_json"]
                ) != encoded:
                    raise LearningTrajectoryConflict(
                        "trajectory ID already belongs to different evidence"
                    )
                connection.commit()
                return trajectory, True
            connection.execute(
                "INSERT INTO learning_trajectories VALUES (?,?,?,?,?,?)",
                (
                    trajectory.trajectory_id,
                    trajectory.fixture_id,
                    trajectory.split,
                    trajectory.policy_artifact_id,
                    digest,
                    encoded,
                ),
            )
            connection.commit()
            return trajectory, False
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def load(self, trajectory_id: str) -> LearningTrajectory:
        trajectory_id = _identifier(trajectory_id, "trajectory_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT record_sha256,record_json FROM learning_trajectories "
                "WHERE trajectory_id=?",
                (trajectory_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError(trajectory_id)
        encoded = bytes(row["record_json"])
        if len(encoded) > MAX_LEARNING_TRAJECTORY_BYTES:
            raise LearningTrajectoryError("stored trajectory exceeds its byte limit")
        if hashlib.sha256(encoded).hexdigest() != row["record_sha256"]:
            raise LearningTrajectoryError("stored trajectory hash mismatch")
        value = loads_bounded_json(encoded, max_bytes=MAX_LEARNING_TRAJECTORY_BYTES)
        return LearningTrajectory.from_dict(value)

    def list_ids(
        self,
        *,
        split: str,
        fixture_id: str | None = None,
        limit: int = 1_000,
    ) -> tuple[str, ...]:
        if split not in LEARNING_SPLITS:
            raise ValueError("learning split is unsupported")
        if fixture_id is not None:
            fixture_id = _identifier(fixture_id, "fixture_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10_000:
            raise ValueError("limit must be within 1..10000")
        connection = self._connect()
        try:
            if fixture_id is None:
                rows = connection.execute(
                    "SELECT trajectory_id FROM learning_trajectories WHERE split=? "
                    "ORDER BY trajectory_id LIMIT ?",
                    (split, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT trajectory_id FROM learning_trajectories WHERE split=? "
                    "AND fixture_id=? ORDER BY trajectory_id LIMIT ?",
                    (split, fixture_id, limit),
                ).fetchall()
        finally:
            connection.close()
        return tuple(row["trajectory_id"] for row in rows)

    def count(self, *, split: str | None = None) -> int:
        """Return a cheap bounded-state summary without replaying every record."""

        if split is not None and split not in LEARNING_SPLITS:
            raise ValueError("learning split is unsupported")
        connection = self._connect()
        try:
            if split is None:
                row = connection.execute(
                    "SELECT COUNT(*) AS count FROM learning_trajectories"
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT COUNT(*) AS count FROM learning_trajectories WHERE split=?",
                    (split,),
                ).fetchone()
        finally:
            connection.close()
        return int(row["count"])

    def prune_split(self, split: str, *, keep_latest: int) -> int:
        """Delete the oldest write-only production rows beyond the newest ``keep_latest``.

        Benchmark splits stay immutable: only ``production`` may be pruned.
        """

        if split != "production":
            raise ValueError("only the production split may be pruned")
        if isinstance(keep_latest, bool) or not isinstance(keep_latest, int) or keep_latest < 0:
            raise ValueError("keep_latest must be a nonnegative integer")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM learning_trajectories WHERE split=?", (split,)
            ).fetchone()[0]
            if count <= keep_latest:
                connection.commit()
                return 0
            deleted = connection.execute(
                "DELETE FROM learning_trajectories WHERE split=? AND rowid IN ("
                "SELECT rowid FROM learning_trajectories WHERE split=? ORDER BY rowid LIMIT ?)",
                (split, split, count - keep_latest),
            ).rowcount
            connection.commit()
            return deleted
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def integrity_check(self) -> dict[str, int]:
        connection = self._connect()
        try:
            status = connection.execute("PRAGMA integrity_check").fetchone()[0]
            rows = connection.execute(
                "SELECT trajectory_id FROM learning_trajectories ORDER BY trajectory_id"
            ).fetchall()
        finally:
            connection.close()
        if status != "ok":
            raise LearningTrajectoryError("trajectory database integrity check failed")
        for row in rows:
            self.load(row["trajectory_id"])
        return {"trajectory_count": len(rows)}


__all__ = [
    "LEARNING_OUTCOMES",
    "LEARNING_SPLITS",
    "LEARNING_STEP_STATUSES",
    "LEARNING_TRAJECTORY_SCHEMA_VERSION",
    "LEARNING_USER_ACCEPTANCE",
    "MAX_LEARNING_EVIDENCE_HASHES",
    "MAX_LEARNING_METRIC",
    "MAX_LEARNING_REVIEWERS",
    "MAX_LEARNING_TRAJECTORY_BYTES",
    "MAX_LEARNING_TRAJECTORY_STEPS",
    "LearningTrajectory",
    "LearningTrajectoryConflict",
    "LearningTrajectoryError",
    "LearningTrajectoryNormalizer",
    "LearningTrajectoryStep",
    "LearningTrajectoryStore",
]
