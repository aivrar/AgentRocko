"""C1b: the person's one paired strict-JSON suite run for a shadow skill candidate, saved as bound evidence.

A run checks every identifier before any disk access, verifies the candidate's exact stored bytes, looks for a
saved run before resolving a model, resolves the one supplied route with no fallback, makes 48 model calls and
saves the results only when all of them returned. It never qualifies, activates, publishes or routes a skill.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import learned_artifact_authority as _learned
from . import skill_review_binding as _binding
from .bounded_json import loads_bounded_json
from .chat_reply import output_limit
from .model_provider import MAX_MODEL_MESSAGE_CHARS, ModelMessage, ModelRequest
from .policy_evaluation import HeldOutPolicyGate, PolicyCaseResult, held_out_case_manifest_sha256
from .skill_suite_evaluator import (
    STRICT_JSON_CASES,
    STRICT_JSON_SUITE_ID,
    RunObservation,
    results_manifests,
    run_paired_suite,
    suite_fixture_sha256,
)

REQUEST_FIELDS = frozenset({"action", "capsule_id", "artifact_id", "model_route_ref", "run_id"})
EVALUATE_FIELDS = REQUEST_FIELDS | {_binding.NOMINEE_FIELD}  # C5: the optional independent reviewer capsule
EVALUATOR_ID = "agent-rocko.skill-suite." + STRICT_JSON_SUITE_ID
GATE_PREFIX = "skill-suite/"
ROUTE_PREFIX = "model-route:"
UNREADABLE = "Skill candidate content is unreadable"
UNAVAILABLE = "Skill candidate is not available"
SUITE_ANSWER_MAX_TOKENS = 512
SUITE_THINKING_MAX_TOKENS = 4096
SUITE_THINKING_MIN_CONTEXT = 8192

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_RUN_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_RUN_KEYS = frozenset({"schema_version", "suite_id", "run_id", "artifact_id", "model_route_ref", "content_sha256",
                       "gate", "baseline", "candidate", "created_at_ns"})
_IN_PROGRESS: set[tuple[Path, str]] = set()
_IN_PROGRESS_LOCK = threading.Lock()


class SkillSuiteRunError(RuntimeError):
    """A saved skill suite run is missing its binding, was copied, or was changed."""


def _limit() -> int:
    # Read at each use, so the learned-artifact byte bound has exactly one source.
    return _learned.MAX_LEARNED_ARTIFACT_BYTES


def _match(pattern: re.Pattern, value: Any, field: str) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _route_ref(value: Any) -> str:
    # The prefix alone names no route: a non-empty identity in the ID grammar must follow it.
    if (not isinstance(value, str) or _ID.fullmatch(value) is None or not value.startswith(ROUTE_PREFIX)
            or _ID.fullmatch(value[len(ROUTE_PREFIX):]) is None):
        raise ValueError("model_route_ref must be an exact configured route reference")
    return value


def _canonical(value: Mapping[str, Any]) -> bytes:
    return json.dumps(dict(value), ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def validate_request(payload: Mapping[str, Any]) -> dict[str, str]:
    """Check every identifier by pattern alone; nothing is read from disk here."""
    return {"capsule_id": _match(_ID, payload.get("capsule_id"), "capsule_id"),
            "artifact_id": _match(_ID, payload.get("artifact_id"), "artifact_id"),
            "model_route_ref": _route_ref(payload.get("model_route_ref")),
            "run_id": _match(_RUN_ID, payload.get("run_id"), "run_id")}


def read_verified_content(path: Any, expected_sha256: Any) -> bytes:
    """Return the file's bytes only when they are non-empty, within the byte bound and hash to the digest."""
    try:
        if not isinstance(expected_sha256, str) or _SHA256.fullmatch(expected_sha256) is None:
            raise ValueError("digest")
        limit = _limit()
        target = Path(path)
        if target.is_symlink() or not target.is_file():
            raise ValueError("file")
        with target.open("rb") as stream:
            content = stream.read(limit + 1)
        if not 1 <= len(content) <= limit or hashlib.sha256(content).hexdigest() != expected_sha256:
            raise ValueError("bytes")
    except (OSError, TypeError, ValueError):
        raise ValueError(UNREADABLE) from None
    return content


def _skill_text(content: bytes) -> str:
    try:
        text = loads_bounded_json(content, max_bytes=_limit())["instructions"]
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_MODEL_MESSAGE_CHARS:
            raise ValueError("instructions")
    except (LookupError, TypeError, ValueError):
        raise ValueError(UNREADABLE) from None
    return text


def build_gate(candidate: Any, *, run_id: str, reviewer_id: str, created_at_ns: int) -> HeldOutPolicyGate:
    case_ids = [case["case_id"] for case in STRICT_JSON_CASES]
    return HeldOutPolicyGate(
        1, GATE_PREFIX + run_id, "skill", candidate.baseline_artifact_id, candidate.artifact_id,
        candidate.proposer_id, EVALUATOR_ID, reviewer_id, tuple(case_ids),
        held_out_case_manifest_sha256(case_ids), suite_fixture_sha256(STRICT_JSON_CASES),
        20, 50_000, 0, 1, 0, created_at_ns)


def _measure(value: Any, scale: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return 0
    return min(int(value * scale), 2**63 - 1)


def _suite_output_tokens(executor: Any) -> int:
    limit = output_limit(executor)
    context = getattr(executor, "context_tokens", None)
    if context is None:
        context = getattr(executor, "model_context_tokens", None)
    if type(context) is int and context < SUITE_THINKING_MIN_CONTEXT:
        return min(limit, SUITE_ANSWER_MAX_TOKENS, max(256, context // 4))
    return min(limit, SUITE_THINKING_MAX_TOKENS)


class ExecutorRunner:
    """Maps one resolved executor onto the suite's runner; a provider error is passed on unchanged."""

    def __init__(
        self,
        executor: Any,
        run_id: str,
        *,
        cancellation: Any = None,
        max_output_tokens: int | None = None,
    ) -> None:
        self.executor, self.run_id, self.cancellation, self.calls = executor, run_id, cancellation, 0
        self.max_output_tokens = (
            _suite_output_tokens(executor)
            if max_output_tokens is None
            else max_output_tokens
        )

    def __call__(self, prompt: str, skill_text: str | None) -> RunObservation:
        self.calls += 1
        messages = (ModelMessage("user", prompt),)
        if skill_text is not None:
            messages = (ModelMessage("system", skill_text), *messages)
        request = ModelRequest(
            f"{self.run_id}.{self.calls:03d}",
            messages,
            max_output_tokens=self.max_output_tokens,
            temperature=0.0,
            internal_effort="low",
        )
        result = self.executor.execute(request, cancellation=self.cancellation)
        text = getattr(result, "content", None)
        if not isinstance(text, str):
            raise TypeError("The model executor returned no text content")
        return RunObservation(
            text, _measure(getattr(result, "latency_ms", None), 1000),
            0,  # provider_cost_microunits: no verified cost source, so cost is unavailable (0), never token counts
            _measure(getattr(result, "process_peak_rss_bytes", None)))


@dataclass(frozen=True)
class SkillSuiteRun:
    run_id: str
    artifact_id: str
    model_route_ref: str
    content_sha256: str
    gate: HeldOutPolicyGate
    baseline: tuple[PolicyCaseResult, ...]
    candidate: tuple[PolicyCaseResult, ...]
    created_at_ns: int

    def __post_init__(self) -> None:
        _match(_RUN_ID, self.run_id, "run_id")
        _match(_ID, self.artifact_id, "artifact_id")
        _route_ref(self.model_route_ref)
        _match(_SHA256, self.content_sha256, "content_sha256")
        gate = self.gate
        if not isinstance(gate, HeldOutPolicyGate):
            raise TypeError("gate must be a HeldOutPolicyGate")
        if (gate.gate_id != GATE_PREFIX + self.run_id or gate.artifact_type != "skill"
                or gate.candidate_artifact_id != self.artifact_id or gate.evaluator_id != EVALUATOR_ID
                or gate.held_out_fixture_sha256 != suite_fixture_sha256(STRICT_JSON_CASES)):
            raise ValueError("skill suite gate differs from its run")
        for name, artifact in (("baseline", gate.baseline_artifact_id), ("candidate", gate.candidate_artifact_id)):
            rows = getattr(self, name)
            if not isinstance(rows, (tuple, list)) or any(not isinstance(row, PolicyCaseResult) for row in rows):
                raise TypeError(f"{name} must contain policy case results")
            if tuple(row.case_id for row in rows) != gate.case_ids or any(
                    row.gate_id != gate.gate_id or row.policy_artifact_id != artifact
                    or row.evaluator_id != gate.evaluator_id for row in rows):
                raise ValueError(f"{name} results differ from the run's gate")
            object.__setattr__(self, name, tuple(rows))
        if isinstance(self.created_at_ns, bool) or not isinstance(self.created_at_ns, int) or self.created_at_ns < 1:
            raise ValueError("created_at_ns must be a positive integer")

    @property
    def gate_sha256(self) -> str:
        return hashlib.sha256(_canonical(self.gate.as_dict())).hexdigest()

    def manifests(self) -> dict[str, str]:
        return results_manifests(self.baseline, self.candidate)

    def as_dict(self) -> dict[str, Any]:
        return {"schema_version": 1, "suite_id": STRICT_JSON_SUITE_ID, "run_id": self.run_id,
                "artifact_id": self.artifact_id, "model_route_ref": self.model_route_ref,
                "content_sha256": self.content_sha256, "gate": self.gate.as_dict(),
                "baseline": [row.as_dict() for row in self.baseline],
                "candidate": [row.as_dict() for row in self.candidate], "created_at_ns": self.created_at_ns}

    @classmethod
    def from_dict(cls, value: Any) -> "SkillSuiteRun":
        if not isinstance(value, Mapping) or frozenset(value) != _RUN_KEYS:
            raise ValueError("skill suite run has incorrect fields")
        if (type(value["schema_version"]) is not int or value["schema_version"] != 1
                or value["suite_id"] != STRICT_JSON_SUITE_ID):
            raise ValueError("skill suite run version is unsupported")
        rows = {}
        for name in ("baseline", "candidate"):
            if not isinstance(value[name], list):
                raise TypeError(f"{name} must be an array")
            rows[name] = tuple(PolicyCaseResult(**row) for row in value[name])
        return cls(value["run_id"], value["artifact_id"], value["model_route_ref"], value["content_sha256"],
                   HeldOutPolicyGate(**value["gate"]), rows["baseline"], rows["candidate"], value["created_at_ns"])


class SkillSuiteRunStore:
    """Immutable saved runs; every read is length-checked and re-bound to its run ID, gate and manifests."""

    def __init__(self, directory: str | os.PathLike) -> None:
        root = Path(os.path.abspath(os.fspath(directory)))
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.database_path = root / "skill-suite-runs.sqlite3"
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS skill_suite_runs (run_id TEXT PRIMARY KEY, gate_sha256 TEXT NOT NULL, "
                "baseline_results_sha256 TEXT NOT NULL, candidate_results_sha256 TEXT NOT NULL, "
                "record_sha256 TEXT NOT NULL, record_json BLOB NOT NULL)")
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    @staticmethod
    def _read(connection: sqlite3.Connection, run_id: str) -> SkillSuiteRun | None:
        limit = _limit()
        # One statement, so the length that is checked and the bytes that are returned come from the same
        # snapshot of the row; a row outside the bound never yields its bytes.
        row = connection.execute(
            "SELECT gate_sha256,baseline_results_sha256,candidate_results_sha256,record_sha256,"
            "typeof(record_json) AS kind,length(record_json) AS size,"
            "CASE WHEN typeof(record_json)='blob' AND length(record_json) BETWEEN 1 AND ? "
            "THEN record_json END AS record FROM skill_suite_runs WHERE run_id=?",
            (limit, run_id)).fetchone()
        if row is None:
            return None
        size, record = row["size"], row["record"]
        if (row["kind"] != "blob" or type(size) is not int or not 1 <= size <= limit
                or not isinstance(record, (bytes, memoryview))):
            raise SkillSuiteRunError("saved skill suite run is outside its byte bound")
        encoded = bytes(record)
        if len(encoded) != size or hashlib.sha256(encoded).hexdigest() != row["record_sha256"]:
            raise SkillSuiteRunError("saved skill suite run bytes differ from their hash")
        try:
            run = SkillSuiteRun.from_dict(loads_bounded_json(encoded, max_bytes=limit))
            manifests = run.manifests()
        except (LookupError, TypeError, ValueError) as error:
            raise SkillSuiteRunError("saved skill suite run is invalid") from error
        if (run.run_id != run_id or _canonical(run.as_dict()) != encoded or run.gate_sha256 != row["gate_sha256"]
                or manifests["baseline_results_sha256"] != row["baseline_results_sha256"]
                or manifests["candidate_results_sha256"] != row["candidate_results_sha256"]):
            raise SkillSuiteRunError("saved skill suite run differs from its run ID, gate or result manifests")
        return run

    def load(self, run_id: str) -> SkillSuiteRun | None:
        run_id = _match(_RUN_ID, run_id, "run_id")
        connection = self._connect()
        try:
            return self._read(connection, run_id)
        finally:
            connection.close()

    def insert(self, run: SkillSuiteRun) -> tuple[SkillSuiteRun, bool]:
        if not isinstance(run, SkillSuiteRun):
            raise TypeError("run must be a SkillSuiteRun")
        encoded = _canonical(run.as_dict())
        if len(encoded) > _limit():
            raise ValueError("skill suite run exceeds its byte bound")
        manifests = run.manifests()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._read(connection, run.run_id)
            if saved is not None and saved != run:
                raise SkillSuiteRunError("run_id already holds a different skill suite run")
            if saved is None:
                connection.execute(
                    "INSERT INTO skill_suite_runs VALUES (?,?,?,?,?,?)",
                    (run.run_id, run.gate_sha256, manifests["baseline_results_sha256"],
                     manifests["candidate_results_sha256"], hashlib.sha256(encoded).hexdigest(), encoded))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        return run, saved is not None


@contextmanager
def _claim_run(database_path: Path, run_id: str) -> Iterator[None]:
    key = database_path.resolve(), run_id
    with _IN_PROGRESS_LOCK:
        if key in _IN_PROGRESS:
            raise SkillSuiteRunError("This skill suite run is in progress; retry with the same run_id after it finishes")
        _IN_PROGRESS.add(key)
    try:
        yield
    finally:
        with _IN_PROGRESS_LOCK:
            _IN_PROGRESS.remove(key)


def _summary(run: SkillSuiteRun, *, replayed: bool, model_calls: int) -> dict[str, Any]:
    pairs = list(zip(run.baseline, run.candidate))
    return {"schema_version": 1, "run_id": run.run_id, "suite_id": STRICT_JSON_SUITE_ID,
            "artifact_id": run.artifact_id, "model_route_ref": run.model_route_ref,
            "content_sha256": run.content_sha256, "gate_id": run.gate.gate_id, "gate_sha256": run.gate_sha256,
            # C5: who must sign the gate review, and the digest that reviewer's saved review must approve by
            # writing approve-qualify:<run_sha256> in its summary.
            "reviewer_id": run.gate.reviewer_id,
            "run_sha256": hashlib.sha256(_canonical(run.as_dict())).hexdigest(),
            **run.manifests(), "case_count": len(pairs),
            "baseline_accepted": sum(before.accepted for before, _ in pairs),
            "candidate_accepted": sum(after.accepted for _, after in pairs),
            "wins": sum(after.accepted and not before.accepted for before, after in pairs),
            "losses": sum(before.accepted and not after.accepted for before, after in pairs),
            "model_calls": model_calls, "replayed": replayed, "qualified": False,
            "qualification_performed": False, "activation_performed": False,
            "next_step": "These saved results are evidence only. Failure replays and an independently reviewed "
                         "held-out evaluation must still pass before qualification, canary or activation."}


def evaluate_candidate(packages: Any, resolver: Any, *, capsule_id: Any, artifact_id: Any, model_route_ref: Any,
                       run_id: Any, reviewer_id: Any, reviewer_capsule_id: Any = None, cancellation: Any = None,
                       clock_ns: Any = time.time_ns) -> dict[str, Any]:
    request = validate_request({"capsule_id": capsule_id, "artifact_id": artifact_id,
                                "model_route_ref": model_route_ref, "run_id": run_id})
    # C5: the gate names the nominated reviewer capsule. With none nominated the caller is named, and only a
    # caller that can sign a review at all; a sign-in that cannot is refused here, before anything is read.
    nominee = _binding.nominee(reviewer_capsule_id)
    if nominee is None and not _binding.is_independent_reviewer_id(reviewer_id):
        raise PermissionError("This sign-in cannot review a skill evaluation; nominate an independent "
                              + _binding.NOMINEE_FIELD)
    reviewer_id = nominee or reviewer_id
    if packages is None:
        raise ValueError("Skill candidate storage is unavailable")
    if resolver is None or not callable(getattr(resolver, "resolve", None)):
        raise ValueError("Model route execution is unavailable; no model was called")
    learned = packages.learned_artifacts
    try:
        record = learned.state(request["artifact_id"])
    except KeyError:
        raise ValueError(UNAVAILABLE) from None
    except (_learned.LearnedArtifactError, OSError, TypeError, ValueError):
        raise ValueError(UNREADABLE) from None
    candidate = record.candidate
    if (candidate.artifact_type != "skill" or candidate.baseline_artifact_id is None
            or candidate.proposer_id != request["capsule_id"]):
        raise ValueError(UNAVAILABLE)
    # The exact bytes used below are read once, bounded, and checked against the recorded digest.
    content = read_verified_content(learned.content_root / candidate.content_sha256, candidate.content_sha256)
    skill_text = _skill_text(content)
    # The resolved reviewer, nominated or the caller, is never the proposer or importer; refused before the run
    # store is opened or a model is resolved.
    _binding.require_independent(reviewer_id, proposer_id=candidate.proposer_id,
                                 importer_id=_binding.importer_of(packages, content))
    store = SkillSuiteRunStore(learned.root)
    with _claim_run(store.database_path, request["run_id"]):
        saved = store.load(request["run_id"])
        if saved is not None:
            if (saved.artifact_id, saved.model_route_ref, saved.content_sha256) != (
                    candidate.artifact_id, request["model_route_ref"], candidate.content_sha256):
                raise SkillSuiteRunError("run_id was already used for a different skill suite run")
            if nominee is not None and saved.gate.reviewer_id != nominee:
                raise SkillSuiteRunError("run_id was already used with a different reviewer; use a new run_id")
            if not _binding.is_independent_reviewer_id(saved.gate.reviewer_id):  # C5: legacy runs signed by user/rocko never replay
                raise PermissionError("This saved run names a reviewer who cannot sign a skill review; evaluate again "
                                      "under a new run_id and nominate an independent " + _binding.NOMINEE_FIELD)
            return _summary(saved, replayed=True, model_calls=0)
        if record.status != "shadow":
            raise ValueError("Only a shadow skill candidate can be evaluated")
        created_at_ns = max(int(clock_ns()), 1)
        gate = build_gate(candidate, run_id=request["run_id"], reviewer_id=reviewer_id, created_at_ns=created_at_ns)
        # One exact resolution of the supplied route: no fallback, and its error is the caller's answer.
        executor = resolver.resolve(request["model_route_ref"], capsule_id=request["capsule_id"],
                                    dispatch_id=request["run_id"])
        if not callable(getattr(executor, "execute", None)):
            raise ValueError("The selected model route has no executor; no model was called")
        runner = ExecutorRunner(executor, request["run_id"], cancellation=cancellation)
        baseline, results = run_paired_suite(gate, STRICT_JSON_CASES, runner, skill_text=skill_text,
                                             clock_ns=lambda: max(int(clock_ns()), 1))
        run = SkillSuiteRun(request["run_id"], candidate.artifact_id, request["model_route_ref"],
                            candidate.content_sha256, gate, baseline, results, created_at_ns)
        store.insert(run)
        saved = store.load(run.run_id)
        if saved != run:
            raise SkillSuiteRunError("saved skill suite run differs from the run just made")
        return _summary(saved, replayed=False, model_calls=runner.calls)
