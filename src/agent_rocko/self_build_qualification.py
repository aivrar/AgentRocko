"""H2-scheduled, resource-governed qualification of sealed self-build candidates."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .global_resource_broker import GlobalResourceBrokerError
from .global_work_scheduler import GlobalWorkGraph, admit_ready_frontier
from .log_failure_note import note_failure
from .operation_debug_log import OperationDebugLog
from .model_provider import CancellationSignal
from .resource_governed_execution import _retry_resource_cleanup
from .resource_governed_native_process import (
    ResourceGovernedNativeProcessResult,
    ResourceGovernedNativeProcessRunner,
)
from .bounded_json import loads_bounded_json, read_bounded_bytes
from .self_build_guardian import SelfBuildCheckResult
from .self_build_workspace import (
    SELF_BUILD_SCHEMA_VERSION,
    SelfBuildCandidateBuild,
    SelfBuildCandidatePlan,
    SelfBuildWorkspaceAssembler,
    SelfBuildWorkspaceIntegrityError,
)


MAX_SELF_BUILD_QUALIFICATION_CHECKS = 512
MAX_SELF_BUILD_QUALIFICATION_PARALLEL = 32
MAX_SELF_BUILD_QUALIFICATION_TIMEOUT_SECONDS = 86_400.0
MAX_SELF_BUILD_QUALIFICATION_JOURNAL_BYTES = 4 * 1024 * 1024
_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


class SelfBuildQualificationError(RuntimeError):
    """Base scheduled candidate qualification failure."""


class SelfBuildQualificationBackpressure(SelfBuildQualificationError):
    """Raised when the global broker admits no ready check."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _canonical_json(value: Any) -> bytes:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(payload) > MAX_SELF_BUILD_QUALIFICATION_JOURNAL_BYTES:
        raise SelfBuildQualificationError("qualification JSON exceeds its byte limit")
    return payload


def _filesystem_token(identifier: str) -> str:
    _identifier(identifier, "identifier")
    return hashlib.sha256(identifier.encode("utf-8")).hexdigest()


def _atomic_write(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.is_symlink():
        raise SelfBuildQualificationError(
            "qualification journal path cannot be a symlink"
        )
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(_canonical_json(dict(value)))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _relative_directory(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError("cwd_relative must be null or a normalized relative path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("cwd_relative must be null or a normalized relative path")
    if path.as_posix() != value:
        raise ValueError("cwd_relative must be normalized")
    return value


@dataclass(frozen=True)
class SelfBuildQualificationSpec:
    schema_version: int
    check_id: str
    executor_id: str
    executable_id: str
    arguments: tuple[str, ...]
    cwd_relative: str | None
    timeout_seconds: float

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("check_id", "executor_id", "executable_id"):
            _identifier(getattr(self, field), field)
        if not isinstance(self.arguments, tuple) or len(self.arguments) > 127:
            raise ValueError("arguments must be a tuple with at most 127 entries")
        if any(
            not isinstance(item, str)
            or not item
            or "\0" in item
            or len(item.encode("utf-8")) > 32_768
            for item in self.arguments
        ):
            raise ValueError("arguments contain invalid or oversized values")
        object.__setattr__(self, "cwd_relative", _relative_directory(self.cwd_relative))
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not 0.1
            <= self.timeout_seconds
            <= MAX_SELF_BUILD_QUALIFICATION_TIMEOUT_SECONDS
        ):
            raise ValueError("timeout_seconds is outside its bound")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "check_id": self.check_id,
            "executor_id": self.executor_id,
            "executable_id": self.executable_id,
            "arguments": list(self.arguments),
            "cwd_relative": self.cwd_relative,
            "timeout_seconds": float(self.timeout_seconds),
        }


@dataclass(frozen=True)
class SelfBuildQualificationOutcome:
    schema_version: int
    candidate_id: str
    build_id: str
    plan_sha256: str
    work_graph_sha256: str
    check_results: tuple[SelfBuildCheckResult, ...]
    native_results: tuple[ResourceGovernedNativeProcessResult, ...]
    started_at_ns: int
    completed_at_ns: int
    accepted: bool

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.candidate_id, "candidate_id")
        _identifier(self.build_id, "build_id")
        for field in ("plan_sha256", "work_graph_sha256"):
            value = getattr(self, field)
            if (
                not isinstance(value, str)
                or re.fullmatch(r"[0-9a-f]{64}", value) is None
            ):
                raise ValueError(f"{field} must be lowercase SHA-256")
        if not isinstance(self.check_results, tuple) or any(
            not isinstance(item, SelfBuildCheckResult) for item in self.check_results
        ):
            raise TypeError("check_results contains an invalid value")
        if (
            not self.check_results
            or len(self.check_results) > MAX_SELF_BUILD_QUALIFICATION_CHECKS
        ):
            raise ValueError("check_results count is outside its bound")
        if len({item.check_id for item in self.check_results}) != len(
            self.check_results
        ):
            raise ValueError("check result IDs must be unique")
        if not isinstance(self.native_results, tuple) or any(
            not isinstance(item, ResourceGovernedNativeProcessResult)
            for item in self.native_results
        ):
            raise TypeError("native_results contains an invalid value")
        if self.completed_at_ns < self.started_at_ns or self.started_at_ns < 1:
            raise ValueError("qualification timestamps are invalid")
        if not isinstance(self.accepted, bool):
            raise TypeError("accepted must be a boolean")
        if self.accepted != all(item.status == "passed" for item in self.check_results):
            raise ValueError("accepted disagrees with check results")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "candidate_id": self.candidate_id,
            "build_id": self.build_id,
            "plan_sha256": self.plan_sha256,
            "work_graph_sha256": self.work_graph_sha256,
            "check_results": [item.as_dict() for item in self.check_results],
            "native_results": [item.as_dict() for item in self.native_results],
            "started_at_ns": self.started_at_ns,
            "completed_at_ns": self.completed_at_ns,
            "accepted": self.accepted,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "SelfBuildQualificationOutcome":
        if not isinstance(value, Mapping) or set(value) != {
            "schema_version",
            "candidate_id",
            "build_id",
            "plan_sha256",
            "work_graph_sha256",
            "check_results",
            "native_results",
            "started_at_ns",
            "completed_at_ns",
            "accepted",
        }:
            raise ValueError("qualification outcome has an invalid shape")
        return cls(
            value["schema_version"],
            value["candidate_id"],
            value["build_id"],
            value["plan_sha256"],
            value["work_graph_sha256"],
            tuple(SelfBuildCheckResult(**item) for item in value["check_results"]),
            tuple(
                ResourceGovernedNativeProcessResult.from_dict(item)
                for item in value["native_results"]
            ),
            value["started_at_ns"],
            value["completed_at_ns"],
            value["accepted"],
        )


class SelfBuildQualificationExecutor:
    """Dispatch dependency-ready candidate checks through the one H2 broker."""

    def __init__(
        self,
        assembler: SelfBuildWorkspaceAssembler,
        runner: ResourceGovernedNativeProcessRunner,
        *,
        executable_paths: Mapping[str, str | Path],
        max_parallel: int = 4,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(assembler, SelfBuildWorkspaceAssembler):
            raise TypeError("assembler must be a SelfBuildWorkspaceAssembler")
        if not isinstance(runner, ResourceGovernedNativeProcessRunner):
            raise TypeError("runner must be a ResourceGovernedNativeProcessRunner")
        if (
            isinstance(max_parallel, bool)
            or not isinstance(max_parallel, int)
            or not 1 <= max_parallel <= MAX_SELF_BUILD_QUALIFICATION_PARALLEL
        ):
            raise ValueError("max_parallel is outside its bound")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        executables: dict[str, Path] = {}
        for executable_id, raw_path in executable_paths.items():
            executable_id = _identifier(executable_id, "executable_id")
            path = Path(os.path.abspath(os.fspath(raw_path)))
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"executable is unavailable: {executable_id}")
            executables[executable_id] = path
        if not executables:
            raise ValueError("executable_paths cannot be empty")
        self.assembler = assembler
        self.runner = runner
        self.executables = executables
        self.max_parallel = max_parallel
        self.operation_log = operation_log
        self.journal_root = self.assembler.state_root / "self-build" / "qualification"
        self.journal_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.journal_root.is_symlink() or not self.journal_root.is_dir():
            raise SelfBuildQualificationError(
                "qualification journal root must be a real directory"
            )

    def _journal_path(self, candidate_id: str) -> Path:
        return self.journal_root / f"{_filesystem_token(candidate_id)}.json"

    def journal_path(self, candidate_id: str) -> Path:
        """Return the traversal-proof durable journal path for inspection."""

        return self._journal_path(candidate_id)

    @staticmethod
    def _verify_native_result(result: ResourceGovernedNativeProcessResult) -> None:
        path = Path(result.log_path)
        if path.is_symlink() or not path.is_file():
            raise SelfBuildQualificationError(
                "qualification native log is missing or unsafe"
            )
        payload = path.read_bytes()
        if (
            len(payload) != result.log_bytes
            or hashlib.sha256(payload).hexdigest() != result.log_sha256
        ):
            raise SelfBuildQualificationError(
                "qualification native log differs from its receipt"
            )

    def _load_journal(self, candidate_id: str) -> dict[str, Any] | None:
        path = self._journal_path(candidate_id)
        if not path.exists():
            return None
        value = loads_bounded_json(
            read_bounded_bytes(
                path, max_bytes=MAX_SELF_BUILD_QUALIFICATION_JOURNAL_BYTES
            ),
            max_bytes=MAX_SELF_BUILD_QUALIFICATION_JOURNAL_BYTES,
        )
        if not isinstance(value, Mapping):
            raise SelfBuildQualificationError("qualification journal must be an object")
        normalized = dict(value)
        observed_hash = normalized.pop("journal_sha256", None)
        expected_hash = hashlib.sha256(_canonical_json(normalized)).hexdigest()
        if observed_hash != expected_hash:
            raise SelfBuildQualificationError(
                "qualification journal failed its integrity hash"
            )
        normalized["journal_sha256"] = observed_hash
        return normalized

    def _write_journal(self, journal: Mapping[str, Any]) -> None:
        value = dict(journal)
        value.pop("journal_sha256", None)
        value["journal_sha256"] = hashlib.sha256(_canonical_json(value)).hexdigest()
        _atomic_write(self._journal_path(value["candidate_id"]), value)
        if isinstance(journal, dict):
            journal["journal_sha256"] = value["journal_sha256"]

    def _emit(
        self,
        *,
        level: str,
        event_type: str,
        message: str,
        candidate_id: str,
        operation_id: str,
        details: Mapping[str, Any],
        outcome: str,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="self_build.qualification",
            message=message,
            correlation={
                "candidate_id": candidate_id,
                "operation_id": operation_id,
            },
            details=details,
            outcome=outcome,
            durable=durable,
        )

    def _validate(
        self,
        plan: SelfBuildCandidatePlan,
        build: SelfBuildCandidateBuild,
        graph: GlobalWorkGraph,
        specs: Mapping[str, SelfBuildQualificationSpec],
    ) -> dict[str, SelfBuildQualificationSpec]:
        if not isinstance(plan, SelfBuildCandidatePlan):
            raise TypeError("plan must be a SelfBuildCandidatePlan")
        if not isinstance(build, SelfBuildCandidateBuild):
            raise TypeError("build must be a SelfBuildCandidateBuild")
        if not isinstance(graph, GlobalWorkGraph):
            raise TypeError("graph must be a GlobalWorkGraph")
        if (
            build.candidate_id != plan.candidate_id
            or build.plan_sha256 != plan.sha256()
        ):
            raise SelfBuildQualificationError("plan and sealed build identities differ")
        self.assembler.verify_build(build)
        if "candidate.process" not in self.assembler.policy.allowed_effects:
            raise SelfBuildQualificationError(
                "candidate effect policy does not authorize process checks"
            )
        normalized = dict(specs)
        if not normalized or len(normalized) > MAX_SELF_BUILD_QUALIFICATION_CHECKS:
            raise ValueError("qualification spec count is outside its bound")
        workload_ids = {item.request.workload_id for item in graph.items}
        if set(normalized) != workload_ids:
            raise SelfBuildQualificationError(
                "qualification specs differ from the scheduled work graph"
            )
        check_ids: set[str] = set()
        for item in graph.items:
            if item.request.operation_id != plan.operation_id:
                raise SelfBuildQualificationError(
                    "qualification resource request belongs to another operation"
                )
            spec = normalized[item.request.workload_id]
            if not isinstance(spec, SelfBuildQualificationSpec):
                raise TypeError("qualification spec contains an invalid value")
            if item.acceptance_check_ids != (spec.check_id,):
                raise SelfBuildQualificationError(
                    "scheduled acceptance check differs from qualification spec"
                )
            if spec.executable_id not in self.assembler.policy.allowed_executable_ids:
                raise SelfBuildQualificationError(
                    "qualification executable is not authorized by effect policy"
                )
            if spec.executable_id not in self.executables:
                raise SelfBuildQualificationError(
                    "qualification executable has no exact installed path"
                )
            check_ids.add(spec.check_id)
        if check_ids != set(plan.required_check_ids):
            raise SelfBuildQualificationError(
                "scheduled qualification checks differ from the reviewed plan"
            )
        return normalized

    def _run_one(
        self,
        spec: SelfBuildQualificationSpec,
        receipt: Any,
        build_root: Path,
        cancellation: CancellationSignal | None = None,
    ) -> ResourceGovernedNativeProcessResult:
        cwd = (
            build_root if spec.cwd_relative is None else build_root / spec.cwd_relative
        )
        try:
            resolved = cwd.resolve(strict=True)
            if resolved != build_root and build_root not in resolved.parents:
                raise SelfBuildQualificationError("qualification cwd escaped candidate")
        except Exception:
            # The runner has not taken ownership of this admitted lease yet.
            try:
                _retry_resource_cleanup(
                    self.runner.broker.release,
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    now_ns=self.runner.clock_ns(),
                    reason="qualification_cwd_preflight_failed",
                )
            except (GlobalResourceBrokerError, sqlite3.Error) as error:
                note_failure(
                    "self_build.qualification.lease_release_failed",
                    "Could not release the qualification lease after cwd validation failed.",
                    component="self_build_qualification",
                    error=error,
                    code="self_build.qualification.lease_release_failed",
                    kind="resource",
                    log=self.operation_log,
                    correlation={"operation_id": receipt.request.operation_id},
                )
            raise
        return self.runner.run_admitted(
            receipt,
            (str(self.executables[spec.executable_id]), *spec.arguments),
            cwd=resolved,
            timeout_seconds=spec.timeout_seconds,
            cancellation=cancellation,
            environment_overrides={
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "AR_SELF_BUILD_CANDIDATE_ID": receipt.request.workload_id,
            },
        )

    def run(
        self,
        plan: SelfBuildCandidatePlan,
        build: SelfBuildCandidateBuild,
        graph: GlobalWorkGraph,
        specs: Mapping[str, SelfBuildQualificationSpec],
        *,
        started_at_ns: int,
        cancellation: CancellationSignal | None = None,
    ) -> SelfBuildQualificationOutcome:
        if (
            isinstance(started_at_ns, bool)
            or not isinstance(started_at_ns, int)
            or started_at_ns < 1
        ):
            raise ValueError("started_at_ns must be a positive integer")
        normalized = self._validate(plan, build, graph, specs)
        build_root = Path(build.immutable_path).resolve(strict=True)
        before = self.assembler.verify_build(build)
        existing = self._load_journal(plan.candidate_id)
        expected_identity = {
            "candidate_id": plan.candidate_id,
            "build_id": build.build_id,
            "plan_sha256": plan.sha256(),
            "work_graph_sha256": graph.sha256(),
        }
        if existing is not None:
            if any(
                existing.get(key) != value for key, value in expected_identity.items()
            ):
                raise SelfBuildQualificationError(
                    "candidate qualification journal belongs to another reviewed graph"
                )
            if existing.get("state") == "completed":
                outcome = SelfBuildQualificationOutcome.from_dict(
                    existing.get("outcome")
                )
                if (
                    outcome.candidate_id != plan.candidate_id
                    or outcome.build_id != build.build_id
                    or outcome.plan_sha256 != plan.sha256()
                    or outcome.work_graph_sha256 != graph.sha256()
                ):
                    raise SelfBuildQualificationError(
                        "completed qualification outcome identity differs from its journal"
                    )
                for result in outcome.native_results:
                    self._verify_native_result(result)
                self._emit(
                    level="INFO",
                    event_type="self_build.qualification.replayed",
                    message="Replayed a complete verified candidate qualification.",
                    candidate_id=plan.candidate_id,
                    operation_id=plan.operation_id,
                    details={"outcome_sha256": outcome.sha256()},
                    outcome="replayed",
                    durable=True,
                )
                return outcome
            if existing.get("state") != "running":
                raise SelfBuildQualificationError(
                    "qualification journal state is unsupported"
                )
            completed = set(existing.get("completed_workload_ids", ()))
            failed = set(existing.get("failed_workload_ids", ()))
            known_workloads = {item.request.workload_id for item in graph.items}
            if (completed & failed) or not (completed | failed) <= known_workloads:
                raise SelfBuildQualificationError(
                    "qualification journal workload state is invalid"
                )
            checks = {
                item["check_id"]: SelfBuildCheckResult(**item)
                for item in existing.get("check_results", ())
            }
            native = {
                item["workload_id"]: ResourceGovernedNativeProcessResult.from_dict(
                    item["result"]
                )
                for item in existing.get("native_results", ())
            }
            if len(native) != len(existing.get("native_results", ())):
                raise SelfBuildQualificationError(
                    "qualification journal contains duplicate native results"
                )
            for result in native.values():
                self._verify_native_result(result)
            effective_started_at_ns = existing.get("started_at_ns")
            if (
                isinstance(effective_started_at_ns, bool)
                or not isinstance(effective_started_at_ns, int)
                or effective_started_at_ns < 1
            ):
                raise SelfBuildQualificationError(
                    "qualification journal start time is invalid"
                )
            journal = existing
        else:
            completed = set()
            failed = set()
            checks = {}
            native = {}
            effective_started_at_ns = started_at_ns
            journal = {
                "schema_version": SELF_BUILD_SCHEMA_VERSION,
                **expected_identity,
                "state": "running",
                "completed_workload_ids": [],
                "failed_workload_ids": [],
                "check_results": [],
                "native_results": [],
                "started_at_ns": started_at_ns,
                "updated_at_ns": started_at_ns,
                "outcome": None,
            }
            self._write_journal(journal)
        self._emit(
            level="INFO",
            event_type="self_build.qualification.started",
            message="Started H2-scheduled candidate qualification.",
            candidate_id=plan.candidate_id,
            operation_id=plan.operation_id,
            details={
                "build_id": build.build_id,
                "graph_sha256": graph.sha256(),
                "check_count": len(normalized),
                "max_parallel": self.max_parallel,
            },
            outcome="started",
            durable=True,
        )
        while len(completed | failed) < len(graph.items):
            now_ns = max(time.time_ns(), started_at_ns)
            if cancellation is not None and cancellation.is_set():
                # Finish the remaining checks as cancelled evidence before H2
                # admission. Completed receipts are retained and never repeated.
                for workload_id in sorted(set(normalized) - completed - failed):
                    spec = normalized[workload_id]
                    evidence = hashlib.sha256(_canonical_json({
                        'workload_id': workload_id, 'reason': 'cancelled_before_admission',
                    })).hexdigest()
                    checks[spec.check_id] = SelfBuildCheckResult(
                        SELF_BUILD_SCHEMA_VERSION, spec.check_id, 'self-build-scheduler',
                        'failed', evidence, now_ns,
                    )
                    failed.add(workload_id)
                self._emit(
                    level='INFO', event_type='self_build.qualification.cancelled',
                    message='Stopped qualification before admitting remaining checks.',
                    candidate_id=plan.candidate_id, operation_id=plan.operation_id,
                    details={'failed_workload_ids': sorted(failed)},
                    outcome='cancelled', durable=True,
                )
                break
            admission = admit_ready_frontier(
                self.runner.broker,
                graph,
                completed_workload_ids=completed,
                failed_workload_ids=failed,
                now_ns=now_ns,
                max_admissions=self.max_parallel,
            )
            for workload_id in admission.failed_dependency_workload_ids:
                if workload_id in failed:
                    continue
                failed.add(workload_id)
                spec = normalized[workload_id]
                evidence = hashlib.sha256(
                    _canonical_json(
                        {
                            "workload_id": workload_id,
                            "reason": "dependency_failed",
                        }
                    )
                ).hexdigest()
                checks[spec.check_id] = SelfBuildCheckResult(
                    SELF_BUILD_SCHEMA_VERSION,
                    spec.check_id,
                    "self-build-scheduler",
                    "failed",
                    evidence,
                    now_ns,
                )
            if not admission.admitted:
                unresolved = (
                    {item.request.workload_id for item in graph.items}
                    - completed
                    - failed
                )
                if not unresolved:
                    journal.update(
                        {
                            "completed_workload_ids": sorted(completed),
                            "failed_workload_ids": sorted(failed),
                            "check_results": [
                                checks[item].as_dict() for item in sorted(checks)
                            ],
                            "updated_at_ns": max(time.time_ns(), started_at_ns),
                        }
                    )
                    self._write_journal(journal)
                    break
                reason = (
                    admission.backpressured[0][1]
                    if admission.backpressured
                    else "ready frontier made no progress"
                )
                raise SelfBuildQualificationBackpressure(reason)
            with ThreadPoolExecutor(
                max_workers=min(self.max_parallel, len(admission.admitted)),
                thread_name_prefix="ar-self-build-check",
            ) as pool:
                futures = {
                    pool.submit(
                        self._run_one,
                        normalized[receipt.request.workload_id],
                        receipt,
                        build_root,
                        cancellation,
                    ): receipt
                    for receipt in admission.admitted
                }
                for future in as_completed(futures):
                    receipt = futures[future]
                    workload_id = receipt.request.workload_id
                    spec = normalized[workload_id]
                    try:
                        result = future.result()
                        native[workload_id] = result
                        status = "passed" if result.status == "completed" else "failed"
                        evidence = hashlib.sha256(result.to_json()).hexdigest()
                    except Exception as error:
                        note_failure("self_build.qualification.check_raised",
                                     "A self-build qualification check raised an error and is recorded as failed.",
                                     component="self_build_qualification", error=error,
                                     code="self_build.check_raised", log=self.operation_log,
                                     correlation={"candidate_id": plan.candidate_id,
                                                  "operation_id": plan.operation_id,
                                                  "workload_id": workload_id})
                        status = "failed"
                        evidence = hashlib.sha256(
                            _canonical_json(
                                {
                                    "workload_id": workload_id,
                                    "error_type": type(error).__name__,
                                }
                            )
                        ).hexdigest()
                    checks[spec.check_id] = SelfBuildCheckResult(
                        SELF_BUILD_SCHEMA_VERSION,
                        spec.check_id,
                        spec.executor_id,
                        status,
                        evidence,
                        max(time.time_ns(), now_ns),
                    )
                    (completed if status == "passed" else failed).add(workload_id)
            observed = self.assembler.verify_build(build)
            if observed != before:
                raise SelfBuildWorkspaceIntegrityError(
                    "qualification mutated the sealed candidate"
                )
            journal.update(
                {
                    "completed_workload_ids": sorted(completed),
                    "failed_workload_ids": sorted(failed),
                    "check_results": [
                        checks[item].as_dict() for item in sorted(checks)
                    ],
                    "native_results": [
                        {"workload_id": item, "result": native[item].as_dict()}
                        for item in sorted(native)
                    ],
                    "updated_at_ns": max(time.time_ns(), started_at_ns),
                }
            )
            self._write_journal(journal)
        ordered_checks = tuple(checks[item] for item in sorted(checks))
        if {item.check_id for item in ordered_checks} != set(plan.required_check_ids):
            raise SelfBuildQualificationError(
                "qualification did not produce every required check receipt"
            )
        completed_at_ns = max(time.time_ns(), started_at_ns)
        outcome = SelfBuildQualificationOutcome(
            SELF_BUILD_SCHEMA_VERSION,
            build.candidate_id,
            build.build_id,
            plan.sha256(),
            graph.sha256(),
            ordered_checks,
            tuple(native[item] for item in sorted(native)),
            effective_started_at_ns,
            completed_at_ns,
            all(item.status == "passed" for item in ordered_checks),
        )
        journal.update(
            {
                "state": "completed",
                "completed_workload_ids": sorted(completed),
                "failed_workload_ids": sorted(failed),
                "check_results": [item.as_dict() for item in ordered_checks],
                "native_results": [
                    {"workload_id": item, "result": native[item].as_dict()}
                    for item in sorted(native)
                ],
                "updated_at_ns": completed_at_ns,
                "outcome": outcome.as_dict(),
            }
        )
        self._write_journal(journal)
        self._emit(
            level="INFO" if outcome.accepted else "ERROR",
            event_type="self_build.qualification.completed",
            message="Completed H2-scheduled candidate qualification.",
            candidate_id=plan.candidate_id,
            operation_id=plan.operation_id,
            details={
                "outcome_sha256": outcome.sha256(),
                "accepted": outcome.accepted,
                "passed_count": sum(item.status == "passed" for item in ordered_checks),
                "failed_count": sum(item.status == "failed" for item in ordered_checks),
            },
            outcome="accepted" if outcome.accepted else "rejected",
            durable=True,
        )
        return outcome


__all__ = [
    "MAX_SELF_BUILD_QUALIFICATION_CHECKS",
    "MAX_SELF_BUILD_QUALIFICATION_JOURNAL_BYTES",
    "MAX_SELF_BUILD_QUALIFICATION_PARALLEL",
    "MAX_SELF_BUILD_QUALIFICATION_TIMEOUT_SECONDS",
    "SelfBuildQualificationBackpressure",
    "SelfBuildQualificationError",
    "SelfBuildQualificationExecutor",
    "SelfBuildQualificationOutcome",
    "SelfBuildQualificationSpec",
]
