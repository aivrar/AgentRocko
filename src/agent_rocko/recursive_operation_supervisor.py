"""Bounded concurrent execution of one durable H3 operation graph."""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, ExitStack
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass

from .durable_operation_graph import DurableOperationGraphAuthority, DurableOperationGraphConflict
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import GlobalResourceLeaseReceipt
from .global_work_scheduler import GlobalScheduledWork
from .harness_event_store import HarnessExecutionLeaseUnavailable, is_sqlite_busy
from .model_provider import CancellationSignal, ModelProviderError
from .model_cancellation import cancellation_deadline_unix_ns
from .resource_governed_execution import _retry_resource_cleanup
from .route_call_line import ADMISSION_WAIT
from .provider_failure_receipts import PROVIDER_FAILURE_CODES, RECOVERABLE_ROUTE_CODES
from .reviewer_contract import ReviewerVerdictError
from .operation_debug_log import OperationDebugLog, OperationDebugLogError
from .operation_graph_contracts import (
    DURABLE_OPERATION_GRAPH_SCHEMA_VERSION,
    DurableOperationGraphSnapshot,
    DurableWorkloadState,
    OperationAcceptanceResult,
    OperationSteeringInstruction,
)


MAX_RECURSIVE_SUPERVISOR_PASSES = 128
MAX_RECURSIVE_SUPERVISOR_WORKERS = 16
RECURSIVE_SUPERVISOR_STATUSES = frozenset(
    {
        "blocked",
        "busy",
        "cancelled",
        "cleanup_failed",
        "completed",
        "draining",
        "failed",
        "indeterminate",
        "pass_limit",
        "paused",
        "waiting_children",
    }
)

_IDENTIFIER = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_TERMINAL_WORKLOAD_STATES = frozenset({"completed", "failed", "cancelled"})
_POST_EFFECT_WORKLOAD_STATES = frozenset({"verifying", "reviewing"})
_INDETERMINATE_WORKLOAD_STATES = frozenset({"running", "cancel_requested"})
# Wave 19.5: the run observer ticks at the minimum on in-memory signals only; its store read backs off to the maximum.
_OBSERVER_MIN_POLL_SECONDS = 0.1
_OBSERVER_MAX_POLL_SECONDS = 1.0
_REAL_THREADING_EVENT = threading.Event


def _with_admission_wait(call, seconds):
    """Run a workload with its wait for a lease where its first model call can record it."""
    def run(context):
        token = ADMISSION_WAIT.set(None if seconds is None else [seconds])
        try:
            return call(context)
        finally:
            ADMISSION_WAIT.reset(token)
    return run


class RecursiveOperationSupervisorError(RuntimeError):
    """Raised when the supervisor cannot preserve its authority invariants."""


def _identifier(value: str, field: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _bounded_int(value: int, field: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{field} must be between 1 and {maximum}")
    return value


def _command_id(run_id: str, expected_operation_revision: int, *parts: object) -> str:
    # A durable workflow keeps its run ID across waits. Bind internal commands
    # to their H3 compare-and-swap revision so a resumed pass cannot collide
    # with an earlier pass; provider/workload request identities are unchanged.
    material = ":".join((run_id, str(expected_operation_revision), *(str(part) for part in parts)))
    return f"recursive-supervisor-{hashlib.sha256(material.encode('utf-8')).hexdigest()}"


@dataclass(frozen=True)
class SupervisedAcceptanceEvidence:
    """One executor-produced result for a declared acceptance check."""

    check_id: str
    status: str
    evidence_sha256: str

    def __post_init__(self) -> None:
        _identifier(self.check_id, "check_id")
        if self.status not in ("passed", "failed"):
            raise ValueError("acceptance evidence status must be passed or failed")
        if not isinstance(self.evidence_sha256, str) or _SHA256.fullmatch(
            self.evidence_sha256
        ) is None:
            raise ValueError("evidence_sha256 must be lowercase SHA-256")


@dataclass(frozen=True)
class SupervisedWorkloadOutcome:
    """Closed executor outcome; the supervisor alone mutates durable state."""

    status: str
    acceptance_evidence: tuple[SupervisedAcceptanceEvidence, ...] = ()
    failure_reason: str | None = None
    suspension_evidence_sha256: str | None = None

    def __post_init__(self) -> None:
        if self.status not in ("succeeded", "failed", "waiting_children"):
            raise ValueError("workload outcome status must be succeeded, failed or waiting_children")
        if not isinstance(self.acceptance_evidence, tuple):
            raise TypeError("acceptance_evidence must be a tuple")
        normalized = tuple(
            item
            if isinstance(item, SupervisedAcceptanceEvidence)
            else SupervisedAcceptanceEvidence(**dict(item))
            for item in self.acceptance_evidence
        )
        if len({item.check_id for item in normalized}) != len(normalized):
            raise ValueError("acceptance evidence check IDs must be unique")
        object.__setattr__(
            self,
            "acceptance_evidence",
            tuple(sorted(normalized, key=lambda item: item.check_id)),
        )
        if self.status == "waiting_children":
            if (
                not isinstance(self.suspension_evidence_sha256, str)
                or _SHA256.fullmatch(self.suspension_evidence_sha256) is None
                or self.acceptance_evidence
                or self.failure_reason is not None
            ):
                raise ValueError("waiting outcome requires only exact suspension evidence")
        elif self.suspension_evidence_sha256 is not None:
            raise ValueError("suspension evidence is allowed only for waiting outcome")
        if self.status in ("succeeded", "waiting_children"):
            if self.failure_reason is not None:
                raise ValueError("succeeded outcome cannot have failure_reason")
        elif (
            not isinstance(self.failure_reason, str)
            or not self.failure_reason
            or len(self.failure_reason.encode("utf-8")) > 512
        ):
            raise ValueError("failed outcome requires a bounded failure_reason")


@dataclass(frozen=True)
class SupervisedWorkloadContext:
    """Exact immutable authority handed to one workload executor."""

    operation_id: str
    workload: GlobalScheduledWork
    attempt: int
    receipt: GlobalResourceLeaseReceipt
    steering: tuple[OperationSteeringInstruction, ...]


@dataclass(frozen=True)
class RecursiveOperationSupervisorResult:
    """Bounded result that makes completion, backpressure, and ambiguity visible."""

    status: str
    snapshot: DurableOperationGraphSnapshot
    passes: int
    executed_workload_ids: tuple[str, ...]
    failed_workload_ids: tuple[str, ...]
    indeterminate_workload_ids: tuple[str, ...]
    backpressured_workload_ids: tuple[str, ...]
    cleanup_error_workload_ids: tuple[str, ...]
    blocked_reason: str | None = None

    def __post_init__(self) -> None:
        if self.status not in RECURSIVE_SUPERVISOR_STATUSES:
            raise ValueError("recursive supervisor status is unsupported")


WorkloadExecutor = Callable[[SupervisedWorkloadContext], SupervisedWorkloadOutcome]
WaitingWorkloadResolver = Callable[[DurableWorkloadState], SupervisedWorkloadOutcome | None]
WorkloadSuspensionResolver = Callable[[DurableWorkloadState], str | None]

# Slice 5 (b): the end row's reason, as a code AR's own code sets from fixed words, never text. Review round (3): a
# value's token shape alone does not make it public. Kept: the step reasons AR's executors and graph set
# (_STEP_REASONS; executor_error:/waiting_resolver_error: + _failure_cause's class name or registered code;
# nested_delivery_ + a delivery state from its fixed set), the blocked reasons (_BLOCKED_REASONS) and the broker's hold
# codes, the part before ": " (_HOLD_REASONS, _HOLD_PREFIXES). Anything else is left out.
_REASON_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,127}")
_REASONED_ENDS = frozenset({"failed", "blocked", "cancelled", "cleanup_failed", "indeterminate"})
_STEP_REASONS = frozenset({
    "dependency_failed", "acceptance_failed", "acceptance_evidence_mismatch", "invalid_waiting_resolver_outcome",
    "unexpected_acceptance_check_contract", "nested_child_not_accepted", "host_test_failed", "host_test_not_runnable",
    "host_test_config_failed", "host_test_original_run_allowance_exhausted",
    "host_generate_write_allowance_exhausted"})
_STEP_PREFIXES = ("executor_error:", "waiting_resolver_error:", "nested_delivery_")
_BLOCKED_REASONS = frozenset({"coordinator_observation_unavailable", "steering_requires_review"})
_HOLD_REASONS = frozenset({"insufficient_resources", "interactive_first", "resource_rejected", "request_id_is_terminal",
                           "resource_admission_rejected"})
_HOLD_PREFIXES = ("host_pressure_", "provider_quota_", "exclusive_workspace_")


def _known(value, names, prefixes=()) -> str | None:
    """The value when it is one of AR's own codes (in `names`, or a token starting with one of `prefixes`)."""
    if not isinstance(value, str) or not _REASON_TOKEN.fullmatch(value):
        return None
    return value if value in names or (prefixes and value.startswith(prefixes)) else None


def _end_cause(status, cancellation, given=None):
    """STEP1-D (D6, F8): who ended a cancelled operation: the supervision's own cancellation signal
    (model_cancellation.cancellation_cause), else the cause its caller handed over (`given`, a workflow's cancel-run);
    None for any other end, or when neither names one (the row then stays declared: in doubt it counts)."""
    if status != "cancelled":
        return None
    try:
        from .model_cancellation import CANCEL_CAUSES, cancellation_cause
        cause = cancellation_cause(cancellation) if cancellation is not None else None
        return cause or (given if given in CANCEL_CAUSES else None)
    except Exception:
        return None


# STEP1-G (G-1, G-2): the marks of failed steps whose failure a row further in already counted (failure_mark), kept
# while the supervisor still held the error (_record_outcome): (operation, operation created_at_ns, step, attempt,
# failure_reason) -> (code, kind). Process-wide, so a later supervision of the same round (a blocked end, then its
# failed end) still knows them. Review H2: a round's operation id is the workflow id's hash plus the round's index and
# a workflow id is named by its caller, so two installations in one process (or a workflow made again under its old
# id) can repeat an operation id: the operation's creation time keeps them apart. Bounded, oldest out; a restart
# forgets them: a failed step with no kept mark counts on the end row (in doubt).
_COUNTED_STEPS: dict[tuple[str, int, str, int, str], tuple[str, str]] = {}
_COUNTED_STEPS_KEPT = 4096
_COUNTED_STEPS_LOCK = threading.Lock()


def _step_key(operation_id: str, snapshot, item) -> tuple[str, int, str, int, str]:
    return (operation_id, snapshot.created_at_ns, item.workload_id, item.attempt, item.failure_reason)


def _keep_counted(key: tuple[str, int, str, int, str], error: BaseException, owner: str) -> None:
    """Keeps the error's mark for its step when the mark's code is the cause the step's reason names. A failure with
    no such mark removes any entry the key had (review H2: an old entry never speaks for a new failure). Never
    raises."""
    try:
        from .failure_mark import mark_of
        mark = mark_of(error)
        with _COUNTED_STEPS_LOCK:
            _COUNTED_STEPS.pop(key, None)
            if mark is None or key[4] != f"{owner}_error:{mark[0]}":
                return
            while len(_COUNTED_STEPS) >= _COUNTED_STEPS_KEPT:
                _COUNTED_STEPS.pop(next(iter(_COUNTED_STEPS)))
            _COUNTED_STEPS[key] = mark
    except Exception:
        pass


def _keep_end(operation_id: str, snapshot, status: str, details: Mapping) -> None:
    """STEP1-G (G-1): an end row that was written and COUNTS on its failed steps (it names the first one) is the one
    counted row for every failed step of the round that no row further in had counted (review H1: not only the first):
    each such step keeps a mark of its own reason's code with the kind the row counted, so a repeated end of the same
    round and the workflow's blocked row pass them on. A step whose reason is not one of AR's own codes keeps none (in
    doubt it counts). Never raises."""
    try:
        from .failure_mark import _valid
        from .log_failure import failure_of
        block = failure_of({"event_type": "harness.supervisor.terminal", "outcome": status, "details": details})
        if block is None or not details.get("first_failed_workload_id"):
            return
        with _COUNTED_STEPS_LOCK:
            for item in _failed_in_order(snapshot):
                key = _step_key(operation_id, snapshot, item)
                mark = _valid((_known(item.failure_reason, _STEP_REASONS, _STEP_PREFIXES), block.get("kind")))
                if item.failure_reason == "dependency_failed" or mark is None or key in _COUNTED_STEPS:
                    continue
                while len(_COUNTED_STEPS) >= _COUNTED_STEPS_KEPT:
                    _COUNTED_STEPS.pop(next(iter(_COUNTED_STEPS)))
                _COUNTED_STEPS[key] = mark
    except Exception:
        pass


def _keep_step_row(operation_id: str, snapshot, workload_id: str, row: Mapping) -> None:
    """STEP1-G review H11: a step the supervisor itself failed after a restart (a refusal at its start, a job the
    restart ended): its row, written and counted, is that failure's inner counted row; the step keeps its mark so the
    end rows pass it on. Never raises."""
    try:
        from .failure_mark import _valid
        from .log_failure import failure_of
        block = failure_of(row)
        mark = None if block is None else _valid((block.get("code"), block.get("kind")))
        item = next((item for item in snapshot.workloads if item.workload_id == workload_id
                     and item.state == "failed"), None)
        if mark is None or item is None:
            return
        with _COUNTED_STEPS_LOCK:
            key = _step_key(operation_id, snapshot, item)
            _COUNTED_STEPS.pop(key, None)
            while len(_COUNTED_STEPS) >= _COUNTED_STEPS_KEPT:
                _COUNTED_STEPS.pop(next(iter(_COUNTED_STEPS)))
            _COUNTED_STEPS[key] = mark
    except Exception:
        pass


def _counted_steps(operation_id: str, snapshot) -> dict:
    """{step: (code, kind)} for the failed steps of the snapshot whose failure is already counted. Never raises."""
    try:
        with _COUNTED_STEPS_LOCK:
            return {item.workload_id: _COUNTED_STEPS[key] for item in snapshot.workloads if item.state == "failed"
                    for key in [_step_key(operation_id, snapshot, item)] if key in _COUNTED_STEPS}
    except Exception:
        return {}


def _failed_count(snapshot) -> dict:
    """STEP1-G review H1: how many steps failed on their own (not only because a step they need failed), as an
    integer, on an end with any. Never raises."""
    try:
        count = sum(1 for item in snapshot.workloads
                    if item.state == "failed" and item.failure_reason != "dependency_failed")
        return {"failed_workload_count": count} if count else {}
    except Exception:
        return {}


def _failed_in_order(snapshot) -> list:
    """The failed steps, the first real failure first: never a dependency_failed one while a real failure exists."""
    return sorted((item for item in snapshot.workloads if item.state == "failed"),
                  key=lambda item: (item.failure_reason == "dependency_failed", item.updated_at_ns, item.workload_id))


def counted_end(operation_id: str, snapshot) -> dict | None:
    """STEP1-G (G-2 b): for a row above the supervisor that ends on this operation's failed steps (the workflow's
    blocked row): passed_on_fields of the first real failed step when every failed step's failure is already counted
    (the kept marks); else None, and that row counts. Never raises."""
    try:
        return _passed_on_steps(_failed_in_order(snapshot), _counted_steps(operation_id, snapshot))
    except Exception:
        return None


def _passed_on_steps(failed, counted) -> dict | None:
    """STEP1-G (G-2 a, b): when every failed step of an end either failed only because a step it needs failed
    (dependency_failed) or failed with a failure a row further in already counted: passed_on_fields of the first one's
    mark, so the end row passes them on. Else None: the end counts."""
    real = [item for item in failed if item.failure_reason != "dependency_failed"]
    marks = [(counted or {}).get(item.workload_id) for item in real]
    if not real or any(mark is None for mark in marks):
        return None
    from .log_failure import passed_on_fields
    return passed_on_fields(marks[0][0], marks[0][1])


def _terminal_failure(status, blocked_reason, snapshot, backpressure_reasons, cause=None, counted=None,
                      stalled=False) -> dict:
    """Slice 5 (b): why an operation that did not complete ended, as a `failure` block (log_failure.failure_fields).
    Review round: a reason on the row must be true, or absent.
    - cancelled: kind "cancelled", nothing else (a person's cancel has no code of its own).
    - failed, cleanup_failed, indeterminate: the first real failure by time (the failed workload with the earliest
      update), never a dependency_failed one while a real failure exists; its ID and its reason when it is one of
      AR's own codes.
    - blocked: the blocked reason, else the hold code of a workload still waiting for admission at the end (the part
      of the broker's "code: words" before ": ").
    {} for any other end. Never raises.
    STEP1-G (G-2 a, b): `counted`, {step: (code, kind)} of the failed steps whose failure a row further in already
    counted (_counted_steps). A failed end whose failed steps are all counted (or failed only because a step they
    need failed) passes the first one on (passed_on_fields), and so does a blocked end with no reason of its own (no
    blocked reason, no hold code, no step held for admission) whose failed steps are all counted. Review H13: and no
    ready work left unevaluated (`stalled`): a stall is a cause of its own, so that end counts. Else as before."""
    try:
        if status not in _REASONED_ENDS:
            return {}
        from .log_failure import failure_fields
        if status == "cancelled":
            from .model_cancellation import ended_by_person_or_ar
            if ended_by_person_or_ar(cause):  # STEP1-D (D6): a person's or caller's cancel or a shutdown: no failure.
                return {"stopped_by": cause}
            return failure_fields(kind="cancelled", stopped_by=cause)
        if status == "blocked":
            code = _known(blocked_reason, _BLOCKED_REASONS)
            if code is None:
                held = {item.workload_id for item in snapshot.workloads if item.state == "pending"}
                code = next((found for workload_id, reason in sorted(backpressure_reasons.items())
                             if workload_id in held and isinstance(reason, str)
                             for found in [_known(reason.partition(": ")[0], _HOLD_REASONS, _HOLD_PREFIXES)]
                             if found), None)
                if code is None and not blocked_reason and not held & set(backpressure_reasons) and not stalled:
                    failed = _failed_in_order(snapshot)
                    passed = _passed_on_steps(failed, counted)
                    if passed is not None:
                        return {"first_failed_workload_id": failed[0].workload_id, **passed}
            return failure_fields(code=code)
        failed = _failed_in_order(snapshot)
        first = failed[0] if failed else None
        passed = _passed_on_steps(failed, counted) if status == "failed" else None
        if passed is not None:
            return {"first_failed_workload_id": first.workload_id, **passed}
        code = _known(first.failure_reason, _STEP_REASONS, _STEP_PREFIXES) if first is not None else None
        return {**({"first_failed_workload_id": first.workload_id} if first is not None else {}),
                **failure_fields(code=code)}
    except Exception:
        return {}


class RecursiveOperationSupervisor:
    """Run dependency-ready workloads through existing H2/H3 authorities.

    ``running`` is the durable pre-effect barrier. A reconstructed running or
    cancel-requested workload is reported as indeterminate and is never
    dispatched again. Verification/review states may resume only when their
    complete acceptance evidence was already persisted.
    Prepared child waits retain their original fenced identity for recovery;
    their resolver runs only after that H2 lease no longer owns capacity.
    """

    def __init__(
        self,
        operation_graph: DurableOperationGraphAuthority,
        resource_broker: GlobalResourceBroker,
        executors: Mapping[str, WorkloadExecutor],
        *,
        debug_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] | None = None,
        waiting_resolver: WaitingWorkloadResolver | None = None,
        suspension_resolver: WorkloadSuspensionResolver | None = None,
        completed_resolver: Callable[[SupervisedWorkloadContext], SupervisedWorkloadOutcome | None] | None = None,
        completion_guard: Callable[[DurableOperationGraphSnapshot], str | None] | None = None,
        interrupted_resolver: Callable[[SupervisedWorkloadContext],
                                       tuple[str, Callable[[], bool]] | None] | None = None,
        workflow_id: str | None = None,
        serialize_same_owner_capsules: bool = False,
    ) -> None:
        if not isinstance(operation_graph, DurableOperationGraphAuthority):
            raise TypeError("operation_graph must be a DurableOperationGraphAuthority")
        if not isinstance(resource_broker, GlobalResourceBroker):
            raise TypeError("resource_broker must be a GlobalResourceBroker")
        if operation_graph.resource_broker is not resource_broker:
            raise ValueError("operation graph must use the same resource broker")
        if not isinstance(executors, Mapping):
            raise TypeError("executors must be a mapping")
        normalized: dict[str, WorkloadExecutor] = {}
        for workload_id, executor in executors.items():
            workload_id = _identifier(workload_id, "workload_id")
            if not callable(executor):
                raise TypeError("every workload executor must be callable")
            normalized[workload_id] = executor
        if debug_log is not None and not isinstance(debug_log, OperationDebugLog):
            raise TypeError("debug_log must be an OperationDebugLog or null")
        if clock_ns is not None and not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        if waiting_resolver is not None and not callable(waiting_resolver):
            raise TypeError("waiting_resolver must be callable or null")
        if suspension_resolver is not None and not callable(suspension_resolver):
            raise TypeError("suspension_resolver must be callable or null")
        self.operation_graph = operation_graph
        self.resource_broker = resource_broker
        self.executors = normalized
        self.debug_log = debug_log
        self.clock_ns = time.time_ns if clock_ns is None else clock_ns
        self.waiting_resolver = waiting_resolver
        self.suspension_resolver = suspension_resolver
        if completed_resolver is not None and not callable(completed_resolver):
            raise TypeError("completed_resolver must be callable or null")
        self.completed_resolver = completed_resolver
        if completion_guard is not None and not callable(completion_guard):
            raise TypeError("completion_guard must be callable or null")
        self.completion_guard = completion_guard
        if interrupted_resolver is not None and not callable(interrupted_resolver):
            raise TypeError("interrupted_resolver must be callable or null")
        self.interrupted_resolver = interrupted_resolver
        # Slice 5 (b): the workflow this operation runs for, on every row of this supervisor (None outside one).
        self.workflow_id = workflow_id if isinstance(workflow_id, str) and 0 < len(workflow_id) <= 128 else None
        self.serialize_same_owner_capsules = bool(serialize_same_owner_capsules)
        self._cancel_lock = threading.RLock()
        self._drain_finished = threading.Event()
        self._drain_finished.set()

    def _emit(
        self,
        *,
        event_type: str,
        level: str,
        message: str,
        outcome: str,
        run_id: str,
        details: Mapping[str, object] | None = None,
    ) -> bool:
        """STEP1-G (G-1): True only when the log's write returned (the end row then keeps the mark it counted)."""
        if self.debug_log is None:
            return False
        try:
            self.debug_log.emit(
                level=level,
                event_type=event_type,
                component="recursive_operation_supervisor",
                message=message,
                correlation={
                    "operation_id": self.operation_graph.operation_id,
                    "run_id": run_id,
                    **({"workflow_id": self.workflow_id} if self.workflow_id else {}),
                },
                details=details,
                outcome=outcome,
                durable=level != "DEBUG",
            )
            return True
        except (OperationDebugLogError, OSError):
            return False

    def _snapshot(self) -> DurableOperationGraphSnapshot:
        snapshot = self.operation_graph.snapshot()
        if snapshot is None:
            raise RecursiveOperationSupervisorError("operation graph is missing")
        return snapshot

    def _planned(self, snapshot: DurableOperationGraphSnapshot, workload_id: str) -> GlobalScheduledWork:
        return next(
            item
            for item in snapshot.graph.items
            if item.request.workload_id == workload_id
        )

    def _receipt(self, state: DurableWorkloadState) -> GlobalResourceLeaseReceipt:
        if state.lease_id is None or state.fencing_token is None:
            raise RecursiveOperationSupervisorError("active workload lacks a lease")
        view = self.resource_broker.lease_view(state.lease_id)
        receipt = view.receipt
        if (
            view.status != "active"
            or receipt.fencing_token != state.fencing_token
            or receipt.request.operation_id != self.operation_graph.operation_id
            or receipt.request.workload_id != state.workload_id
            or receipt.request.owner_instance_id != state.owner_capsule_id
        ):
            raise RecursiveOperationSupervisorError(
                "workload lease is not the exact active H2 authority"
            )
        return receipt

    def _failure_cause(self, outcome: BaseException, *, run_id: str, workload_id: str) -> str:
        """The cause a failed step's reason names (`executor_error:<cause>`) for the error its executor raised: the
        one rule for a step that failed in its run and for a refusal its record proves after a restart (Source331a)."""
        # Exception messages and arbitrary provider codes may contain private
        # data. Retain only known typed causes in the public H3 projection.
        cause = type(outcome).__name__
        if (isinstance(outcome, ModelProviderError) and type(outcome.code) is str
                and outcome.code in PROVIDER_FAILURE_CODES):
            cause = outcome.code
        if isinstance(outcome, ReviewerVerdictError):
            # NEW-7: only the closed reason code is logged; the verdict text never is.
            cause = "ReviewerVerdictError"
            self._emit(event_type="harness.supervisor.workload.reviewer_verdict_invalid", level="INFO",
                       message="reviewer verdict failed the strict contract", outcome="failed", run_id=run_id,
                       details={"workload_id": workload_id, "code": outcome.reason_code})
        from .harness_reportable_errors import reportable
        limit = reportable(outcome)
        if limit is not None:
            # Source281: a limit AR enforces keeps its registered code (parsers of failure_reason stay exact);
            # its message, AR's own words and whole numbers only, goes to the operation log.
            cause = limit.reportable_code
            self._emit(event_type="harness.supervisor.workload.limit_reached", level="INFO",
                       message=limit.message, outcome="failed", run_id=run_id,
                       details={"workload_id": workload_id, "code": limit.reportable_code})
        elif cause == "ModelHarnessRuntimeError" or type(outcome).__name__.startswith("ModelHarness"):
            # OW29: log closed-set diagnostic cause for pre-call ModelHarnessRuntimeError
            # failures (never arbitrary provider/user text) so fast failures stay actionable.
            inner = outcome.__cause__
            inner_type = None if inner is None else type(inner).__name__
            inner_code = (
                inner.code
                if isinstance(inner, ModelProviderError)
                and type(inner.code) is str
                and inner.code in PROVIDER_FAILURE_CODES
                else None
            )
            text = str(outcome).lower()
            runtime_cause = (
                "active_executor_conflict"
                if (
                    isinstance(inner, HarnessExecutionLeaseUnavailable)
                    or "active executor" in text
                    or "active model executor" in text
                )
                else "route_concurrency_or_capacity" if "capacity" in text or "concurrency" in text or "slot" in text or "busy" in text
                else "session_policy_mismatch" if "policy" in text
                else "payload_bound_exceeded" if "bound" in text or "exceeds" in text
                else "uncomposed_authority" if "not composed" in text or "requires" in text
                else "mediated_execution_failed" if "mediated" in text
                else "other"
            )
            self._emit(
                event_type="harness.supervisor.workload.runtime_error",
                level="WARNING",
                message="Workload failed with a harness runtime error.",
                outcome="failed",
                run_id=run_id,
                details={
                    "workload_id": workload_id,
                    "error_type": type(outcome).__name__,
                    "runtime_cause": runtime_cause,
                    "cause_type": inner_type,
                    "cause_code": inner_code,
                },
            )
        return cause

    def _release(self, state: DurableWorkloadState, *, reason: str) -> None:
        if state.lease_id is None or state.fencing_token is None:
            raise RecursiveOperationSupervisorError("terminal workload lost its lease")
        self.resource_broker.release(
            lease_id=state.lease_id,
            fencing_token=state.fencing_token,
            owner_instance_id=state.owner_capsule_id,
            operation_id=self.operation_graph.operation_id,
            now_ns=self.clock_ns(),
            reason=reason,
        )

    def _settle_waiting_lease(
        self, snapshot: DurableOperationGraphSnapshot, state: DurableWorkloadState,
    ) -> GlobalResourceLeaseReceipt:
        """Prove the suspended executor's exact H2 authority is no longer live."""
        if state.lease_id is None or state.fencing_token is None:
            raise RecursiveOperationSupervisorError("waiting workload lost its original lease")
        view = self.resource_broker.lease_view(state.lease_id)
        receipt = view.receipt
        if (
            receipt.lease_id != state.lease_id
            or receipt.fencing_token != state.fencing_token
            or receipt.request != self._planned(snapshot, state.workload_id).request
        ):
            raise RecursiveOperationSupervisorError("waiting workload lease differs from durable H3 state")
        if view.status == "active":
            self._release(state, reason="workload_waiting_children")
            view = self.resource_broker.lease_view(state.lease_id)
        if view.status not in ("released", "expired", "revoked"):
            raise RecursiveOperationSupervisorError("waiting workload still requires H2 cleanup")
        return receipt

    def _resolve_waiting(
        self,
        snapshot: DurableOperationGraphSnapshot,
        state: DurableWorkloadState,
        *,
        run_id: str,
        pass_number: int,
    ) -> DurableOperationGraphSnapshot:
        receipt = self._settle_waiting_lease(snapshot, state)
        if self.waiting_resolver is None:
            return snapshot
        try:
            outcome = self.waiting_resolver(state)
        except Exception as exc:
            outcome = exc
        if outcome is None:
            return self._snapshot()
        snapshot = self._snapshot()
        state = self._state(snapshot, state.workload_id)
        if state.state == "cancelled":
            return snapshot
        if state.state != "waiting_children":
            raise RecursiveOperationSupervisorError("waiting state changed during resolution")
        if isinstance(outcome, SupervisedWorkloadOutcome) and outcome.status == "waiting_children":
            outcome = SupervisedWorkloadOutcome("failed", failure_reason="invalid_waiting_resolver_outcome")
        context = SupervisedWorkloadContext(
            snapshot.operation_id, self._planned(snapshot, state.workload_id),
            state.attempt, receipt, snapshot.steering,
        )
        snapshot, _ = self._record_outcome(
            snapshot, context, outcome, run_id=run_id, pass_number=pass_number,
        )
        return snapshot

    def _reconcile_cancel_requested(
        self,
        snapshot: DurableOperationGraphSnapshot,
        *,
        live_ids: set[str],
        cleanup_errors: set[str],
        run_id: str,
        pass_number: int,
    ) -> DurableOperationGraphSnapshot:
        """Settle cancellation only from exact, already cleaned-up H2 authority."""

        for state in tuple(snapshot.workloads):
            if state.state != "cancel_requested" or state.workload_id in live_ids:
                continue
            try:
                if state.lease_id is None or state.fencing_token is None:
                    raise RecursiveOperationSupervisorError(
                        "cancel_requested workload lacks a complete lease identity"
                    )
                view = self.resource_broker.lease_view(state.lease_id)
                receipt = view.receipt
                if (
                    receipt.lease_id != state.lease_id
                    or receipt.fencing_token != state.fencing_token
                    or receipt.request.operation_id != snapshot.operation_id
                    or receipt.request.workload_id != state.workload_id
                    or receipt.request.owner_instance_id != state.owner_capsule_id
                ):
                    raise RecursiveOperationSupervisorError(
                        "cancel_requested workload lease differs from durable H3 state"
                    )
                if view.status not in ("released", "expired", "revoked"):
                    self.resource_broker.recover_stopped_local_requests(
                        receipt, now_ns=self.clock_ns(),
                    )
                    view = self.resource_broker.lease_view(state.lease_id)
                    if view.status not in ("released", "expired", "revoked"):
                        continue
                snapshot = self._transition(
                    snapshot,
                    state,
                    "cancelled",
                    run_id=run_id,
                    pass_number=pass_number,
                    stage="cancelled-from-terminal-lease",
                )
            except Exception:
                cleanup_errors.add(state.workload_id)
                continue
            self._emit(
                event_type="harness.supervisor.cancellation.reconciled",
                level="INFO",
                message="Child cancellation reconciled from an exact terminal lease",
                outcome="cancelled",
                run_id=run_id,
                details={
                    "workload_id": state.workload_id,
                    "lease_id": state.lease_id,
                    "fencing_token": state.fencing_token,
                    "lease_status": view.status,
                    "operation_revision": snapshot.revision,
                },
            )
        return snapshot

    def _reconcile_terminal_leases(
        self, snapshot: DurableOperationGraphSnapshot, settled: set[tuple[str, str, int]] | None = None,
    ) -> None:
        """Finish only the safe H2 release side of a persisted terminal state. Wave 19: `settled` (one run's) holds
        the terminal leases already confirmed released, verified once, so later passes open no broker connection for
        them again (a lease that ended never becomes active again). Keyed by (lease, workload, token): each workload
        naming a lease has its own broker identity check."""

        for state in snapshot.workloads:
            if state.state not in _TERMINAL_WORKLOAD_STATES or state.lease_id is None:
                continue
            if settled is not None and (state.lease_id, state.workload_id, state.fencing_token) in settled:
                continue
            if state.fencing_token is None:
                raise RecursiveOperationSupervisorError(
                    "terminal workload has an incomplete lease identity"
                )
            view = self.resource_broker.lease_view(state.lease_id)
            if (
                view.receipt.fencing_token != state.fencing_token
                or view.receipt.request.operation_id != snapshot.operation_id
                or view.receipt.request.workload_id != state.workload_id
                or view.receipt.request.owner_instance_id != state.owner_capsule_id
            ):
                raise RecursiveOperationSupervisorError(
                    "terminal workload lease differs from durable H3 state"
                )
            if view.status == "active":
                self._release(
                    state,
                    reason=(
                        "workload_completed"
                        if state.state == "completed"
                        else "workload_cancelled"
                        if state.state == "cancelled"
                        else "workload_failed"
                    ),
                )
            elif view.status == "cleanup_required":
                raise RecursiveOperationSupervisorError(
                    "terminal workload lease still requires attributed cleanup"
                )
            elif settled is not None and view.status in ("released", "expired", "revoked"):
                settled.add((state.lease_id, state.workload_id, state.fencing_token))

    def _transition(
        self,
        snapshot: DurableOperationGraphSnapshot,
        state: DurableWorkloadState,
        target: str,
        *,
        run_id: str,
        pass_number: int,
        stage: str,
        failure_reason: str | None = None,
        suspension_evidence_sha256: str | None = None,
    ) -> DurableOperationGraphSnapshot:
        return self.operation_graph.transition_workload(
            state.workload_id,
            target,
            expected_operation_revision=snapshot.revision,
            expected_workload_attempt=state.attempt,
            observed_at_ns=self.clock_ns(),
            command_id=_command_id(
                run_id,
                snapshot.revision,
                pass_number,
                state.workload_id,
                state.attempt,
                stage,
            ),
            failure_reason=failure_reason,
            suspension_evidence_sha256=suspension_evidence_sha256,
        ).snapshot

    @staticmethod
    def _state(snapshot: DurableOperationGraphSnapshot, workload_id: str) -> DurableWorkloadState:
        return next(item for item in snapshot.workloads if item.workload_id == workload_id)

    def _finish_from_evidence(
        self,
        snapshot: DurableOperationGraphSnapshot,
        state: DurableWorkloadState,
        *,
        run_id: str,
        pass_number: int,
    ) -> tuple[DurableOperationGraphSnapshot, bool]:
        planned = self._planned(snapshot, state.workload_id)
        evidence = {item.check_id: item for item in state.acceptance_results}
        if set(evidence) != set(planned.acceptance_check_ids):
            return snapshot, False
        if state.state == "verifying":
            snapshot = self._transition(
                snapshot,
                state,
                "reviewing",
                run_id=run_id,
                pass_number=pass_number,
                stage="resume-reviewing",
            )
            state = self._state(snapshot, state.workload_id)
        failed = any(item.status != "passed" for item in evidence.values())
        snapshot = self._transition(
            snapshot,
            state,
            "failed" if failed else "completed",
            run_id=run_id,
            pass_number=pass_number,
            stage="resume-terminal",
            failure_reason="acceptance_failed" if failed else None,
        )
        self._release(
            self._state(snapshot, state.workload_id),
            reason="workload_failed" if failed else "workload_completed",
        )
        return snapshot, True

    def _record_outcome(
        self,
        snapshot: DurableOperationGraphSnapshot,
        context: SupervisedWorkloadContext,
        outcome: SupervisedWorkloadOutcome | BaseException,
        *,
        run_id: str,
        pass_number: int,
    ) -> tuple[DurableOperationGraphSnapshot, bool]:
        state = self._state(snapshot, context.workload.request.workload_id)
        if state.state == "cancel_requested":
            snapshot = self._transition(
                snapshot,
                state,
                "cancelled",
                run_id=run_id,
                pass_number=pass_number,
                stage="cancelled",
            )
            self._release(self._state(snapshot, state.workload_id), reason="workload_cancelled")
            return snapshot, False
        if state.state not in ("running", "waiting_children"):
            raise RecursiveOperationSupervisorError(
                "workload state changed outside the supervisor during execution"
            )
        if isinstance(outcome, BaseException):
            owner = "waiting_resolver" if state.state == "waiting_children" else "executor"
            reason = f"{owner}_error:{self._failure_cause(outcome, run_id=run_id, workload_id=state.workload_id)}"[:512]
            # STEP1-G (G-1): the error is dropped below (only its reason stays); its mark is kept for the end row.
            _keep_counted((self.operation_graph.operation_id, snapshot.created_at_ns, state.workload_id, state.attempt,
                           reason), outcome, owner)
            snapshot = self._transition(
                snapshot,
                state,
                "failed",
                run_id=run_id,
                pass_number=pass_number,
                stage="executor-failed",
                failure_reason=reason,
            )
            self._release(self._state(snapshot, state.workload_id), reason="workload_failed")
            return snapshot, False
        if not isinstance(outcome, SupervisedWorkloadOutcome):
            snapshot = self._transition(
                snapshot,
                state,
                "failed",
                run_id=run_id,
                pass_number=pass_number,
                stage="invalid-outcome",
                failure_reason=("invalid_waiting_resolver_outcome" if state.state == "waiting_children"
                                else "invalid_executor_outcome"),
            )
            self._release(self._state(snapshot, state.workload_id), reason="workload_failed")
            return snapshot, False
        if outcome.status == "waiting_children":
            snapshot = self._transition(
                snapshot, state, "waiting_children", run_id=run_id,
                pass_number=pass_number, stage="waiting-children",
                suspension_evidence_sha256=outcome.suspension_evidence_sha256,
            )
            self._settle_waiting_lease(snapshot, self._state(snapshot, state.workload_id))
            return snapshot, False
        if outcome.status == "failed":
            snapshot = self._transition(
                snapshot,
                state,
                "failed",
                run_id=run_id,
                pass_number=pass_number,
                stage="reported-failed",
                failure_reason=outcome.failure_reason,
            )
            self._release(self._state(snapshot, state.workload_id), reason="workload_failed")
            return snapshot, False
        expected_checks = set(context.workload.acceptance_check_ids)
        evidence = {item.check_id: item for item in outcome.acceptance_evidence}
        if set(evidence) != expected_checks:
            snapshot = self._transition(
                snapshot,
                state,
                "failed",
                run_id=run_id,
                pass_number=pass_number,
                stage="evidence-mismatch",
                failure_reason="acceptance_evidence_mismatch",
            )
            self._release(self._state(snapshot, state.workload_id), reason="workload_failed")
            return snapshot, False

        snapshot = self._transition(
            snapshot,
            state,
            "verifying",
            run_id=run_id,
            pass_number=pass_number,
            stage="verifying",
        )
        for item in outcome.acceptance_evidence:
            result = OperationAcceptanceResult(
                DURABLE_OPERATION_GRAPH_SCHEMA_VERSION,
                item.check_id,
                item.status,
                item.evidence_sha256,
                self.clock_ns(),
            )
            snapshot = self.operation_graph.record_acceptance(
                state.workload_id,
                result,
                expected_operation_revision=snapshot.revision,
                command_id=_command_id(
                    run_id,
                    snapshot.revision,
                    pass_number,
                    state.workload_id,
                    state.attempt,
                    "acceptance",
                    item.check_id,
                ),
            ).snapshot
        state = self._state(snapshot, state.workload_id)
        snapshot = self._transition(
            snapshot,
            state,
            "reviewing",
            run_id=run_id,
            pass_number=pass_number,
            stage="reviewing",
        )
        state = self._state(snapshot, state.workload_id)
        failed = any(item.status != "passed" for item in outcome.acceptance_evidence)
        snapshot = self._transition(
            snapshot,
            state,
            "failed" if failed else "completed",
            run_id=run_id,
            pass_number=pass_number,
            stage="terminal",
            failure_reason="acceptance_failed" if failed else None,
        )
        self._release(
            self._state(snapshot, state.workload_id),
            reason="workload_failed" if failed else "workload_completed",
        )
        return snapshot, not failed

    def run(
        self,
        *,
        run_id: str,
        max_passes: int = MAX_RECURSIVE_SUPERVISOR_PASSES,
        max_workers: int = MAX_RECURSIVE_SUPERVISOR_WORKERS,
        max_admissions_per_pass: int = MAX_RECURSIVE_SUPERVISOR_WORKERS,
        cancellation: CancellationSignal | None = None,
        end_cause: str | None = None,
        owner_admission: Callable[[], AbstractContextManager] | None = None,
    ) -> RecursiveOperationSupervisorResult:
        """Own execution separately from the short H3 mutation stream lease. `end_cause` (STEP1-D, F8): who cancelled
        the operation when the caller knows it and this run's own signal does not (a workflow's cancel-run): a plain
        logging value for the end row, one of model_cancellation.CANCEL_CAUSES; it changes nothing else.

        `owner_admission` (Wave 19): a reservation entered here, before the lease (a refusal raises at once), and
        handed to the owner thread, which releases it only after its final durable writes and cleanup, also when this
        call has already returned "draining"."""
        run_id = _identifier(run_id, "run_id")
        execution_id = "recursive-supervisor-" + hashlib.sha256(
            self.operation_graph.stream_id.encode("utf-8")
        ).hexdigest()
        admission = ExitStack()
        if owner_admission is not None:
            admission.enter_context(owner_admission())
        try:
            lease = self.operation_graph.event_store.acquire_execution_lease(execution_id)
        except HarnessExecutionLeaseUnavailable:
            admission.close()
            self._emit(
                event_type="harness.supervisor.busy", level="INFO",
                message="This operation already has an owned supervisor execution",
                outcome="busy", run_id=run_id,
            )
            return RecursiveOperationSupervisorResult(
                "busy", self._snapshot(), 0, (), (), (), (), (),
            )
        except BaseException:
            admission.close()
            raise
        # One coordinator retains H1 ownership until every executor has really
        # unwound. Returning to a cancelled caller never releases H1/H2 early.
        finished = threading.Event()
        real_event_wait = isinstance(finished, _REAL_THREADING_EVENT)
        wake = _REAL_THREADING_EVENT() if real_event_wait else None
        outcome: Future[RecursiveOperationSupervisorResult] = Future()
        self._drain_finished = finished

        def own_run():
            try:
                with admission, lease:
                    value = self._run_owned(
                        run_id=run_id, max_passes=max_passes, max_workers=max_workers,
                        max_admissions_per_pass=max_admissions_per_pass,
                        cancellation=cancellation, end_cause=end_cause,
                    )
                outcome.set_result(value)
            except BaseException as exc:
                outcome.set_exception(exc)
                self._emit(
                    event_type="harness.supervisor.owner_failed", level="ERROR",
                    message="Owned supervisor stopped with an error",
                    outcome="failed", run_id=run_id,
                    details={"error_type": type(exc).__name__},
                )
            finally:
                finished.set()
                if wake is not None:
                    wake.set()

        owner = threading.Thread(target=own_run, name="ar-supervisor-owner", daemon=False)
        try:
            snapshot, observed_head = self._snapshot_with_head()
            owner.start()
        except BaseException:
            lease.close()
            admission.close()
            finished.set()
            if wake is not None:
                wake.set()
            raise
        # W19.5 review P2-6: when cancellation supports .wait(timeout) and we are on real OS events, bridge it into
        # `wake` so an in-memory Stop wakes the observer immediately rather than waiting for the next 100 ms tick.
        stop_bridge = _REAL_THREADING_EVENT() if wake is not None else None
        cancel_wait = (
            getattr(cancellation, "wait", None)
            if real_event_wait and cancellation is not None
            else None
        )
        if wake is not None and stop_bridge is not None and callable(cancel_wait):
            def bridge_cancel():
                while not finished.is_set() and not stop_bridge.is_set():
                    try:
                        if cancel_wait(0.2):
                            wake.set()
                            return
                    except Exception:
                        return
            threading.Thread(
                target=bridge_cancel, name="ar-supervisor-cancel-wake", daemon=True
            ).start()

        def wait_next_observation(next_poll_at: float) -> bool:
            """Return True when the owner finished, False when it is time to inspect cancellation or the store."""
            if finished.is_set():
                return True
            if not real_event_wait or wake is None:
                return finished.wait(_OBSERVER_MIN_POLL_SECONDS)
            remaining = max(0.0, next_poll_at - time.monotonic())
            deadline_ns = cancellation_deadline_unix_ns(cancellation)
            if deadline_ns is not None:
                remaining = min(remaining, max(0.0, (deadline_ns - time.time_ns()) / 1_000_000_000))
            if cancellation is not None and not callable(cancel_wait):
                remaining = min(remaining, _OBSERVER_MIN_POLL_SECONDS)
            if remaining > 0.0:
                wake.wait(remaining)
                wake.clear()
            return finished.is_set()

        observation_failures = 0
        # Wave 19.5 & review P2-6: compare the lightweight stream-head descriptor before paging, wake immediately
        # on owner completion or waitable cancellation signals, and back off unchanged checks from 0.1 s to 1 s.
        poll_delay = _OBSERVER_MIN_POLL_SECONDS
        next_poll = time.monotonic() + poll_delay
        try:
            while not wait_next_observation(next_poll):
                try:
                    stop = self._stop_requested(cancellation)
                    if not stop and time.monotonic() < next_poll:
                        continue
                    previous = snapshot
                    if stop:
                        snapshot, observed_head = self._snapshot_with_head()
                        snapshot = self._cancel_owned(run_id)
                        cached_pos_fn = getattr(self.operation_graph, "cached_stream_position", None)
                        observed_head = cached_pos_fn() if callable(cached_pos_fn) else None
                    else:
                        snapshot, observed_head = self._observe_snapshot(snapshot, observed_head)
                    observation_failures = 0
                    # An unchanged authority returns its identical cached snapshot.
                    poll_delay = (_OBSERVER_MIN_POLL_SECONDS if stop or snapshot is not previous
                                  else min(_OBSERVER_MAX_POLL_SECONDS, poll_delay * 1.5))
                    next_poll = time.monotonic() + poll_delay
                except Exception as error:
                    # Observation cannot abandon the still-live owner. Retry short
                    # I/O/contention failures only; integrity failures drain at once.
                    observation_failures += 1
                    poll_delay = _OBSERVER_MIN_POLL_SECONDS
                    next_poll = time.monotonic()
                    transient = (is_sqlite_busy(error) or isinstance(error, (
                        OSError, HarnessExecutionLeaseUnavailable)))
                    if finished.is_set():
                        break
                    if transient and observation_failures < 3:
                        continue
                    pending = tuple(sorted(w.workload_id for w in snapshot.workloads
                                           if w.state not in _TERMINAL_WORKLOAD_STATES))
                    self._emit(
                        event_type="harness.supervisor.observation_failed", level="ERROR",
                        message="Observation unavailable; the live owner still settles its work",
                        outcome="draining", run_id=run_id,
                        details={"error_type": type(error).__name__,
                                 "observation_attempts": observation_failures},
                    )
                    return RecursiveOperationSupervisorResult(
                        "draining", snapshot, 0, (), (), pending, (), (),
                        blocked_reason="coordinator_observation_unavailable",
                    )
                if snapshot.status not in {"paused", "cancelled"}:
                    continue
                if finished.is_set():
                    break
                pending = tuple(sorted(w.workload_id for w in snapshot.workloads
                                       if w.state in _INDETERMINATE_WORKLOAD_STATES))
                self._emit(
                    event_type="harness.supervisor.draining", level="INFO",
                    message="Stop recorded; unfinished work still owns its resources",
                    outcome="draining", run_id=run_id,
                    details={"operation_status": snapshot.status,
                             "pending_workload_ids": list(pending)},
                )
                return RecursiveOperationSupervisorResult(
                    "draining", snapshot, 0, (), (), pending, (), (),
                )
        finally:
            if stop_bridge is not None:
                stop_bridge.set()
        return outcome.result()

    def _snapshot_overridden(self) -> bool:
        return (
            "_snapshot" in getattr(self, "__dict__", ())
            or type(self)._snapshot is not _DEFAULT_SUPERVISOR_SNAPSHOT
        )

    def _snapshot_with_head(
        self,
    ) -> tuple[DurableOperationGraphSnapshot, tuple[int, str | None] | None]:
        """Read the current snapshot paired with its own exact verified stream head."""
        if not self._snapshot_overridden():
            with_pos = getattr(self.operation_graph, "snapshot_with_stream_position", None)
            if callable(with_pos):
                snap, seq, head_hash = with_pos()
                if snap is None:
                    raise RecursiveOperationSupervisorError("operation graph does not exist")
                return snap, (int(seq), head_hash)
        snap = self._snapshot()
        cached_pos_fn = getattr(self.operation_graph, "cached_stream_position", None)
        head = cached_pos_fn() if callable(cached_pos_fn) else None
        return snap, head

    def _observe_snapshot(
        self,
        previous: DurableOperationGraphSnapshot,
        observed_head: tuple[int, str | None] | None,
    ) -> tuple[DurableOperationGraphSnapshot, tuple[int, str | None] | None]:
        """W19.5 review2 P2-6: compare the stream-head descriptor against the observer's OWN last verified head
        (never the shared authority cache head that the owner thread may have advanced) before paging."""
        if self._snapshot_overridden():
            return self._snapshot(), observed_head
        read_head_fn = getattr(self.operation_graph, "read_stream_head", None)
        if observed_head is not None and callable(read_head_fn):
            head = read_head_fn(expected_sequence=observed_head[0])
            if head == observed_head:
                return previous, observed_head
        return self._snapshot_with_head()

    def wait_for_drain(self, timeout: float | None = None) -> bool:
        """Wait for this supervisor's last owned run without releasing its leases."""
        return self._drain_finished.wait(timeout)

    @staticmethod
    def _stop_requested(cancellation: CancellationSignal | None) -> bool:
        deadline = cancellation_deadline_unix_ns(cancellation)
        return ((cancellation is not None and cancellation.is_set())
                or (deadline is not None and time.time_ns() >= deadline))

    def _cancel_owned(self, run_id: str) -> DurableOperationGraphSnapshot:
        with self._cancel_lock:
            for _ in range(3):
                snapshot = self._snapshot()
                if snapshot.status in {"completed", "failed", "cancelled"}:
                    return snapshot
                try:
                    return self.operation_graph.change_status(
                        "cancelled", expected_operation_revision=snapshot.revision,
                        observed_at_ns=max(self.clock_ns(), snapshot.updated_at_ns),
                        command_id=_command_id(run_id, snapshot.revision, "cancel-owned"),
                    ).snapshot
                except DurableOperationGraphConflict:
                    continue
            raise RecursiveOperationSupervisorError("cancellation conflicted with concurrent operation changes")

    def _run_owned(
        self,
        *,
        run_id: str,
        max_passes: int,
        max_workers: int,
        max_admissions_per_pass: int,
        cancellation: CancellationSignal | None,
        end_cause: str | None = None,
    ) -> RecursiveOperationSupervisorResult:
        """Run until terminal, visibly blocked, ambiguous, or at the pass bound."""

        run_id = _identifier(run_id, "run_id")
        max_passes = _bounded_int(
            max_passes, "max_passes", MAX_RECURSIVE_SUPERVISOR_PASSES
        )
        max_workers = _bounded_int(
            max_workers, "max_workers", MAX_RECURSIVE_SUPERVISOR_WORKERS
        )
        max_admissions_per_pass = _bounded_int(
            max_admissions_per_pass,
            "max_admissions_per_pass",
            MAX_RECURSIVE_SUPERVISOR_WORKERS,
        )
        snapshot = self._snapshot()
        planned_ids = {item.request.workload_id for item in snapshot.graph.items}
        if set(self.executors) != planned_ids:
            missing = sorted(planned_ids - set(self.executors))
            unexpected = sorted(set(self.executors) - planned_ids)
            raise ValueError(
                f"executors must exactly match operation workloads; "
                f"missing={missing}; unexpected={unexpected}"
            )

        executed: set[str] = set()
        backpressured: set[str] = set()
        backpressure_reasons: dict[str, str] = {}  # Slice 5 (b): each held workload's last reason, for the end row.
        # STEP1-G review H13: ready work the last admission did not evaluate: a blocked end with it has a cause of its
        # own (the stall), so it never passes on the failed steps' counts.
        unevaluated: set[str] = set()
        ready_since: dict[str, int] = {}  # First admission pass that named each workload, until it runs.
        admission_waits: dict[str, float] = {}
        cleanup_errors: set[str] = set()
        settled_leases: set[tuple[str, str, int]] = set()  # Wave 19: (lease, workload, token) confirmed released.
        in_flight: dict[Future[SupervisedWorkloadOutcome], tuple[SupervisedWorkloadContext, int]] = {}

        def execute_owned(context: SupervisedWorkloadContext) -> SupervisedWorkloadOutcome:
            # Model admission covers preparation as well as inference. Pin the
            # whole dispatch so expiry cannot free a stuck pre-provider thread.
            request = context.receipt.request
            if request.workload_kind not in {"model", "review"}:
                return self.executors[request.workload_id](context)
            activity_id = "recursive-dispatch-" + hashlib.sha256(
                request.to_json() + str(context.attempt).encode("ascii")
            ).hexdigest()
            self.resource_broker.bind_activity(
                context.receipt, activity_kind="provider_request", activity_id=activity_id,
                now_ns=self.clock_ns(), local_owner=True,
            )
            primary_error = None
            try:
                return self.executors[request.workload_id](context)
            except BaseException as error:
                primary_error = error
                raise
            finally:
                try:
                    _retry_resource_cleanup(self.resource_broker.confirm_activity_stopped,
                        lease_id=context.receipt.lease_id,
                        fencing_token=context.receipt.fencing_token,
                        owner_instance_id=request.owner_instance_id,
                        operation_id=context.operation_id,
                        activity_kind="provider_request", activity_id=activity_id,
                        now_ns=self.clock_ns(), reason="recursive_executor_returned",
                    )
                except Exception:
                    if primary_error is None:
                        raise
                    # _record_outcome still attempts fenced release; an active
                    # unconfirmed binding makes that fail and marks cleanup_failed.
                    # Keep the initiating cause without hiding the cleanup state.
                    primary_error.add_note("Recursive dispatch activity cleanup could not be confirmed")

        def settle(*, drain: bool = False) -> None:
            while in_flight:
                completed, _ = wait(in_flight, return_when=FIRST_COMPLETED)
                for future in completed:
                    context, dispatch_pass = in_flight.pop(future)
                    workload_id = context.workload.request.workload_id
                    executed.add(workload_id)
                    try:
                        outcome = future.result()
                    except BaseException as exc:
                        outcome = exc
                    try:
                        with self._cancel_lock:
                            self._record_outcome(
                                self._snapshot(), context, outcome,
                                run_id=run_id, pass_number=dispatch_pass,
                            )
                    except Exception:
                        cleanup_errors.add(workload_id)
                if not drain:
                    return
        self._emit(
            event_type="harness.supervisor.started",
            level="INFO",
            message="Bounded recursive operation supervision started",
            outcome="started",
            run_id=run_id,
            details={
                "max_passes": max_passes,
                "max_workers": max_workers,
                "max_admissions_per_pass": max_admissions_per_pass,
            },
        )

        def result(status: str, passes: int, *, blocked_reason: str | None = None) -> RecursiveOperationSupervisorResult:
            # Every submitted worker is joined and reconciled even on pause,
            # cancellation, a cleanup error, or the explicit admission bound.
            settle(drain=True)
            current = self._snapshot()
            if current.status == "cancelled":
                current = self._reconcile_cancel_requested(
                    current,
                    live_ids=set(),
                    cleanup_errors=cleanup_errors,
                    run_id=run_id,
                    pass_number=passes,
                )
            if cleanup_errors:
                status = "cleanup_failed"
            failed = tuple(
                sorted(
                    item.workload_id
                    for item in current.workloads
                    if item.state in ("failed", "cancelled")
                )
            )
            indeterminate = tuple(
                sorted(
                    item.workload_id
                    for item in current.workloads
                    if item.state in _INDETERMINATE_WORKLOAD_STATES
                    or (
                        item.state in _POST_EFFECT_WORKLOAD_STATES
                        and set(check.check_id for check in item.acceptance_results)
                        != set(self._planned(current, item.workload_id).acceptance_check_ids)
                    )
                )
            )
            if current.status == "cancelled" and not cleanup_errors:
                status = "indeterminate" if indeterminate else "cancelled"
            elif (
                status in ("blocked", "pass_limit")
                and current.status == "active"
                and any(item.state == "waiting_children" for item in current.workloads)
                and all(item.state in _TERMINAL_WORKLOAD_STATES | {"pending", "waiting_children"}
                        for item in current.workloads)
                and not self.operation_graph.ready_frontier(now_ns=self.clock_ns()).ready
            ):
                status = "waiting_children"
            end_details = {
                "passes": passes,
                "executed_workload_ids": sorted(executed),
                "failed_workload_ids": failed,
                "indeterminate_workload_ids": indeterminate,
                "backpressured_workload_ids": sorted(backpressured),
                "cleanup_error_workload_ids": sorted(cleanup_errors),
                "operation_status": current.status,
                "operation_revision": current.revision,
                **({"blocked_reason": blocked_reason} if blocked_reason else {}),
                **_failed_count(current),
                **_terminal_failure(status, blocked_reason, current, backpressure_reasons,
                                    _end_cause(status, cancellation, end_cause),
                                    _counted_steps(self.operation_graph.operation_id, current),
                                    stalled=bool(unevaluated)),
            }
            if self._emit(
                event_type="harness.supervisor.terminal",
                level="ERROR" if status in ("cleanup_failed", "indeterminate") else "INFO",
                message="Bounded recursive operation supervision stopped",
                outcome=status,
                run_id=run_id,
                details=end_details,
            ):
                _keep_end(self.operation_graph.operation_id, current, status, end_details)
            return RecursiveOperationSupervisorResult(
                status=status,
                snapshot=current,
                passes=passes,
                executed_workload_ids=tuple(sorted(executed)),
                failed_workload_ids=failed,
                indeterminate_workload_ids=indeterminate,
                backpressured_workload_ids=tuple(sorted(backpressured)),
                cleanup_error_workload_ids=tuple(sorted(cleanup_errors)),
                blocked_reason=blocked_reason,
            )

        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ar-supervisor") as pool:
            try:
                for pass_number in range(1, max_passes + 1):
                    snapshot = (self._cancel_owned(run_id) if self._stop_requested(cancellation)
                                else self._snapshot())
                    live_ids = {context.workload.request.workload_id for context, _ in in_flight.values()}
                    snapshot = self._reconcile_cancel_requested(
                        snapshot,
                        live_ids=live_ids,
                        cleanup_errors=cleanup_errors,
                        run_id=run_id,
                        pass_number=pass_number,
                    )
                    if cleanup_errors:
                        return result("cleanup_failed", pass_number - 1)
                    try:
                        self._reconcile_terminal_leases(snapshot, settled_leases)
                    except Exception:
                        cleanup_errors.update(
                            item.workload_id
                            for item in snapshot.workloads
                            if item.state in _TERMINAL_WORKLOAD_STATES
                            and item.lease_id is not None
                        )
                        return result("cleanup_failed", pass_number - 1)
                    if snapshot.status in ("completed", "failed", "cancelled"):
                        return result(snapshot.status, pass_number - 1)
                    if snapshot.status == "paused":
                        return result("paused", pass_number - 1)
                    # The optional resolver is read-only reconciliation of a
                    # typed completed host receipt, never another executor call.
                    # This H1 owner and the original exact H2 fence remain required.
                    if self.completed_resolver is not None:
                        for state in tuple(snapshot.workloads):
                            if state.state != "running" or state.workload_id in live_ids:
                                continue
                            try:
                                view = self.resource_broker.lease_view(state.lease_id)
                                planned = self._planned(snapshot, state.workload_id)
                                if (view.receipt.fencing_token != state.fencing_token
                                        or view.receipt.request != planned.request):
                                    raise RecursiveOperationSupervisorError("completed host receipt fence differs")
                                context = SupervisedWorkloadContext(snapshot.operation_id, planned,
                                    state.attempt, view.receipt, snapshot.steering)
                                recovered = self.completed_resolver(context)
                                snapshot = self._snapshot()
                                if snapshot.status != "active":
                                    break
                                if recovered is not None:
                                    snapshot, _ = self._record_outcome(snapshot, context, recovered,
                                        run_id=run_id, pass_number=pass_number)
                                    executed.add(state.workload_id)
                            except Exception:
                                cleanup_errors.add(state.workload_id)
                                return result("cleanup_failed", pass_number)
                    # Source319a (baby step 5, build 2b): a step found running with nobody running it, whose
                    # own-tools job AR's record shows closed as interrupted by a restart, is no longer unknown: the
                    # job is gone and its work is kept. The resolver only asks: it answers None, or that known
                    # failure code with the call that writes the attempt's missing end record. The order is fixed:
                    # the question (nothing written), then the dead process's hold on capacity proven gone (the same
                    # proof a cancelled step needs), then the end record, then the step fails like any other. A
                    # step that stays running never has a record saying it failed.
                    if self.interrupted_resolver is not None:
                        for state in tuple(snapshot.workloads):
                            if state.state != "running" or state.workload_id in live_ids:
                                continue
                            try:
                                view = self.resource_broker.lease_view(state.lease_id)
                                planned = self._planned(snapshot, state.workload_id)
                                if (view.receipt.fencing_token != state.fencing_token
                                        or view.receipt.request != planned.request):
                                    raise RecursiveOperationSupervisorError("interrupted step lease fence differs")
                                context = SupervisedWorkloadContext(snapshot.operation_id, planned,
                                    state.attempt, view.receipt, snapshot.steering)
                                answer = self.interrupted_resolver(context)
                                snapshot = self._snapshot()
                                if snapshot.status != "active":
                                    break
                                if answer is None:
                                    continue
                                code, record = answer if type(answer) is tuple and len(answer) == 2 else (None, None)
                                # Source331a: or the refusal the attempt's own record proves (a route code, nothing
                                # sent; cli_job_fabric.refused_attempt), with a record call that writes nothing.
                                refused = (isinstance(code, BaseException)
                                           and getattr(code, "code", None) in RECOVERABLE_ROUTE_CODES)
                                if (not refused and (type(code) is not str or code not in PROVIDER_FAILURE_CODES)
                                        or not callable(record)):
                                    raise RecursiveOperationSupervisorError("interrupted step code is not a known one")
                                if view.status not in ("released", "expired", "revoked"):
                                    self.resource_broker.recover_stopped_local_requests(
                                        view.receipt, now_ns=self.clock_ns())
                                    view = self.resource_broker.lease_view(state.lease_id)
                                    if view.status not in ("released", "expired", "revoked"):
                                        continue  # Something of the old process may still run: it stays unknown.
                                if record() is not True:
                                    continue  # The end record could not be written: it stays unknown, nothing said.
                                if refused:
                                    # Exactly the failed step the refusal made before the restart: the reason and stage
                                    # its run gives it (the executor raised the refusal), so recovery plans it as it
                                    # would have with no restart. No new retry number.
                                    snapshot = self._transition(
                                        snapshot, self._state(snapshot, state.workload_id), "failed", run_id=run_id,
                                        pass_number=pass_number, stage="executor-failed",
                                        failure_reason=("executor_error:" + self._failure_cause(
                                            code, run_id=run_id, workload_id=state.workload_id))[:512],
                                    )
                                    step_row = {"event_type": "harness.supervisor.refused_step.failed",
                                                "outcome": "failed",
                                                "details": {"workload_id": state.workload_id,
                                                            "attempt": state.attempt, "code": code.code,
                                                            "lease_status": view.status}}
                                    if self._emit(level="INFO", message="A step refused at its start before a "
                                                  "restart was recorded as that failed step", run_id=run_id,
                                                  **step_row):
                                        _keep_step_row(self.operation_graph.operation_id, snapshot,
                                                       state.workload_id, step_row)
                                    continue
                                snapshot = self._transition(
                                    snapshot, self._state(snapshot, state.workload_id), "failed", run_id=run_id,
                                    pass_number=pass_number, stage="interrupted-job",
                                    failure_reason=f"executor_error:{code}",
                                )
                                step_row = {"event_type": "harness.supervisor.interrupted_step.failed",
                                            "outcome": "failed",
                                            "details": {"workload_id": state.workload_id, "attempt": state.attempt,
                                                        "code": code, "lease_status": view.status}}
                                if self._emit(level="INFO", message="A step whose own-tools job a restart ended was "
                                              "recorded as failed", run_id=run_id, **step_row):
                                    _keep_step_row(self.operation_graph.operation_id, snapshot, state.workload_id,
                                                   step_row)
                            except Exception:
                                cleanup_errors.add(state.workload_id)
                                return result("cleanup_failed", pass_number)
                    # Only this H1 owner may recover an executor that prepared a
                    # validated child wait before dying ahead of its H3 commit.
                    # No proof leaves the original running-indeterminate fence.
                    if self.suspension_resolver is not None:
                        for state in tuple(snapshot.workloads):
                            if state.state != "running" or state.workload_id in live_ids:
                                continue
                            try:
                                evidence = self.suspension_resolver(state)
                                snapshot = self._snapshot()
                                if snapshot.status != "active":
                                    break
                                state = self._state(snapshot, state.workload_id)
                                if evidence is not None:
                                    snapshot = self._transition(
                                        snapshot, state, "waiting_children", run_id=run_id,
                                        pass_number=pass_number, stage="recover-prepared-wait",
                                        suspension_evidence_sha256=evidence,
                                    )
                            except Exception:
                                cleanup_errors.add(state.workload_id)
                                return result("cleanup_failed", pass_number)
                    if snapshot.status != "active":
                        return result(snapshot.status, pass_number)
                    for state in tuple(snapshot.workloads):
                        if state.state != "waiting_children" or state.workload_id in live_ids:
                            continue
                        try:
                            snapshot = self._resolve_waiting(
                                snapshot, state, run_id=run_id, pass_number=pass_number,
                            )
                            if snapshot.status != "active":
                                break
                        except Exception:
                            cleanup_errors.add(state.workload_id)
                            return result("cleanup_failed", pass_number)
                    if snapshot.status != "active":
                        return result(snapshot.status, pass_number)
                    # A complete post-effect evidence set is safe to resume. No executor
                    # or external effect is repeated during this recovery path.
                    for state in tuple(snapshot.workloads):
                        if state.workload_id in live_ids:
                            continue
                        if state.state not in _POST_EFFECT_WORKLOAD_STATES:
                            continue
                        try:
                            snapshot, resumed = self._finish_from_evidence(
                                snapshot,
                                self._state(snapshot, state.workload_id),
                                run_id=run_id,
                                pass_number=pass_number,
                            )
                        except Exception:
                            cleanup_errors.add(state.workload_id)
                            return result("cleanup_failed", pass_number)
                        if resumed:
                            executed.add(state.workload_id)

                    snapshot = self._snapshot()
                    if any(
                        item.state in _INDETERMINATE_WORKLOAD_STATES
                        or (
                            item.state in _POST_EFFECT_WORKLOAD_STATES
                            and set(check.check_id for check in item.acceptance_results)
                            != set(self._planned(snapshot, item.workload_id).acceptance_check_ids)
                        )
                        for item in snapshot.workloads
                        if item.workload_id not in live_ids
                    ):
                        for state in snapshot.workloads:
                            if state.workload_id in live_ids or state.state not in _INDETERMINATE_WORKLOAD_STATES:
                                continue
                            if state.lease_id is None:
                                continue
                            try:
                                view = self.resource_broker.lease_view(state.lease_id)
                                if (view.receipt.fencing_token != state.fencing_token
                                        or view.receipt.request.operation_id != snapshot.operation_id
                                        or view.receipt.request.workload_id != state.workload_id
                                        or view.receipt.request.owner_instance_id != state.owner_capsule_id):
                                    raise RecursiveOperationSupervisorError("interrupted workload lease identity mismatch")
                                self.resource_broker.recover_stopped_local_requests(
                                    view.receipt, now_ns=self.clock_ns(),
                                )
                            except Exception:
                                cleanup_errors.add(state.workload_id)
                                return result("cleanup_failed", pass_number)
                        return result("indeterminate", pass_number)

                    propagated = self.operation_graph.propagate_dependency_failures(
                        expected_operation_revision=snapshot.revision,
                        observed_at_ns=self.clock_ns(),
                        command_id=_command_id(run_id, snapshot.revision, pass_number, "dependencies"),
                    )
                    if propagated is not None:
                        snapshot = propagated.snapshot

                    states = {item.state for item in snapshot.workloads}
                    if states == {"completed"}:
                        reason = self.completion_guard(snapshot) if self.completion_guard else None
                        if reason is not None:
                            return result("blocked", pass_number,
                                          blocked_reason=_identifier(reason, "blocked_reason"))
                        try:
                            snapshot = self.operation_graph.change_status(
                                "completed",
                                expected_operation_revision=snapshot.revision,
                                observed_at_ns=self.clock_ns(),
                                command_id=_command_id(run_id, snapshot.revision, pass_number, "operation-completed"),
                            ).snapshot
                        except DurableOperationGraphConflict:
                            # A steer/pause/cancel can win between the guard and
                            # commit. Recheck that new revision; never certify the
                            # old snapshot or replay any completed workload.
                            if self._snapshot().revision == snapshot.revision:
                                raise
                            continue
                        return result("completed", pass_number)
                    if states.issubset(_TERMINAL_WORKLOAD_STATES):
                        terminal_status = "failed" if "failed" in states else "cancelled"
                        try:
                            self.operation_graph.change_status(
                                terminal_status,
                                expected_operation_revision=snapshot.revision,
                                observed_at_ns=self.clock_ns(),
                                command_id=_command_id(run_id, snapshot.revision, pass_number, "operation",
                                                       terminal_status),
                            )
                        except DurableOperationGraphConflict:
                            # S1-P2-2: as for completion above, a concurrent pause/steer can win this write.
                            # Recheck that new revision instead of failing the whole supervisor pass.
                            if self._snapshot().revision == snapshot.revision:
                                raise
                            continue
                        return result(terminal_status, pass_number)

                    in_flight_capsules = {
                        context.workload.request.owner_instance_id
                        for context, _ in in_flight.values()
                    }
                    admitted_states = [
                        item for item in snapshot.workloads if item.state == "admitted"
                    ]
                    dispatchable_admitted = [
                        item
                        for item in admitted_states
                        if not self.serialize_same_owner_capsules
                        or item.owner_capsule_id not in in_flight_capsules
                    ]
                    available_workers = max_workers - len(in_flight)
                    if not dispatchable_admitted and available_workers > 0:
                        admit_kwargs: dict[str, object] = {
                            "expected_operation_revision": snapshot.revision,
                            "now_ns": self.clock_ns(),
                            "command_id": _command_id(run_id, snapshot.revision, pass_number, "admit"),
                            "max_admissions": min(max_admissions_per_pass, available_workers),
                        }
                        if self.serialize_same_owner_capsules:
                            admit_kwargs["serialize_owners"] = True
                        admitted = self.operation_graph.admit_ready(**admit_kwargs)
                        snapshot = admitted.snapshot
                        backpressured.update(
                            workload_id for workload_id, _reason in admitted.admission.backpressured
                        )
                        backpressure_reasons.update(admitted.admission.backpressured)
                        unevaluated = set(admitted.admission.unevaluated_ready_workload_ids)
                        seen_at = self.clock_ns()
                        for workload_id in (
                                *(receipt.request.workload_id for receipt in admitted.admission.admitted),
                                *(workload_id for workload_id, _reason in admitted.admission.backpressured),
                                *admitted.admission.unevaluated_ready_workload_ids):
                            ready_since.setdefault(workload_id, seen_at)
                        admitted_states = [
                            item for item in snapshot.workloads if item.state == "admitted"
                        ]
                        dispatchable_admitted = [
                            item
                            for item in admitted_states
                            if not self.serialize_same_owner_capsules
                            or item.owner_capsule_id not in in_flight_capsules
                        ]
                        if not dispatchable_admitted and not in_flight:
                            waiting = any(item.state == "waiting_children" for item in snapshot.workloads)
                            runnable = bool(admitted.admission.backpressured or admitted.admission.unevaluated_ready_workload_ids)
                            return result("waiting_children" if waiting and not runnable else "blocked", pass_number)

                    selected_states: list[DurableWorkloadState] = []
                    claimed_dispatch_capsules = set(in_flight_capsules)
                    for state in sorted(dispatchable_admitted, key=lambda item: item.workload_id):
                        if len(selected_states) >= available_workers:
                            break
                        if self.serialize_same_owner_capsules:
                            if state.owner_capsule_id in claimed_dispatch_capsules:
                                continue
                            claimed_dispatch_capsules.add(state.owner_capsule_id)
                        selected_states.append(state)
                    admitted_states = selected_states
                    for state in admitted_states:
                        try:
                            receipt = self._receipt(state)
                        except Exception:
                            cleanup_errors.add(state.workload_id)
                            return result("cleanup_failed", pass_number)
                        try:
                            snapshot = self._transition(
                                snapshot,
                                self._state(snapshot, state.workload_id),
                                "running",
                                run_id=run_id,
                                pass_number=pass_number,
                                stage="running",
                            )
                        except DurableOperationGraphConflict:
                            if self._snapshot().revision == snapshot.revision:
                                raise
                            break
                        started_at = self.clock_ns()
                        admission_waits[state.workload_id] = round(
                            max(0, started_at - ready_since.pop(state.workload_id, started_at)) / 1e9, 3)
                        context = SupervisedWorkloadContext(
                            operation_id=snapshot.operation_id,
                            workload=self._planned(snapshot, state.workload_id),
                            attempt=state.attempt,
                            receipt=receipt,
                            steering=snapshot.steering,
                        )
                        future = pool.submit(_with_admission_wait(
                            execute_owned, admission_waits.pop(context.workload.request.workload_id, None)), context)
                        in_flight[future] = (context, pass_number)
                    # Publish and release each completed workload immediately. The next
                    # pass can dispatch its dependents while unrelated workers continue.
                    settle()
                    if cleanup_errors:
                        return result("cleanup_failed", pass_number)

                return result("pass_limit", max_passes)
            finally:
                settle(drain=True)



_DEFAULT_SUPERVISOR_SNAPSHOT = RecursiveOperationSupervisor._snapshot


__all__ = [
    "MAX_RECURSIVE_SUPERVISOR_PASSES",
    "MAX_RECURSIVE_SUPERVISOR_WORKERS",
    "RECURSIVE_SUPERVISOR_STATUSES",
    "RecursiveOperationSupervisor",
    "RecursiveOperationSupervisorError",
    "RecursiveOperationSupervisorResult",
    "SupervisedAcceptanceEvidence",
    "SupervisedWorkloadContext",
    "SupervisedWorkloadOutcome",
    "WorkloadExecutor",
    "WaitingWorkloadResolver",
    "WorkloadSuspensionResolver",
]
