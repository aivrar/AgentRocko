"""Immutable historical-failure curriculum with split and leakage authority."""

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
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json
from .operation_debug_log import OperationDebugLog


FAILURE_CURRICULUM_SCHEMA_VERSION = 1
MAX_FAILURE_FIXTURE_BYTES = 4 * 1024 * 1024
MAX_FAILURE_EVIDENCE_HASHES = 256
FAILURE_CURRICULUM_SPLITS = ("development", "held_out")

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


class FailureCurriculumError(RuntimeError):
    """Base historical-failure curriculum failure."""


class FailureCurriculumConflict(FailureCurriculumError):
    """Raised when immutable curriculum identity or split ownership collides."""


class HeldOutLeakageError(FailureCurriculumError):
    """Raised when held-out evidence is requested for training or provenance."""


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


def _hashes(values: Sequence[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(
        values, Sequence
    ):
        raise TypeError("failure_evidence_sha256 must be an array")
    if not values or len(values) > MAX_FAILURE_EVIDENCE_HASHES:
        raise ValueError("failure evidence hashes are empty, oversized, or duplicated")
    normalized = tuple(
        sorted(_sha256(item, "failure_evidence_sha256") for item in values)
    )
    if len(normalized) != len(set(normalized)):
        raise ValueError("failure evidence hashes are empty, oversized, or duplicated")
    return normalized


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_FAILURE_FIXTURE_BYTES:
        raise ValueError("failure curriculum record exceeds its byte limit")
    return encoded


@dataclass(frozen=True)
class HistoricalFailureCase:
    schema_version: int
    case_id: str
    split: str
    source_trajectory_sha256: str
    failure_evidence_sha256: tuple[str, ...]
    repair_evidence_sha256: str | None
    replay_fixture_sha256: str
    created_at_ns: int

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != FAILURE_CURRICULUM_SCHEMA_VERSION
        ):
            raise ValueError("schema_version is unsupported")
        _identifier(self.case_id, "case_id")
        if self.split not in FAILURE_CURRICULUM_SPLITS:
            raise ValueError("failure curriculum split is unsupported")
        _sha256(self.source_trajectory_sha256, "source_trajectory_sha256")
        object.__setattr__(
            self,
            "failure_evidence_sha256",
            _hashes(self.failure_evidence_sha256),
        )
        if self.repair_evidence_sha256 is not None:
            _sha256(self.repair_evidence_sha256, "repair_evidence_sha256")
        _sha256(self.replay_fixture_sha256, "replay_fixture_sha256")
        _positive(self.created_at_ns, "created_at_ns")

    def provenance_sha256(self) -> tuple[str, ...]:
        values = {
            self.source_trajectory_sha256,
            self.replay_fixture_sha256,
            *self.failure_evidence_sha256,
        }
        if self.repair_evidence_sha256 is not None:
            values.add(self.repair_evidence_sha256)
        return tuple(sorted(values))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "case_id": self.case_id,
            "split": self.split,
            "source_trajectory_sha256": self.source_trajectory_sha256,
            "failure_evidence_sha256": list(self.failure_evidence_sha256),
            "repair_evidence_sha256": self.repair_evidence_sha256,
            "replay_fixture_sha256": self.replay_fixture_sha256,
            "created_at_ns": self.created_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "HistoricalFailureCase":
        if not isinstance(value, Mapping):
            raise TypeError("historical failure case must be an object")
        if frozenset(value) != frozenset(cls.__dataclass_fields__):
            raise ValueError("historical failure case has incorrect fields")
        return cls(**dict(value))

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


@dataclass(frozen=True)
class HistoricalFailureReplay:
    schema_version: int
    replay_id: str
    case_id: str
    policy_artifact_id: str
    evaluator_id: str
    passed: bool
    evidence_sha256: tuple[str, ...]
    observed_at_ns: int

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != FAILURE_CURRICULUM_SCHEMA_VERSION
        ):
            raise ValueError("schema_version is unsupported")
        for field in ("replay_id", "case_id", "policy_artifact_id", "evaluator_id"):
            _identifier(getattr(self, field), field)
        if not isinstance(self.passed, bool):
            raise TypeError("passed must be boolean")
        object.__setattr__(self, "evidence_sha256", _hashes(self.evidence_sha256))
        _positive(self.observed_at_ns, "observed_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "replay_id": self.replay_id,
            "case_id": self.case_id,
            "policy_artifact_id": self.policy_artifact_id,
            "evaluator_id": self.evaluator_id,
            "passed": self.passed,
            "evidence_sha256": list(self.evidence_sha256),
            "observed_at_ns": self.observed_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "HistoricalFailureReplay":
        if not isinstance(value, Mapping):
            raise TypeError("historical failure replay must be an object")
        if frozenset(value) != frozenset(cls.__dataclass_fields__):
            raise ValueError("historical failure replay has incorrect fields")
        return cls(**dict(value))

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


class HistoricalFailureCurriculum:
    """Own immutable failure fixtures, frozen splits, exposure, and replay."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        self.root = Path(os.path.abspath(os.fspath(state_root))) / "learning" / "failures"
        self.content_root = self.root / "sha256"
        self.database_path = self.root / "curriculum.sqlite3"
        self.content_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.content_root.is_symlink() or not self.content_root.is_dir():
            raise FailureCurriculumError("failure fixture root must be a real directory")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS failure_cases (
                    case_id TEXT PRIMARY KEY,
                    split TEXT NOT NULL,
                    case_json BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS failure_provenance (
                    evidence_sha256 TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    split TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS failure_exposures (
                    case_id TEXT NOT NULL,
                    consumer_id TEXT NOT NULL,
                    observed_at_ns INTEGER NOT NULL,
                    PRIMARY KEY(case_id,consumer_id)
                );
                CREATE TABLE IF NOT EXISTS failure_replays (
                    replay_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    policy_artifact_id TEXT NOT NULL,
                    passed INTEGER NOT NULL,
                    replay_json BLOB NOT NULL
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
        return connection

    def _emit(
        self,
        event_type: str,
        message: str,
        case_id: str,
        outcome: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="INFO" if outcome == "accepted" else "WARNING",
            event_type=event_type,
            component="learning.failure_curriculum",
            message=message,
            correlation={"case_id": case_id},
            details=details,
            outcome=outcome,
            durable=True,
        )

    def admit(
        self,
        case: HistoricalFailureCase,
        replay_fixture: bytes,
    ) -> tuple[HistoricalFailureCase, bool]:
        if not isinstance(case, HistoricalFailureCase):
            raise TypeError("case must be a HistoricalFailureCase")
        if not isinstance(replay_fixture, bytes) or not 1 <= len(
            replay_fixture
        ) <= MAX_FAILURE_FIXTURE_BYTES:
            raise ValueError("replay fixture is outside its byte bound")
        if hashlib.sha256(replay_fixture).hexdigest() != case.replay_fixture_sha256:
            raise FailureCurriculumError("replay fixture differs from declared hash")
        path = self._content_path(case.replay_fixture_sha256)
        if path.exists() or path.is_symlink():
            self._verify_fixture(case)
        else:
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".failure-fixture-", dir=self.content_root
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(replay_fixture)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temporary, stat.S_IREAD)
                os.replace(temporary, path)
            finally:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
        encoded = _canonical_json(case.as_dict())
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT case_json FROM failure_cases WHERE case_id=?", (case.case_id,)
            ).fetchone()
            if existing is not None:
                observed = self._decode_case(bytes(existing["case_json"]))
                if observed != case:
                    raise FailureCurriculumConflict(
                        "failure case ID already belongs to another case"
                    )
                connection.commit()
                return observed, True
            for digest in case.provenance_sha256():
                owner = connection.execute(
                    "SELECT case_id,split FROM failure_provenance "
                    "WHERE evidence_sha256=?",
                    (digest,),
                ).fetchone()
                if owner is not None and (
                    owner["case_id"] != case.case_id or owner["split"] != case.split
                ):
                    raise FailureCurriculumConflict(
                        "failure provenance already belongs to another case or split"
                    )
            connection.execute(
                "INSERT INTO failure_cases VALUES (?,?,?)",
                (case.case_id, case.split, encoded),
            )
            connection.executemany(
                "INSERT INTO failure_provenance VALUES (?,?,?)",
                (
                    (digest, case.case_id, case.split)
                    for digest in case.provenance_sha256()
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        self._emit(
            "learning.failure.admitted",
            "Admitted an immutable historical-failure replay fixture.",
            case.case_id,
            "accepted",
            {"split": case.split, "case_sha256": case.sha256()},
        )
        return case, False

    def load_fixture(
        self,
        case_id: str,
        *,
        purpose: str,
        consumer_id: str,
        observed_at_ns: int,
    ) -> tuple[HistoricalFailureCase, bytes]:
        case_id = _identifier(case_id, "case_id")
        consumer_id = _identifier(consumer_id, "consumer_id")
        _positive(observed_at_ns, "observed_at_ns")
        if purpose not in {"training", "evaluation"}:
            raise ValueError("failure fixture purpose is unsupported")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT case_json FROM failure_cases WHERE case_id=?", (case_id,)
            ).fetchone()
            if row is None:
                raise KeyError(case_id)
            case = self._decode_case(bytes(row["case_json"]))
            expected_split = "development" if purpose == "training" else "held_out"
            if case.split != expected_split:
                raise HeldOutLeakageError(
                    f"{case.split} failure case cannot be used for {purpose}"
                )
            self._verify_fixture(case)
            content = self._content_path(case.replay_fixture_sha256).read_bytes()
            if purpose == "evaluation":
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "INSERT OR IGNORE INTO failure_exposures VALUES (?,?,?)",
                    (case.case_id, consumer_id, observed_at_ns),
                )
                connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        return case, content

    def assert_training_provenance_clean(self, provenance_sha256: Sequence[str]) -> None:
        if isinstance(provenance_sha256, (str, bytes, bytearray)) or not isinstance(
            provenance_sha256, Sequence
        ):
            raise TypeError("provenance_sha256 must be an array")
        normalized = tuple(_sha256(item, "provenance_sha256") for item in provenance_sha256)
        if len(normalized) != len(set(normalized)):
            raise ValueError("provenance_sha256 contains duplicates")
        connection = self._connect()
        try:
            for digest in normalized:
                row = connection.execute(
                    "SELECT case_id FROM failure_provenance WHERE "
                    "evidence_sha256=? AND split='held_out'",
                    (digest,),
                ).fetchone()
                if row is not None:
                    raise HeldOutLeakageError(
                        "candidate training provenance contains held-out evidence "
                        f"from {row['case_id']}"
                    )
        finally:
            connection.close()

    def record_replay(
        self, replay: HistoricalFailureReplay
    ) -> tuple[HistoricalFailureReplay, bool]:
        if not isinstance(replay, HistoricalFailureReplay):
            raise TypeError("replay must be a HistoricalFailureReplay")
        encoded = _canonical_json(replay.as_dict())
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            case_row = connection.execute(
                "SELECT case_id,split FROM failure_cases WHERE case_id=?", (replay.case_id,)
            ).fetchone()
            if case_row is None:
                raise KeyError(replay.case_id)
            if case_row["split"] == "held_out":
                exposure = connection.execute(
                    "SELECT 1 FROM failure_exposures WHERE case_id=? "
                    "AND consumer_id=?",
                    (replay.case_id, replay.evaluator_id),
                ).fetchone()
                if exposure is None:
                    raise HeldOutLeakageError(
                        "held-out replay evaluator has no recorded fixture exposure"
                    )
            row = connection.execute(
                "SELECT replay_json FROM failure_replays WHERE replay_id=?",
                (replay.replay_id,),
            ).fetchone()
            if row is not None:
                observed = self._decode_replay(bytes(row["replay_json"]))
                if observed != replay:
                    raise FailureCurriculumConflict(
                        "failure replay ID already belongs to another result"
                    )
                connection.commit()
                return observed, True
            connection.execute(
                "INSERT INTO failure_replays VALUES (?,?,?,?,?)",
                (
                    replay.replay_id,
                    replay.case_id,
                    replay.policy_artifact_id,
                    int(replay.passed),
                    encoded,
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        self._emit(
            "learning.failure.replayed",
            "Recorded an immutable historical-failure replay result.",
            replay.case_id,
            "accepted" if replay.passed else "rejected",
            {
                "policy_artifact_id": replay.policy_artifact_id,
                "replay_sha256": replay.sha256(),
            },
        )
        return replay, False

    def require_passing_replays(
        self,
        policy_artifact_id: str,
        case_ids: Sequence[str],
    ) -> tuple[HistoricalFailureReplay, ...]:
        policy_artifact_id = _identifier(policy_artifact_id, "policy_artifact_id")
        if isinstance(case_ids, (str, bytes, bytearray)) or not isinstance(
            case_ids, Sequence
        ):
            raise TypeError("case_ids must be an array")
        normalized = tuple(sorted(_identifier(item, "case_id") for item in case_ids))
        if not normalized or len(normalized) != len(set(normalized)):
            raise ValueError("case_ids are empty or duplicated")
        connection = self._connect()
        try:
            results: list[HistoricalFailureReplay] = []
            for case_id in normalized:
                rows = connection.execute(
                    "SELECT replay_json FROM failure_replays WHERE case_id=? "
                    "AND policy_artifact_id=? AND passed=1 ORDER BY replay_id",
                    (case_id, policy_artifact_id),
                ).fetchall()
                if not rows:
                    raise FailureCurriculumError(
                        f"required historical failure has no passing replay: {case_id}"
                    )
                results.append(self._decode_replay(bytes(rows[-1]["replay_json"])))
        finally:
            connection.close()
        return tuple(results)

    def verify_recorded_replays(
        self,
        replays: Sequence[HistoricalFailureReplay],
        *,
        policy_artifact_id: str,
        evaluator_id: str,
    ) -> None:
        """Verify exact admitted receipts, without choosing a newer replay."""
        if (not isinstance(replays, Sequence)
                or not 1 <= len(replays) <= MAX_FAILURE_EVIDENCE_HASHES
                or any(not isinstance(item, HistoricalFailureReplay) for item in replays)):
            raise FailureCurriculumError("historical replay evidence is empty or invalid")
        if (len({item.replay_id for item in replays}) != len(replays)
                or len({item.case_id for item in replays}) != len(replays)
                or any(not item.passed or item.policy_artifact_id != policy_artifact_id
                       or item.evaluator_id != evaluator_id for item in replays)):
            raise FailureCurriculumError("historical replay identity, evaluator or result differs")
        connection = self._connect()
        try:
            slots = ','.join('?' for _ in replays)
            rows = connection.execute(
                "SELECT replay_id,replay_json FROM failure_replays WHERE replay_id IN (" + slots + ")",
                tuple(item.replay_id for item in replays),
            ).fetchall()
        finally:
            connection.close()
        recorded = {row['replay_id']: self._decode_replay(bytes(row['replay_json'])) for row in rows}
        if any(recorded.get(item.replay_id) != item for item in replays):
            raise FailureCurriculumError("historical replay has no exact admitted receipt")

    def split_manifest_sha256(self, split: str) -> str:
        if split not in FAILURE_CURRICULUM_SPLITS:
            raise ValueError("failure curriculum split is unsupported")
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT case_json FROM failure_cases WHERE split=? ORDER BY case_id",
                (split,),
            ).fetchall()
        finally:
            connection.close()
        cases = [self._decode_case(bytes(row["case_json"])).as_dict() for row in rows]
        return hashlib.sha256(_canonical_json({"split": split, "cases": cases})).hexdigest()

    def _content_path(self, digest: str) -> Path:
        return self.content_root / _sha256(digest, "replay_fixture_sha256")

    def _verify_fixture(self, case: HistoricalFailureCase) -> None:
        path = self._content_path(case.replay_fixture_sha256)
        expected = self.content_root / case.replay_fixture_sha256
        if path.resolve(strict=False) != expected.resolve(strict=False):
            raise FailureCurriculumError("failure fixture path escaped its store")
        if path.is_symlink() or not path.is_file():
            raise FailureCurriculumError("failure fixture is missing or unsafe")
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FAILURE_FIXTURE_BYTES:
                    raise FailureCurriculumError("failure fixture exceeds its byte limit")
                digest.update(chunk)
        if digest.hexdigest() != case.replay_fixture_sha256:
            raise FailureCurriculumError("failure fixture hash mismatch")

    @staticmethod
    def _decode_case(encoded: bytes) -> HistoricalFailureCase:
        return HistoricalFailureCase.from_dict(
            loads_bounded_json(encoded, max_bytes=MAX_FAILURE_FIXTURE_BYTES)
        )

    @staticmethod
    def _decode_replay(encoded: bytes) -> HistoricalFailureReplay:
        return HistoricalFailureReplay.from_dict(
            loads_bounded_json(encoded, max_bytes=MAX_FAILURE_FIXTURE_BYTES)
        )


__all__ = [
    "FAILURE_CURRICULUM_SCHEMA_VERSION",
    "FAILURE_CURRICULUM_SPLITS",
    "MAX_FAILURE_EVIDENCE_HASHES",
    "MAX_FAILURE_FIXTURE_BYTES",
    "FailureCurriculumConflict",
    "FailureCurriculumError",
    "HeldOutLeakageError",
    "HistoricalFailureCase",
    "HistoricalFailureCurriculum",
    "HistoricalFailureReplay",
]
