"""Bounded, service-owned execution of durable workflow run requests."""
from __future__ import annotations

from collections import deque
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import uuid

from .distro_containment import DistroShutdownIncomplete
from .global_resource_contracts import GlobalResourceRequest
from .harness_artifacts import ImmutableHarnessArtifact
from .harness_event_store import (
    HarnessEventSpec,
    HarnessExecutionLeaseUnavailable,
    is_sqlite_busy,
    operation_stream_id,
)
from .global_resource_broker import GlobalResourceLeaseRejected
from .log_failure_note import note_failure
from .orchestration_workflow import OrchestrationWorkflowController, _bounded_id
from .workflow_completion_delivery import (
    WorkflowCompletionDelivery,
    WorkflowScanStopped,
    read_stream_until_stopped,
)
from .workflow_completion_notice import WorkflowCompletionNotice
from .nested_workflow import NestedWorkflows
from .resource_contracts import AdmissionClass, ResourceVector
from .resource_governed_execution import (
    GlobalResourceAdmissionDenied,
    GlobalResourceLeaseGuard,
    _retry_resource_cleanup,
)

_TERMINAL = frozenset({"accepted", "blocked", "cancelled"})
_PENDING_SCAN_LIMIT = 32
_COORDINATOR_RETRY_DELAY_NS = 250_000_000
_PRUNED_LEASE_CHUNK = 500  # Leases per batched global_resource_events lookup.
_EXIT_READ_ATTEMPTS = 3  # S1-P2-1: reads of an exited job's journal tried while the store is busy.
_MESSAGE_TRIGGER_POLL_NS = 1_000_000_000
# Workflow shutdown budget, inside the distro's 30 s total. In-flight parent
# completion deliveries drain in parallel with the dispatcher/job joins.
WORKFLOW_SHUTDOWN_TIMEOUT_SECONDS = 18
# A step waiting for resources wakes on a broker release; these remain the
# fallback for releases made by another process or broker object.
_RESOURCE_WAIT_DELAYS = (2, 4, 8, 15)
_RELEASE_WAIT_SLICE_SECONDS = 0.25
_DRAIN_TIMEOUT_SECONDS = 30
_SETTLE_WAITS = (.05, .1, .25, .5, 1)  # Source310b: between re-reads of a lease that is still being released.
# Source311a (road line 2): the dispatcher passes its loop at least every 5 seconds. A pass that comes this much
# later than the one before means the machine was asleep (or frozen) in between; that time is not charged.
SLEEP_GAP_SECONDS = 60
_RESOURCES = ResourceVector(25, 8388608, 0, 0, 0, {})
_NATIVE_TERMINAL = frozenset({"completed", "failed", "cancelled"})
# The broker's lease id: resource-lease-<fencing token, 16 hex>-<request digest prefix>.
_LEASE_ID = re.compile(r"resource-lease-([0-9a-f]{16})-[0-9a-f]{16}")
# Wave 7: a scanned workflow whose eligibility check fails waits this long (by attempt) before the scan checks it
# again with the same saved head. A new head, or fresh work for it, checks at once.
_SCAN_RETRY_SECONDS = (60, 300, 900, 3600)
_HINT_LIMIT = 4096
# Startup recovery: the newest workflows are read first (the creation-time index, at most this many pages). Where
# older ones remain, their scan then waits a short grace and takes its first full pass more slowly, so a large cold
# store stays free for the UI's first reads.
_NEWEST_SCAN_PAGES = 4
_STARTUP_GRACE_SECONDS = 5.0
_BACKLOG_PAGE_SECONDS = 0.5


def _native_cancel_pending(public):
    rounds = public["rounds"]
    return (public["desired_control"] == "cancelled" and bool(rounds)
            and rounds[-1]["operation_status"] not in {None, "completed", "failed", "cancelled"})


def _lease_settling(state, public):
    """Source310b: a workflow that is stopping or finished reads `cleanup_required`. A step's lease is released just
    after the step is saved as finished, so one such reading may be that instant and not a stuck lease."""
    return (public["resource_status"] == "cleanup_required"
            and (state["status"] in _TERMINAL or state["desired_control"] == "cancelled"))


def _terminal_draining(state, public):
    # "draining" or "busy" means the exact terminal operation still has an owner.
    # Failed, unknown or mismatched resource receipts must not receive a grace.
    rounds = public["rounds"]
    return (state["status"] in _TERMINAL
            and not _native_cancel_pending(public)
            and public["resource_status"] == "active"
            and bool(rounds) and rounds[-1].get("supervisor_status") in {"draining", "busy"})


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")


def _timeout(value):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0):
        raise ValueError("timeout_seconds must be finite and nonnegative")
    return min(value, 30)


def _scan_diagnostic(error, phase, decision):
    # Only native integers and known primary symbols survive; never error text,
    # SQL, paths or caller-supplied sqlite_errorname.
    code = getattr(error, "sqlite_errorcode", None)
    if not (isinstance(error, sqlite3.Error) and type(code) is int
            and 0 <= code <= 0x7fffffff):
        code = None
    primary = None if code is None else code & 0xff
    names = ("OK ERROR INTERNAL PERM ABORT BUSY LOCKED NOMEM READONLY INTERRUPT "
             "IOERR CORRUPT NOTFOUND FULL CANTOPEN PROTOCOL EMPTY SCHEMA TOOBIG "
             "CONSTRAINT MISMATCH MISUSE NOLFS AUTH FORMAT RANGE NOTADB").split()
    symbol = "SQLITE_" + names[primary] if primary is not None and primary < len(names) else "unknown"
    return dict(scan_phase=phase, scan_decision=decision,
                sqlite_error_code=code, sqlite_primary_code=primary,
                sqlite_primary_name=symbol)


class WorkflowRuntimeCleanupRequired(RuntimeError):
    """Owned execution could not establish resource cleanup."""


class WorkflowRuntimeIndeterminate(RuntimeError):
    """An indeterminate execution result must not be replayed automatically."""


MAX_ACTIVE_WORKFLOWS = 8  # The runtime's own bound on workflows at once (BoundedWorkflowRuntime checks it).
MAX_ACTIVE_WORKFLOWS_ENV = "AR_MAX_ACTIVE_WORKFLOWS"
DEFAULT_ACTIVE_WORKFLOWS = 2  # Without a resource configuration (H2 off).
HOLD_FALLBACK_SECONDS = 120.0  # A held dispatcher scans history after serving(), or this long after start().
CHAT_YIELD_SECONDS = 60.0  # The first historical scan waits at most this long per page for a foreground chat.


def _active_workflow_override() -> int | None:
    raw = os.environ.get(MAX_ACTIVE_WORKFLOWS_ENV, "").strip()
    if not raw:
        return None
    try:
        parsed = int(raw, 10)
    except ValueError:
        return None
    return min(MAX_ACTIVE_WORKFLOWS, max(1, parsed))


def workflow_max_active(configuration):
    """Workflows at once from the resource budget AR started with, the way native_build_jobs sizes builds.

    Only a queue cap: the broker admits every step's worker lease against the real budget. One workflow at its
    default width runs DEFAULT_MAX_WORKERS worker phases; as many such workflows as fit in the batch room (the
    budget's total less its chat and recovery reserves) by CPU, RAM and processes, never fewer than today's 2 and at
    most the runtime's bound. No configuration: today's 2. An explicit AR_MAX_ACTIVE_WORKFLOWS integer override
    (clamped 1..MAX_ACTIVE_WORKFLOWS) takes precedence when set."""
    override = _active_workflow_override()
    if override is not None:
        return override
    if configuration is None:
        return DEFAULT_ACTIVE_WORKFLOWS
    from .orchestration_workflow_plan import DEFAULT_MAX_WORKERS
    budget, worker = configuration.budget, configuration.phase_resources["worker"]

    def fits(field):
        room = max(0, getattr(budget.total, field) - getattr(budget.interactive_reserve, field)
                   - getattr(budget.recovery_reserve, field))
        need = getattr(worker, field) * DEFAULT_MAX_WORKERS
        return room // need if need > 0 else MAX_ACTIVE_WORKFLOWS

    derived = min(fits("cpu_millicores"), fits("ram_bytes"), fits("process_slots"))
    return min(MAX_ACTIVE_WORKFLOWS, max(DEFAULT_ACTIVE_WORKFLOWS, derived))


@dataclass
class _Job:
    wake: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    directory_head: tuple | None = None  # The scanned head it was launched at; None for fresh work.
    owner_capsule_id: str | None = None
    lease_rejected: bool = False  # Its own thread ended on GlobalResourceLeaseRejected.
    lease_unavailable: bool = False  # Its own thread ended on HarnessExecutionLeaseUnavailable.
    recheck_on_exit: bool = False  # Fresh intent can arrive after the driver's last read.
    finished: threading.Event = field(default_factory=threading.Event)  # Set at worker exit before waking dispatcher.


class BoundedWorkflowRuntime:
    def __init__(self, controller: OrchestrationWorkflowController, *,
                 max_active=DEFAULT_ACTIVE_WORKFLOWS, operation_log=None, continuation_limits=None):
        if not isinstance(controller, OrchestrationWorkflowController):
            raise TypeError("controller must be an OrchestrationWorkflowController")
        if type(max_active) is not int or not 1 <= max_active <= MAX_ACTIVE_WORKFLOWS:
            raise ValueError(f"max_active must be an integer from 1 through {MAX_ACTIVE_WORKFLOWS}")
        self.controller = controller
        self.store = controller.fabric.event_store
        self.broker = controller.fabric.resource_broker
        self.max_active = max_active
        self.operation_log = operation_log
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._held = False
        self._serving = threading.Event()
        self._serving.set()
        self._fallback_seconds = HOLD_FALLBACK_SECONDS
        self.chat_yield_seconds = CHAT_YIELD_SECONDS
        self._dispatcher = None
        self._jobs = {}
        self._pending = {}
        # Fresh requests waiting on a start condition, keyed by their next wall-clock check.
        self._deferred = {}
        # Bounded scan hints only. Every actual action still verifies H1/H2.
        self._hint_lock = threading.Lock()
        self._directory_memo = {}
        self._settled = {}
        # Wave 7: workflow_id -> (directory head, attempts, monotonic retry time) after a failed scan check.
        self._scan_retry = {}
        self._failures = deque(maxlen=16)
        self._cleanup_required = False
        self._global_cleanup_halt = False
        self._cleanup_workflows = set()
        self._recovering = False
        # Wave 22: bounded workflow->owner cache and LRU fairness sequence for per-owner scheduling.
        self._workflow_owners = {}
        self._owner_dispatch_seq = {}
        self._dispatch_counter = 0
        # S1-P2-1: the dispatcher stopped itself on an error (not a stop() and not a latched cleanup), so start() may
        # restart it once every runtime thread has exited.
        self._dispatcher_halted = False
        self._last_pass_ns = None  # Source311a: the wall-clock time of the dispatcher's last pass.
        self._state = "new"
        self.delivery = WorkflowCompletionDelivery(self, limits=continuation_limits)
        self.controller.delivery_journal = self.delivery.journal
        self.nested = NestedWorkflows(self)
        self.controller.fabric._nested_workflows = self.nested
        from .workflow_repetitions import WorkflowRepetitions
        self.repetitions = WorkflowRepetitions(self)
        self.controller.fabric._workflow_repetitions = self.repetitions

    def _threads_locked(self):
        threads = [job.thread for job in self._jobs.values()
                   if job.thread is not None]
        if self._dispatcher is not None:
            threads.append(self._dispatcher)
        return threads

    def hold(self, fallback_seconds=HOLD_FALLBACK_SECONDS, *, post_serve_delay=0.0):
        """Before start(): the historical scan waits for serving(), or `fallback_seconds`. Workflows submitted
        meanwhile still launch at once."""
        self._held = True
        self._fallback_seconds = float(fallback_seconds)
        self._post_serve_delay = max(0.0, float(post_serve_delay))
        self._serving.clear()

    def serving(self):
        """AR's listener serves now; the historical scan may begin."""
        self._serving.set()
        self._wake.set()

    def _chat_active(self):
        active = getattr(self.controller.fabric, "has_active_chat", None)
        return bool(active()) if callable(active) else False

    def _await_serving(self):
        deadline = time.monotonic() + self._fallback_seconds
        while True:
            self._wake.clear()
            if self._serving.is_set() or self._stop.is_set():
                break
            self._launch_pending()  # Newly submitted workflows do not wait for the hold.
            left = deadline - time.monotonic()
            if left <= 0:
                break
            self._wake.wait(self._dispatch_delay(min(left, 1.0)))
        self._serving.set()
        post_delay = getattr(self, "_post_serve_delay", 0.0)
        if post_delay > 0.0 and not self._stop.is_set():
            # Quiet settle so initial foreground chat reads get uncontested SQLite I/O; fresh work still launches.
            settle_deadline = time.monotonic() + post_delay
            while not self._stop.is_set():
                self._wake.clear()
                self._launch_pending()
                left = settle_deadline - time.monotonic()
                if left <= 0:
                    break
                self._wake.wait(self._dispatch_delay(min(left, 1.0)))

    def _halt_locked(self):
        self._state = "stopping"
        self._stop.set()
        self._serving.set()
        self._wake.set()
        for job in self._jobs.values():
            job.wake.set()

    def _halt(self, *, dispatcher_failed=False):
        with self._lock:
            # S1-P2-1: only the dispatcher's own error, with no earlier stop or worker halt, may restart.
            # A worker halt can leave ownership unproven, so it keeps the runtime stopped until a restart.
            self._dispatcher_halted = dispatcher_failed and (self._state == "running" or self._dispatcher_halted)
            self._halt_locked()

    def _restartable_halt_locked(self):
        """S1-P2-1: a dispatcher that halted itself, with no cleanup latched and no runtime thread left."""
        return (self._state == "stopping" and self._dispatcher_halted and not self._cleanup_required
                and not self._recovering and not any(thread.is_alive() for thread in self._threads_locked()))

    def restart_if_halted(self):
        """S1-P2-1: restart a dispatcher that halted itself instead of refusing work until the process restarts.
        Returns whether a restart happened. A stop(), a running cleanup check or a latched cleanup is left alone."""
        with self._lock:
            # The check and the restart share one lock hold, so an overlapping stop() is never undone.
            if not self._restartable_halt_locked():
                return False
            self._start_dispatcher_locked()
        try:
            self.delivery.start()
        except Exception:
            self.stop()
            raise
        return True

    def _record_failure(self, workflow_id, error_type, *, cleanup=False, scan_diagnostic=None):
        error_type = error_type[:128]
        with self._lock:
            self._failures.append(error_type)
            if cleanup:
                self._cleanup_required = True
                self._cleanup_workflows.add(workflow_id)
                if workflow_id is None:
                    # Unattributed runtime-wide cleanup still halts the dispatcher.
                    self._global_cleanup_halt = True
                    self._halt_locked()
                else:
                    # Wave 22: quarantine only the affected workflow so unrelated orchestrators continue.
                    self._pending.pop(workflow_id, None)
                    self._deferred.pop(workflow_id, None)
        if self.operation_log is not None:
            try:
                self.operation_log.emit(
                    level="ERROR",
                    event_type="orchestrator.workflow.runtime_failed",
                    component="orchestrator.workflow",
                    message="Workflow execution needs attention",
                    details={
                        "error_type": error_type,
                        **({"quarantined": workflow_id is not None} if cleanup else {}),
                        **(scan_diagnostic or {}),
                    },
                    correlation={"workflow_id": workflow_id}, durable=True,
                )
            except Exception:
                pass

    def _failure(self, workflow_id, error, *, cleanup=False):
        if workflow_id is not None and isinstance(error, GlobalResourceLeaseRejected):
            with self._lock:
                job = self._jobs.get(workflow_id)
                if job is not None and job.thread is threading.current_thread():
                    job.lease_rejected = True  # _job_exited backs its scanned relaunch off.
        self._record_failure(workflow_id, type(error).__name__, cleanup=cleanup)

    def _mark_lease_unavailable(self, workflow_id):
        if workflow_id is not None:
            with self._lock:
                job = self._jobs.get(workflow_id)
                if job is not None and job.thread is threading.current_thread():
                    job.lease_unavailable = True  # _job_exited backs its scanned relaunch off.

    def _start_dispatcher_locked(self):
        # Caller holds self._lock and has checked that a start is allowed.
        self._dispatcher_halted = False
        self._startup_recovery = True  # The new dispatcher releases dead owners and reads the newest workflows first.
        self._jobs.clear()
        with self._hint_lock:
            self._directory_memo.clear()
            self._settled.clear()
            self._scan_retry.clear()
        self._stop.clear()
        self._wake.clear()
        self._state = "running"
        self._dispatcher = threading.Thread(
            target=self._dispatch, name="ar-workflow-dispatcher", daemon=True,
        )
        try:
            self._dispatcher.start()
        except Exception:
            self._dispatcher = None
            self._state = "stopped"
            raise

    def start(self):
        with self._lock:
            if self._state == "running":
                return
            halted = self._restartable_halt_locked()
            if (self._recovering or (self._state == "stopping" and not halted)
                    or any(thread.is_alive() for thread in self._threads_locked())):
                raise RuntimeError("workflow runtime is still stopping")
            if self._global_cleanup_halt or None in self._cleanup_workflows:
                raise RuntimeError("workflow runtime requires cleanup")
            self._start_dispatcher_locked()
        try:
            self.delivery.start()
        except Exception:
            self.stop()
            raise

    def _enqueue(self, workflow_id, *, directory_head=None):
        if directory_head is None:
            self._scan_retry_clear(workflow_id)  # Fresh work is checked at once.
        with self._lock:
            if workflow_id in self._cleanup_workflows:
                return
            job = self._jobs.get(workflow_id)
            if job is not None and job.thread.is_alive():
                if directory_head is None:
                    job.recheck_on_exit = True
                job.wake.set()
            elif self._state == "running":
                if directory_head is None:
                    # Accepted fresh work keeps its dispatch path even when scan entries fill the queue.
                    self._deferred.pop(workflow_id, None)
                    self._pending[workflow_id] = None
                elif (sum(1 for head in self._pending.values() if head is not None) < _PENDING_SCAN_LIMIT
                      and workflow_id not in self._deferred
                      and self._pending.get(workflow_id, directory_head) is not None):
                    self._pending[workflow_id] = directory_head
            self._wake.set()

    def submit(self, workflow_id, run_id, *, not_before_at_ms=None, wait_for_message=None):
        from .orchestration_workflow_journal import validate_start_time, waiting_for_start, validate_message_trigger, waiting_for_message

        workflow_id = _bounded_id(workflow_id)
        run_id = _bounded_id(run_id)
        validate_start_time(not_before_at_ms)
        validate_message_trigger(wait_for_message)
        with self._lock:
            if self._state != "running":
                raise RuntimeError("workflow runtime is not accepting submissions")
            if workflow_id in self._cleanup_workflows:
                raise WorkflowRuntimeCleanupRequired(
                    "This workflow requires cleanup verification before running again."
                )
        journal = self.controller._journal(workflow_id)
        if not_before_at_ms is not None:
            saved = journal.snapshot()
            # Exact retries stay readable after the parent's original deadline.
            if not any(row['run_id'] == run_id for row in saved['run_requests']):
                deadline = self.nested.deadline(saved['config'])
                if deadline is not None and not_before_at_ms * 1_000_000 >= deadline:
                    raise ValueError('scheduled start must precede the original task deadline')
        journal.request_run(
            run_id,
            command_id="workflow-runtime-run-" + _digest(
                journal.stream_id + "\0" + run_id),
            requested_at_ns=time.time_ns(),
            not_before_at_ms=not_before_at_ms,
            wait_for_message=wait_for_message,
        )
        self._enqueue(workflow_id)
        public = self.controller.read(workflow_id)
        runtime = self.snapshot()
        if runtime.get("dispatcher_state", runtime["state"]) != "running":
            dispatch_status = "queued_for_restart"
        elif workflow_id in runtime["active_workflows"]:
            dispatch_status = "active"
        elif waiting_for_start(journal.snapshot(), time.time_ns()):
            dispatch_status = "scheduled"
        elif waiting_for_message(journal.snapshot()):
            dispatch_status = "waiting_message"
        else:
            dispatch_status = "queued"
        runtime["dispatch_status"] = dispatch_status
        return {"workflow": public, "runtime": runtime}

    def control(self, workflow_id, action, command_id):
        workflow_id = _bounded_id(workflow_id)
        command_id = _bounded_id(command_id)
        self.controller.control(
            workflow_id=workflow_id, action=action, command_id=command_id,
        )
        state = self.controller._journal(workflow_id).snapshot()
        if state["run_requests"] or state["status"] == "cancelled":
            self._enqueue(workflow_id)
        else:
            self._wake.set()
        public = self.controller.read(workflow_id)
        return {"workflow": public, "runtime": self.snapshot()}

    def snapshot(self):
        delivery = self.delivery.snapshot()
        with self._lock:
            active = [key for key, job in self._jobs.items()
                      if job.thread is not None and job.thread.is_alive()]
            alive = any(thread.is_alive() for thread in self._threads_locked())
            return {
                "state": "cleanup_required" if self._cleanup_required else self._state,
                "dispatcher_state": self._state,
                "clean": not alive and not self._cleanup_required and delivery["thread_count"] == 0,
                "active_count": len(active), "pending_count": len(self._pending) + len(self._deferred),
                "active_workflows": active, "failures": list(self._failures),
                "cleanup_workflows": sorted(key for key in self._cleanup_workflows
                                            if isinstance(key, str)),
                "delivery": delivery,
            }

    def owned_workflows(self):
        """Copy current ownership, without scanning saved workflow history."""
        delivery_available, rows = self.delivery.owned_workflows()
        with self._lock:
            for key in (*self._pending, *getattr(self, "_deferred", ())):
                rows[key] = 'queued'
            for key in self._jobs:
                rows[key] = 'working'
            for key in self._cleanup_workflows:
                if isinstance(key, str):
                    rows[key] = 'cleanup_required'
            global_halt = getattr(self, "_global_cleanup_halt", False) or (
                self._cleanup_required and not any(isinstance(k, str) for k in self._cleanup_workflows)
            )
            available = (self._state == 'running' and not global_halt and delivery_available)
        return available, rows

    @staticmethod
    def _where(thread):
        """Source158: a live thread's name and the innermost place outside the threading module where it is.

        Source170: then up to 3 enclosing agent_rocko frames, so a stuck library call says which code made it.
        """
        frame = sys._current_frames().get(thread.ident)
        while frame is not None and os.path.basename(frame.f_code.co_filename) == "threading.py":
            frame = frame.f_back
        if frame is None:
            return thread.name
        places = []
        while frame is not None and len(places) < 4:
            code = frame.f_code
            if not places or "agent_rocko" in code.co_filename:
                places.append(f"{os.path.basename(code.co_filename)}:{frame.f_lineno} in {code.co_name}")
            frame = frame.f_back
        return f"{thread.name} at " + " < ".join(places)

    def stop(self, timeout_seconds=10):
        deadline = time.monotonic() + _timeout(timeout_seconds)
        self.delivery.request_stop()
        with self._lock:
            self._halt_locked()
            self._dispatcher_halted = False  # An explicit stop is never restarted as a self-halt.
            threads = self._threads_locked()
        # Wave 5: in-flight parent deliveries (ar-parent-delivery) drain while
        # the dispatcher and jobs are joined, not after them. A slow dispatcher
        # join had left delivery.stop() a zero budget, so model routes were torn
        # down under live deliveries. Delivery already stopped accepting above.
        drained = {}

        def drain_delivery():
            try:
                drained["result"] = self.delivery.stop(max(0, deadline - time.monotonic()))
            except BaseException as error:  # reported on the caller's thread
                drained["error"] = error

        drainer = threading.Thread(target=drain_delivery, name="ar-workflow-delivery-drain", daemon=True)
        try:
            drainer.start()
        except RuntimeError:
            drainer = None
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(max(0, deadline - time.monotonic()))
        with self._lock:
            live = [thread for thread in self._threads_locked() if thread.is_alive()]
            remaining = len(live)
            if not remaining:
                self._jobs.clear()
                self._pending.clear()
                self._deferred.clear()
                # Hints only, and every runtime thread has exited. Lock order: _lock, then _hint_lock.
                hint_lock = getattr(self, "_hint_lock", None)
                if hint_lock is not None:
                    with hint_lock:
                        self._scan_retry.clear()
                else:
                    self._scan_retry = {}
                self._state = "stopped"
        if drainer is not None:
            drainer.join(max(0, deadline - time.monotonic()))
        if "error" in drained:
            raise drained["error"]
        if drainer is not None and "result" in drained:
            delivery = drained["result"]
        else:
            # Not started (drain sequentially), or still joining at the deadline.
            delivery = (self.delivery.stop(max(0, deadline - time.monotonic())) if drainer is None
                        else self.delivery.snapshot())
        if delivery["thread_count"]:
            with self._lock:
                self._state = "stopping"
        result = self.snapshot()
        result["thread_count"] = remaining + delivery["thread_count"]
        result["live_threads"] = [self._where(thread) for thread in live[:8]]
        result["clean"] = result["clean"] and delivery["thread_count"] == 0
        result["delivery"] = delivery
        return result

    def recover_cleanup(self, workflow_id, *, admission_check=None):
        """Verify cleanup, including proven interrupted resources of blocked work.

        A previous failure remains latched until its exact job, driver and operation
        owners are absent and current fenced resources and descendants are clear.
        Unattributed failures cannot be acknowledged through this workflow action.
        """
        workflow_id = _bounded_id(workflow_id)
        if admission_check is not None:
            admission_check()
        with self._lock:
            if not self._cleanup_required:
                return {"workflow_id": workflow_id, "recovered": False}
            if workflow_id not in self._cleanup_workflows:
                raise WorkflowRuntimeCleanupRequired("This workflow does not own the pending cleanup.")
            if self._recovering:
                raise WorkflowRuntimeCleanupRequired("A cleanup verification is already in progress.")
            self._recovering = True
            need_global_stop = self._global_cleanup_halt or self._state != "running"
            own_job = self._jobs.get(workflow_id)
            own_alive = own_job is not None and own_job.thread is not None and own_job.thread.is_alive()
        try:
            if need_global_stop:
                # The failure already requested a stop. Do not wait inside an API
                # request or claim that live execution has finished.
                stopped = self.stop(timeout_seconds=0)
                if stopped["thread_count"]:
                    raise WorkflowRuntimeCleanupRequired("Workflow execution is still stopping. Try again after it exits.")
            elif own_alive:
                raise WorkflowRuntimeCleanupRequired("Workflow execution is still stopping. Try again after it exits.")
            journal = self.controller._journal(workflow_id)
            operations = []
            with ExitStack() as ownership:
                ownership.enter_context(self._owned(self.store.acquire_execution_lease(
                    "workflow-job-" + _digest(journal.stream_id)[:32]), workflow_id))
                ownership.enter_context(self._owned(journal.execution_lease(), workflow_id))
                state = journal.snapshot()
                if state["status"] not in _TERMINAL:
                    raise WorkflowRuntimeCleanupRequired("Inspect the unfinished workflow before verifying cleanup.")
                recovered_leases = ()
                if state["status"] == "blocked":
                    recovered_leases = self.controller._recover_blocked_resources(
                        journal, admission_check=admission_check,
                    )
                for entry in state["rounds"]:
                    if admission_check is not None:
                        admission_check()
                    operation_id = entry["operation_id"]
                    authority = self.controller.fabric._operation_authority(operation_id)
                    ownership.enter_context(self._owned(self.store.acquire_execution_lease(
                        "recursive-supervisor-" + _digest(authority.stream_id)), workflow_id))
                    saved = self.controller._saved(operation_id)
                    if saved is None:
                        raise WorkflowRuntimeCleanupRequired("Saved operation evidence is missing.")
                    allowed = {"completed", "failed", "cancelled"}
                    if state["status"] == "blocked":
                        # Blocked work can retain an unknown outcome or undispatched
                        # dependants. H1 exclusion and exact clear H2 evidence below
                        # acknowledge cleanup only, never a successful outcome.
                        allowed |= {"pending", "running", "cancel_requested"}
                    if any(row["state"] not in allowed
                           for row in saved["operation"]["workloads"]):
                        raise WorkflowRuntimeCleanupRequired("An operation still has unresolved work.")
                    if self.controller._resource_status(state, saved,
                            include_observed_failure=False) != "clear":
                        raise WorkflowRuntimeCleanupRequired("Owned resources or child workflows still need cleanup.")
                    operations.append(operation_id)
                owned_ids = {journal.operation_id, *operations}
                if any(view.receipt.request.operation_id in owned_ids
                       for view in self.broker.active_leases(limit=4096)):
                    raise WorkflowRuntimeCleanupRequired("An owned reservation still needs cleanup.")
                if not self.nested.terminal_children_clear(state["config"], require_owner_released=True):
                    raise WorkflowRuntimeCleanupRequired("A child workflow still owns execution.")
            # ExitStack must successfully release every proof lock first. A failed
            # unlock records cleanup again and leaves both observations latched.
            if admission_check is not None:
                admission_check()
            operation_id = journal.operation_id + "-cleanup"
            self.store.append_command(
                command_id="workflow-cleanup-" + uuid.uuid4().hex,
                command={"action": "verify_cleanup", "workflow_id": workflow_id},
                stream_id=operation_stream_id(self.controller.session, operation_id),
                stream_kind="operation", session=self.controller.session,
                operation_id=operation_id, correlation_id=journal.operation_id,
                events=(HarnessEventSpec("workflow.cleanup_verified", {
                    "workflow_id": workflow_id, "operation_ids": operations,
                    "workflow_status": state["status"], "resources_released": bool(recovered_leases),
                    "recovered_lease_ids": list(recovered_leases),
                    "work_executed": False,
                }),),
            )
            with self.controller._lock:
                for operation_id in operations:
                    if self.controller._observed.get(operation_id) == "cleanup_failed":
                        del self.controller._observed[operation_id]
            with self._lock:
                self._cleanup_workflows.remove(workflow_id)
                self._global_cleanup_halt = None in self._cleanup_workflows
                self._cleanup_required = bool(self._cleanup_workflows)
                still_running = self._state == "running"
            if still_running:
                self._enqueue(workflow_id)
            return {"workflow_id": workflow_id, "recovered": True}
        finally:
            with self._lock:
                self._recovering = False

    def _directory_item(self, descriptor, *, use_hint=False, _state_out=None, _stop=None):
        # _stop is given only by the dispatcher's own scan; public listings
        # still read while a self-halted runtime holds its stop signal set.
        if _stop is not None and _stop.is_set():
            raise WorkflowScanStopped("workflow scan stopped")
        head = (descriptor.sequence, descriptor.head_hash)
        with self._hint_lock:
            saved = self._directory_memo.get(descriptor.stream_id)
            if use_hint and saved is not None and saved[0] == head:
                return dict(saved[1])
        events = read_stream_until_stopped(self.store, descriptor.stream_id, _stop)
        if _stop is not None and _stop.is_set():
            raise WorkflowScanStopped("workflow scan stopped")
        created = [event for event in events if event.event_type == "workflow.created"]
        if len(created) != 1:
            raise ValueError("workflow creation must be unique")
        payload = created[0].payload
        raw = self.controller.fabric.artifact_store.read(ImmutableHarnessArtifact(**payload["artifact"]))
        if len(raw) > 256 * 1024:
            raise ValueError("workflow configuration exceeds size limit")
        if hashlib.sha256(raw).hexdigest() != payload["fingerprint"]:
            raise ValueError("workflow configuration fingerprint mismatch")
        config = json.loads(raw)
        if not isinstance(config, dict) or _canonical(config) != raw:
            raise ValueError("workflow configuration is not canonical")
        if _stop is not None and _stop.is_set():
            raise WorkflowScanStopped("workflow scan stopped")
        workflow_id = _bounded_id(config["workflow_id"])
        journal = self.controller._journal(workflow_id)
        if journal.stream_id != descriptor.stream_id or journal.operation_id != descriptor.operation_id:
            raise ValueError("workflow directory identity mismatch")
        state = journal._project(events)
        if (state["workflow_id"] != workflow_id or state["operation_id"] != descriptor.operation_id
                or _canonical(state["config"]) != raw):
            raise ValueError("workflow journal identity mismatch")
        item = {"workflow_id": workflow_id, "owner_capsule_id": state["config"]["owner_capsule_id"],
                "status": state["status"], "desired_control": state["desired_control"],
                "has_run_request": bool(state["run_requests"])}
        if _state_out is not None and state["status"] in _TERMINAL and "repeat" not in state["config"]:
            _state_out[workflow_id] = state
        with self._hint_lock:
            if descriptor.stream_id in self._directory_memo or len(self._directory_memo) < 4096:
                self._directory_memo[descriptor.stream_id] = (head, dict(item))
        return item

    def _directory_page(self, after_stream_id, limit, required_event_type, *, _scan_hints=False):
        if type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError("limit must be an integer from 1 through 32")
        if _scan_hints and self._stop.is_set():
            return {"items": [], "next_cursor": None, "has_more": False, "failed_count": 0,
                    "incomplete": True, "failures": [], "failure_details": [],
                    "_head_hints": {}, "_state_hints": {}}
        descriptors = self.store.enumerate_streams(
            after_stream_id=after_stream_id, stream_kind="operation",
            session=self.controller.session,
            required_event_type=required_event_type, limit=limit,
        )
        items, failures, failure_details, heads = [], [], [], {}
        states = {} if _scan_hints else None
        stop = self._stop if _scan_hints else None
        stopped = False
        for descriptor in descriptors:
            if stop is not None and stop.is_set():
                stopped = True
                break
            if _scan_hints:
                self._launch_pending(fresh_only=True)
            try:
                item = self._directory_item(descriptor, use_hint=_scan_hints, _state_out=states, _stop=stop)
                items.append(item)
                heads[item["workflow_id"]] = (descriptor.sequence, descriptor.head_hash)
            except WorkflowScanStopped:
                stopped = True  # Shutdown, not a damaged row: end this page quietly.
                break
            except Exception as error:
                failures.append(type(error).__name__[:128])
                failure_details.append(_scan_diagnostic(error, "row_projection", "skip_row"))
        return {
            "items": items,
            "next_cursor": descriptors[-1].stream_id if descriptors else None,
            "has_more": len(descriptors) == limit and not stopped,
            "failed_count": len(failures), "incomplete": bool(failures) or stopped,
            "failures": failures, "failure_details": failure_details,
            **({"_head_hints": heads, "_state_hints": states} if _scan_hints else {}),
        }

    def discover_page(self, after_stream_id=None, limit=32):
        return self._directory_page(after_stream_id, limit, "workflow.created")

    def newest_page(self, cursor=None, limit=32, *, owner_capsule_id=None):
        """One page of workflows, newest first, from the creation-time index."""
        from .workflow_directory import _NEWEST_CURSOR
        if type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError("limit must be an integer from 1 through 32")
        before = None
        if cursor is not None:
            match = _NEWEST_CURSOR.fullmatch(cursor)
            if match is None:
                raise ValueError("workflow cursor is invalid")
            before = (int(match[1]), match[2])
        scope = {}
        if owner_capsule_id is not None:
            fabric = self.controller.fabric
            # Resolve the capsule's own branch as journal creation does. Core owners can
            # have separate per-workflow databases, so retain global discovery
            # when there is no single physical branch.
            branch = fabric._branch_id_for_capsule(fabric.agent_graph.snapshot(), owner_capsule_id)
            if branch is not None:
                scope["only_branch"] = branch
        found = self.store.enumerate_workflow_creations(
            session=self.controller.session, before=before, limit=limit + 1, **scope)
        page = found[:limit]
        items, failures, failure_details = [], [], []
        for descriptor, stamp in page:
            try:
                created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp / 1_000_000_000))
                item = self._directory_item(descriptor)
                if owner_capsule_id is None or item["owner_capsule_id"] == owner_capsule_id:
                    items.append({**item, "created_at": created})
            except Exception as error:
                note_failure("workflow.list_row_unreadable",
                             "One saved workflow could not be read for the newest-first list; it is left out and the list is marked incomplete.",
                             component="orchestration_workflow_runtime", error=error, code="list_row_unreadable",
                             correlation={"created_at_ns": str(stamp)})
                failures.append(type(error).__name__[:128])
                failure_details.append(_scan_diagnostic(error, "row_projection", "skip_row"))
        return {
            "items": items,
            "next_cursor": f"n1:{page[-1][1]}:{page[-1][0].stream_id}" if page else None,
            **({"scanned_count": len(page)} if owner_capsule_id is not None else {}),
            "has_more": len(found) > limit,
            "failed_count": len(failures), "incomplete": bool(failures),
            "failures": failures, "failure_details": failure_details,
        }

    def _pruned_lease_ids(self, saved):
        """Wave 7: the lease ids of `saved` workloads proven to be terminal history the broker's retention removed.

        GlobalResourceBroker.prune_retention() deletes only released, expired or revoked rows, and only once none of
        their broker events is retained, and it records the pruned event floor. In one read this proves, per lease:
        the floor is above zero; the id has the broker's form with the saved fencing token; that token was issued
        (below next_fencing_token); no row holds the id or the token; and no retained event names the id. An active,
        cleanup-required or reserved lease always keeps its row, so it is never returned here. Any other missing
        lease (no pruning yet, a forged id or token, a broker without this store) is not returned."""
        wanted = {}
        for state in saved["operation"]["workloads"]:
            lease_id = state.get("lease_id")
            match = _LEASE_ID.fullmatch(lease_id) if isinstance(lease_id, str) else None
            token = state.get("fencing_token")
            if match is not None and type(token) is int and int(match[1], 16) == token:
                wanted[lease_id] = token
        connect = getattr(self.broker, "_connect", None)
        floor = getattr(self.broker, "_pruned_through_revision", None)
        if not wanted or not callable(connect) or not callable(floor):
            return frozenset()
        connection = connect()
        try:
            connection.execute("BEGIN")
            if floor(connection) <= 0:
                return frozenset()
            issued = int(connection.execute(
                "SELECT next_fencing_token FROM global_resource_meta WHERE singleton=1").fetchone()[0])
            candidates = []
            for lease_id, token in wanted.items():
                if not 1 <= token < issued:
                    continue
                if connection.execute(
                        "SELECT 1 FROM global_resource_workloads WHERE lease_id=? OR fencing_token=? LIMIT 1",
                        (lease_id, token)).fetchone() is not None:
                    continue
                candidates.append(lease_id)
            # One batched lookup (chunked below SQLite's parameter limit) instead of one scan per lease.
            seen = set()
            for start in range(0, len(candidates), _PRUNED_LEASE_CHUNK):
                chunk = candidates[start:start + _PRUNED_LEASE_CHUNK]
                seen.update(row[0] for row in connection.execute(
                    "SELECT DISTINCT lease_id FROM global_resource_events WHERE lease_id IN ("
                    + ",".join("?" * len(chunk)) + ")", chunk))
            return frozenset(lease_id for lease_id in candidates if lease_id not in seen)
        finally:
            try:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
            finally:
                connection.close()

    def _without_pruned(self, saved):
        """`saved` with proven pruned leases taken out (a pruned lease was released, expired or revoked, which the
        resource check counts as clear), or None when no missing lease is proven pruned."""
        if saved is None:
            return None
        pruned = self._pruned_lease_ids(saved)
        if not pruned:
            return None
        operation = dict(saved["operation"])
        operation["workloads"] = [{**state, "lease_id": None} if state.get("lease_id") in pruned else state
                                  for state in operation["workloads"]]
        return {**saved, "operation": operation}

    def _pruned_projection(self, state):
        """Wave 7: the status fields of controller._projection for a finished or paused workflow whose latest
        operation names leases the broker's retention has since pruned (the projection's lease read rejects an
        unknown lease). The same identity check, the same resource check (with only the proven pruned leases taken
        out; every other lease, the observed cleanup failure and descendants are checked as before) and the same
        status rules. None when this does not apply, so the caller re-raises the original rejection."""
        if ("repeat" in state["config"] or not state["rounds"]
                or (state["status"] not in _TERMINAL and state["desired_control"] != "paused")):
            return None
        collected = [(entry, self.controller._saved(entry["operation_id"])) for entry in state["rounds"]]
        latest = collected[-1][1]
        self.controller._check_operation_identity(state, *collected[-1])
        filtered = self._without_pruned(latest)
        if filtered is None:
            return None
        resource_status = self.controller._resource_status(state, filtered)
        rounds = []
        for entry, saved in collected:
            row = {"round_index": entry["round_index"], "operation_id": entry["operation_id"],
                   "operation_status": saved["operation"]["status"] if saved else "prepared"}
            with self.controller._lock:
                observed = self.controller._observed.get(entry["operation_id"])
            if observed is not None:
                row["supervisor_status"] = observed
            rounds.append(row)
        status = state["status"]
        if state["desired_control"] == "cancelled" or status == "cancelled":
            native_pending = latest is not None and latest["operation"]["status"] not in _NATIVE_TERMINAL
            status = "cancelled" if resource_status == "clear" and not native_pending else "stopping"
        elif status in {"accepted", "blocked"} and resource_status != "clear":
            status = "cleanup_required"
        elif state["desired_control"] == "paused" and status not in _TERMINAL:
            status = "pausing" if resource_status != "clear" else "paused"
        return {"schema_version": 1, "workflow_id": state["workflow_id"],
                "owner_capsule_id": state["config"]["owner_capsule_id"], "status": status,
                "resource_status": resource_status, "has_run_request": bool(state["run_requests"]),
                "reason": state["reason"], "desired_control": state["desired_control"],
                "revision": state["revision"], "rounds": rounds,
                "current_operation_id": rounds[-1]["operation_id"]}

    def _project(self, state):
        """controller._projection without suggestions; pruned lease history is handled by _pruned_projection."""
        try:
            return self.controller._projection(state, include_suggestions=False)
        except GlobalResourceLeaseRejected:
            public = self._pruned_projection(state)
            if public is None:
                raise
            return public

    def _read(self, workflow_id):
        """controller.read(); pruned lease history is handled by _pruned_projection."""
        try:
            return self.controller.read(workflow_id)
        except GlobalResourceLeaseRejected:
            public = self._pruned_projection(self.controller._journal(workflow_id).snapshot())
            if public is None:
                raise
            return public

    def _cleanup_pending(self, workflow_id, state):
        """nested.cleanup_pending(); a parent whose own latest leases are pruned history is checked the same way
        with only those proven leases taken out."""
        try:
            return self.nested.cleanup_pending(workflow_id, state=state)
        except GlobalResourceLeaseRejected:
            _entry, saved = self.controller._current_operation(state)
            filtered = self._without_pruned(saved)
            if filtered is None:
                raise
            if (state["desired_control"] == "cancelled"
                    and saved["operation"]["status"] not in _NATIVE_TERMINAL):
                return False
            return (self.controller._resource_status(state, filtered, include_descendants=False) == "clear"
                    and not self.nested.terminal_children_clear(state["config"], require_owner_released=True))

    def _completion_material(self, journal):
        # Project the verified observation directly. Calling read() would load
        # the same journal again; the full projection still checks identities,
        # output receipts, descendants and current resource ownership.
        public = self._project(journal.snapshot())
        if public["status"] not in _TERMINAL or public["resource_status"] != "clear":
            return None
        return {
            "schema_version": 1, "workflow_id": public["workflow_id"],
            "owner_capsule_id": public["owner_capsule_id"],
            "status": public["status"], "reason": public["reason"],
            "current_operation_id": public["current_operation_id"],
            "round_count": len(public["rounds"]),
        }

    def _completion_stream(self, journal):
        operation_id = journal.operation_id + "-completion"
        return operation_id, operation_stream_id(self.controller.session, operation_id)

    def completion(self, workflow_id):
        workflow_id = _bounded_id(workflow_id)
        journal = self.controller._journal(workflow_id)
        operation_id, stream_id = self._completion_stream(journal)
        events = self.store.read_stream(stream_id)
        if not events:
            return None
        expected = self._completion_material(journal)
        if (len(events) != 1 or expected is None
                or events[0].event_type != "workflow.completion"
                or events[0].stream_id != stream_id
                or events[0].operation_id != operation_id
                or events[0].correlation_id != journal.operation_id
                or _canonical(events[0].payload) != _canonical(expected)):
            raise ValueError("conflicting workflow completion")
        return expected

    def completion_notice(self, workflow_id):
        if self.completion(workflow_id) is None:
            return None
        journal = self.controller._journal(workflow_id)
        _, stream_id = self._completion_stream(journal)
        event, = self.store.read_stream(stream_id, limit=1)
        # Source309d: a hand-over at the round guard goes to the lead inside the notice. The record is written once,
        # before the workflow finishes, so the notice is the same on every read.
        from .orchestration_workflow import HANDOVER
        handed = None
        if str(event.payload.get("reason") or "").startswith(HANDOVER):
            try:
                handed = self.controller.handover(workflow_id)
            except Exception as noted:  # The lead must hear the workflow ended: the reason goes without the detail.
                note_failure("workflow.completion_handover_read_failed",
                             "The saved hand-over could not be read; the lead's completion notice goes without the hand-over detail.",
                             component="orchestration_workflow_runtime", error=noted, code="handover_unreadable",
                             correlation={"workflow_id": workflow_id})
                handed = None
        # Source318a: the job report (a moved limit, each stopped job and what it kept), saved once at the finish.
        # Source323a (A5): a read that fails is tried again shortly (the notice must read the same every time, and
        # a busy record is busy for a moment). Still unreadable, the lead hears the workflow ended all the same, and
        # one plain line in the report's place says the report is not available.
        from .orchestration_workflow import JOB_REPORT_READ_WAITS
        report = self.controller.job_report_or_line(workflow_id, JOB_REPORT_READ_WAITS)
        owner = journal.snapshot()["config"]["owner_capsule_id"]
        if isinstance(report, dict):
            # Beside a large hand-over the whole report may not fit the notice: it is shortened (the oldest stops go
            # first), never dropped whole. The count of stops and the moved-limit line always stay.
            stops = report.get("stops") if isinstance(report.get("stops"), list) else []
            sizes = [len(stops)]
            while sizes[-1]:
                sizes.append(sizes[-1] // 2)
            for keep in sizes:
                shorter = {**report, "stops": stops[len(stops) - keep:]} if "stops" in report else report
                if "stops" in report and type(report.get("stop_count")) is int:
                    # Source327a (item 10): the line that says how many stops are not listed follows the shortening.
                    from .orchestration_workflow import stops_not_shown
                    hidden = stops_not_shown(report["stop_count"], keep)
                    shorter = {key: value for key, value in shorter.items() if key != "not_shown"}
                    if hidden is not None:
                        shorter["not_shown"] = hidden
                try:
                    return WorkflowCompletionNotice.from_event(
                        event, owner_capsule_id=owner, workflow_id=workflow_id, handover=handed, job_report=shorter)
                except ValueError as report_noted:
                    if keep == 0:  # A shorter try is the normal way past a large hand-over; only the last one failing is noted.
                        note_failure("workflow.completion_job_report_rejected",
                                     "The completion notice with the job report was too large or invalid even with no stops listed; the notice goes without the job report.",
                                     component="orchestration_workflow_runtime", error=report_noted, code="job_report_rejected",
                                     correlation={"workflow_id": workflow_id})
                    continue  # Still too large, or not a report at all: then the notice goes as it was before.
        return WorkflowCompletionNotice.from_event(
            event, owner_capsule_id=owner,
            workflow_id=workflow_id, handover=handed,
        )

    def completion_owner_released(self, workflow_id):
        """Prove local thread exit and cross-process job ownership before delivery."""
        with self._lock:
            if getattr(self, "_global_cleanup_halt", False) or workflow_id in self._cleanup_workflows:
                return False
            job = self._jobs.get(workflow_id)
            if job is not None:
                if job.thread.is_alive():
                    return False
                job.thread.join()
        journal = self.controller._journal(workflow_id)
        try:
            lease = self.store.acquire_execution_lease(
                "workflow-job-" + _digest(journal.stream_id)[:32],
            )
        except HarnessExecutionLeaseUnavailable:
            return False
        with lease:
            # The controller's read includes child/coordinator resource clearance.
            return self.completion(workflow_id) is not None

    def workflow_owner_released(self, workflow_id):
        """A suspended parent's job must exit before its continuation can start."""
        with self._lock:
            if getattr(self, "_global_cleanup_halt", False) or workflow_id in self._cleanup_workflows:
                return False
            job = self._jobs.get(workflow_id)
            if job is not None and job.thread.is_alive():
                return False
        journal = self.controller._journal(workflow_id)
        try:
            lease = self.store.acquire_execution_lease("workflow-job-" + _digest(journal.stream_id)[:32])
        except HarnessExecutionLeaseUnavailable:
            return False
        with lease:
            try:
                driver = journal.execution_lease()
            except HarnessExecutionLeaseUnavailable:
                return False
            with driver:
                return self.controller.read(workflow_id)["resource_status"] == "clear"

    def _complete(self, journal):
        with self._lock:
            if self._global_cleanup_halt or journal.workflow_id in self._cleanup_workflows:
                return
        if "repeat" in journal.snapshot()["config"] and not self.repetitions.completion_clear(journal.snapshot()):
            return
        # Check descendant job ownership at publication, separately from the H2
        # resource projection. Concurrent read-only H1 probes must not make an
        # existing immutable completion appear to regain live resources.
        if not self.nested.terminal_children_clear(journal.snapshot()["config"],
                                                   require_owner_released=True):
            return
        payload = self._completion_material(journal)
        if payload is None or self.completion(payload["workflow_id"]) is not None:
            return
        # Source322a: the workflow's work has let go of its resources (the material above is None until then), so a
        # job that was still ending when the workflow stopped has closed its row by now. The look at stopped jobs is
        # taken here when no finish saved one: a finish that came while a job was still ending left it open, and a
        # person's Cancel has no finish at all. It comes before the completion exists, so the notice reads the same
        # each time. Nothing in it can stop the completion: the lead must hear that the workflow ended.
        try:
            self.controller._save_job_report(journal.snapshot(), settled=True)
        except Exception as error:
            try:
                self.controller.fabric._emit(
                    level="WARNING", event_type="orchestrator.workflow.job_report_not_saved",
                    message="The workflow's job report was not saved; its result is unchanged.", outcome="degraded",
                    details={"workflow_id": payload["workflow_id"], "error_type": type(error).__name__})
            except Exception:
                pass
        operation_id, stream_id = self._completion_stream(journal)
        self.store.append_command(
            command_id="workflow-completion-" + _digest(payload["workflow_id"]),
            command={"event_type": "workflow.completion", "payload": payload},
            stream_id=stream_id, stream_kind="operation",
            session=self.controller.session, operation_id=operation_id,
            correlation_id=journal.operation_id,
            events=(HarnessEventSpec("workflow.completion", payload),),
        )
        if self.completion(payload["workflow_id"]) is None:
            raise ValueError("missing workflow completion receipt")

    def _eligible(self, workflow_id, *, directory_head=None, _state=None, defer_fresh=False):
        from .orchestration_workflow_journal import waiting_for_start, waiting_for_message

        state = self.controller._journal(workflow_id).snapshot() if _state is None else _state
        cancelled_settled = True
        expired = False
        if state["status"] not in _TERMINAL:
            if not state["run_requests"]:
                return False
            deadline = self.nested.deadline(state["config"])
            nested_now = self.nested.clock()
            expired = deadline is not None and nested_now >= deadline
            if not expired:
                now = time.time_ns()
                recheck = None
                if waiting_for_start(state, now):
                    recheck = state["latest_run_request"]["not_before_at_ms"] * 1_000_000
                elif waiting_for_message(state) and self.controller.trigger_message(state) is None:
                    recheck = now + _MESSAGE_TRIGGER_POLL_NS
                if recheck is not None:
                    if defer_fresh:
                        if deadline is not None:
                            recheck = min(recheck, now + deadline - nested_now)
                        with self._lock:
                            if self._state == "running" and workflow_id not in self._pending:
                                self._deferred[workflow_id] = recheck
                    return False
        if "repeat" in state["config"]:
            return self.repetitions.eligible(state)
        if state["status"] in _TERMINAL:
            if not state["run_requests"] and state["status"] != "cancelled":
                return False
            if state["status"] == "cancelled":
                public = self._project(state)
                if _native_cancel_pending(public):
                    # Older versions could save completion before native cancellation.
                    # Settle the authorized stop first; keep receipt validation intact.
                    return not self._cleanup_pending(workflow_id, state)
                rounds = public["rounds"]
                # A prepared but absent native operation is not a proven final
                # state. Keep checking it after a crash, even with an old receipt.
                cancelled_settled = not rounds or rounds[-1]["operation_status"] in {"completed", "failed", "cancelled"}
            # cleanup_pending immediately returns False for accepted state,
            # but rereads its whole journal to discover that. Completion below
            # still verifies current operation, child and resource evidence.
            # Actual eligibility checks always reverify; a settled background
            # head hint can skip scheduling this check until intent changes.
            if state["status"] != "accepted" and self._cleanup_pending(workflow_id, state):
                return False
            completed = self.completion(workflow_id) is not None
            if completed and cancelled_settled and directory_head is not None:
                with self._hint_lock:
                    if workflow_id in self._settled or len(self._settled) < _HINT_LIMIT:
                        self._settled[workflow_id] = directory_head
            return not completed
        if expired:
            return True
        if state["desired_control"] == "paused":
            return self._project(state)["resource_status"] != "clear"
        if state["rounds"]:
            operation_id = state["rounds"][-1]["operation_id"]
            authority = self.controller.fabric._operation_authority(operation_id)
            operation = authority.snapshot()
            if operation is not None:
                waits = [w for w in operation.workloads if w.state == "waiting_children"]
                if waits and not any(w.state in {"admitted", "running", "verifying", "reviewing", "cancel_requested"}
                                     for w in operation.workloads):
                    frontier = authority.ready_frontier(now_ns=time.time_ns())
                    return bool(frontier.ready or frontier.failed_dependency_workload_ids
                                or any(self.nested.waiting_ready(operation_id, w) for w in waits))
        return True

    def _scan_retry_clear(self, workflow_id):
        with self._hint_lock:
            self._scan_retry.pop(workflow_id, None)

    def _scan_retry_waiting(self, workflow_id, directory_head):
        """Wave 7: True while a scanned workflow whose check failed waits out its retry delay at the same head."""
        with self._hint_lock:
            entry = self._scan_retry.get(workflow_id)
            if entry is None:
                return False
            if entry[0] != directory_head:
                del self._scan_retry[workflow_id]  # Its saved history moved: check at once.
                return False
            return time.monotonic() < entry[2]

    def _scan_check_failed(self, workflow_id, directory_head, error):
        """Wave 7: record a failed eligibility check. Fresh work is reported every time. A scanned workflow is
        reported, then not checked again at that head for a growing delay (60 s up to an hour), so one unreadable
        old workflow is reported a bounded number of times rather than on every 5 s scan pass."""
        if directory_head is None:
            self._failure(workflow_id, error)
            return
        attempts, delay = self._scan_retry_later(workflow_id, directory_head)
        self._record_failure(workflow_id, type(error).__name__, scan_diagnostic={
            **_scan_diagnostic(error, "eligibility", "retry_later"),
            "retry_attempt": attempts, "retry_in_seconds": delay})

    def _scan_retry_later(self, workflow_id, directory_head):
        """Not checked again at this head for a growing delay; the same head again counts one attempt more."""
        with self._hint_lock:
            entry = self._scan_retry.pop(workflow_id, None)
            attempts = entry[1] + 1 if entry is not None and entry[0] == directory_head else 1
            delay = _SCAN_RETRY_SECONDS[min(attempts, len(_SCAN_RETRY_SECONDS)) - 1]
            while len(self._scan_retry) >= _HINT_LIMIT:
                del self._scan_retry[next(iter(self._scan_retry))]
            self._scan_retry[workflow_id] = (directory_head, attempts, time.monotonic() + delay)
            return attempts, delay

    def _job_exited(self, workflow_id, job):
        """A scanned job whose run ended on a lease rejection or an unavailable execution lease waits a growing delay
        at its head before the scan launches it again (60 s up to an hour), instead of every 5 s scan pass; any other
        exit checks at once."""
        if (
            (getattr(job, "lease_rejected", False) or getattr(job, "lease_unavailable", False))
            and getattr(job, "directory_head", None) is not None
        ):
            self._scan_retry_later(workflow_id, job.directory_head)
        else:
            self._scan_retry_clear(workflow_id)

    def _dispatch_delay(self, seconds):
        with self._lock:
            if len(self._jobs) >= self.max_active:
                return seconds
            if self._pending:
                return 0
            due = min(self._deferred.values(), default=None)
        return seconds if due is None else min(seconds, max(0, (due - time.time_ns()) / 1e9))

    def _owner_of(self, workflow_id):
        """Best-effort cached owner_capsule_id lookup for per-owner scheduling fairness."""
        owners_cache = getattr(self, "_workflow_owners", None)
        if owners_cache is None:
            owners_cache = {}
            self._workflow_owners = owners_cache
        with self._hint_lock:
            cached = owners_cache.get(workflow_id)
        if cached is not None:
            return cached
        try:
            owner = self.controller._journal(workflow_id).snapshot()["config"].get("owner_capsule_id")
        except Exception:
            return None
        if isinstance(owner, str) and owner:
            with self._hint_lock:
                if len(owners_cache) >= _HINT_LIMIT:
                    owners_cache.pop(next(iter(owners_cache)))
                owners_cache[workflow_id] = owner
            return owner
        return None

    def _select_fair_candidate_locked(self, candidate_keys, owner_map, *, fresh_keys=None):
        """Pick the next pending workflow using full-queue per-owner fairness (least active, then LRU)."""
        if len(candidate_keys) <= 1:
            return candidate_keys[0] if candidate_keys else None
        active_by_owner = {}
        for job in self._jobs.values():
            owner = getattr(job, "owner_capsule_id", None)
            if owner is not None:
                active_by_owner[owner] = active_by_owner.get(owner, 0) + 1
        fresh_set = set(fresh_keys) if fresh_keys is not None else set()
        owners = {key: owner_map.get(key) for key in candidate_keys}
        distinct = {owner for owner in owners.values() if owner is not None} | set(active_by_owner)
        has_unknown = any(owner is None for owner in owners.values())
        if len(distinct) <= 1 and not has_unknown:
            if fresh_set:
                for key in candidate_keys:
                    if key in fresh_set:
                        return key
            return candidate_keys[0]
        # When multiple owners compete and max_active >= 2, avoid letting one owner monopolize every slot.
        soft_cap = max(1, self.max_active - 1) if self.max_active >= 2 else self.max_active
        eligible = [
            (idx, key, owners[key])
            for idx, key in enumerate(candidate_keys)
            if owners[key] is None or active_by_owner.get(owners[key], 0) < soft_cap
        ]
        pool = eligible if eligible else [(idx, key, owners[key]) for idx, key in enumerate(candidate_keys)]
        dispatch_seq = getattr(self, "_owner_dispatch_seq", {})
        _, chosen, _ = min(
            pool,
            key=lambda item: (
                active_by_owner.get(item[2], 0)
                if item[2] is not None
                else (1 if active_by_owner else 0),
                1 if item[2] is None else 0,
                dispatch_seq.get(item[2], 0) if item[2] is not None else 0,
                0 if (not fresh_set or item[1] in fresh_set) else 1,
                item[0],
            ),
        )
        return chosen

    def _launch_pending(self, *, fresh_only=False):
        for _ in range(max(self.max_active, _PENDING_SCAN_LIMIT)):
            with self._lock:
                dead = [(key, job) for key, job in self._jobs.items()
                        if ((flag := getattr(job, "finished", None)) is not None and flag.is_set())
                        or not job.thread.is_alive()]
            for _, job in dead:
                job.thread.join()
            if dead:
                with self._lock:
                    for key, job in dead:
                        if self._jobs.get(key) is job:
                            del self._jobs[key]
            # Notify series only after thread exit, when job ownership is gone.
            # An earlier completion-time wake can race that release and force
            # the series to wait for an unrelated directory scan.
            for key, job in dead:
                self._job_exited(key, job)
                if getattr(job, "recheck_on_exit", False):
                    self._enqueue(key)
                self._settle_exited(key)
            # Pre-populate missing owners outside self._lock across the full pending queue.
            with self._lock:
                if self._state != "running" or len(self._jobs) >= self.max_active:
                    return
                now = time.time_ns()
                deferred = getattr(self, "_deferred", None)
                if deferred:
                    ready = [key for key, due in deferred.items() if due <= now]
                    for key in ready:
                        del deferred[key]
                        if key not in self._cleanup_workflows:
                            self._pending[key] = None
                candidate_snapshot = list(self._pending)
            owners_cache = getattr(self, "_workflow_owners", None)
            if owners_cache is None:
                owners_cache = {}
                self._workflow_owners = owners_cache
            with self._hint_lock:
                owner_map = {
                    key: owners_cache[key]
                    for key in candidate_snapshot
                    if key in owners_cache
                }
            for key in candidate_snapshot:
                if key not in owner_map:
                    owner = self._owner_of(key)
                    if owner is not None:
                        owner_map[key] = owner
            with self._lock:
                if self._state != "running" or len(self._jobs) >= self.max_active:
                    return
                for qkey in list(self._cleanup_workflows):
                    if isinstance(qkey, str):
                        self._pending.pop(qkey, None)
                fresh_keys = [key for key, head in self._pending.items() if head is None]
                if fresh_only and not fresh_keys:
                    return
                if not self._pending:
                    return
                workflow_id = self._select_fair_candidate_locked(
                    list(self._pending), owner_map, fresh_keys=fresh_keys
                )
                if workflow_id is None:
                    return
                directory_head = self._pending.pop(workflow_id)
                if workflow_id in self._jobs or workflow_id in self._cleanup_workflows:
                    continue
            try:
                eligible = self._eligible(workflow_id, directory_head=directory_head,
                                          defer_fresh=directory_head is None)
            except Exception as error:
                self._scan_check_failed(workflow_id, directory_head, error)
                continue
            if not eligible:
                if directory_head is not None:
                    self._scan_retry_clear(workflow_id)
                continue
            owner_capsule_id = self._owner_of(workflow_id)
            with self._lock:
                if self._state != "running":
                    return
                if workflow_id in self._jobs or workflow_id in self._cleanup_workflows:
                    continue
                self._pending.pop(workflow_id, None)
                # Its retry entry stays across the launch: a lease rejected again at this head grows the delay.
                job = _Job(directory_head=directory_head, owner_capsule_id=owner_capsule_id)
                job.thread = threading.Thread(
                    target=self._worker, args=(workflow_id, job),
                    name="ar-workflow-" + _digest(workflow_id)[:12], daemon=True,
                )
                self._jobs[workflow_id] = job
                if owner_capsule_id is not None:
                    self._dispatch_counter = getattr(self, "_dispatch_counter", 0) + 1
                    seq_map = getattr(self, "_owner_dispatch_seq", None)
                    if seq_map is None:
                        seq_map = {}
                        self._owner_dispatch_seq = seq_map
                    seq_map[owner_capsule_id] = self._dispatch_counter
                try:
                    job.thread.start()
                except Exception:
                    del self._jobs[workflow_id]
                    raise

    def _settle_exited(self, workflow_id):
        """S1-P2-1: follow-up for one exited job. A busy store read is retried briefly; any other failure is
        recorded for this job only, so the dispatcher keeps running and every other exited job is still settled.
        A series parent not woken here is still found by the next directory scan."""
        self.delivery.enqueue(workflow_id)
        for attempt in range(_EXIT_READ_ATTEMPTS):
            try:
                link = self.controller._journal(workflow_id).snapshot()["config"].get("repeat_parent")
                if link is not None:
                    self._enqueue(link["workflow_id"])
                return
            except Exception as error:
                if is_sqlite_busy(error) and attempt + 1 < _EXIT_READ_ATTEMPTS and not self._stop.is_set():
                    self._stop.wait(0.05 * (attempt + 1))
                    continue
                self._record_failure(workflow_id, type(error).__name__, scan_diagnostic=_scan_diagnostic(
                    error, "exited_job", "retry_scan" if is_sqlite_busy(error) else "skip_job"))
                return

    def _credit_sleep(self, now_ns=None):
        """Source311a (road line 2): called on every dispatcher pass. When this pass comes more than
        SLEEP_GAP_SECONDS after the last, the gap is credited to each workflow being run or waiting to run (paused
        time, 307b) and once to each one's request (its Full auto time, 309c). Returns the seconds credited. A
        credit that can't be written is logged and never stops the dispatcher."""
        now = time.time_ns() if now_ns is None else now_ns
        last, self._last_pass_ns = self._last_pass_ns, now
        if last is None or now - last <= SLEEP_GAP_SECONDS * 1_000_000_000:
            return 0
        gap = now - last
        with self._lock:
            workflows = sorted({*self._jobs, *self._pending, *self._deferred})
        roots, credited, failed = set(), [], []
        for workflow_id in workflows:
            try:
                journal = self.controller._journal(workflow_id)
                journal.credit_sleep(gap, woke_at_ns=now)
                delivery = journal.snapshot()["config"].get("completion_delivery")
                if delivery is not None and delivery["root_id"] not in roots:
                    roots.add(delivery["root_id"])
                    self.delivery.journal.add_sleep(delivery["root_id"], gap, woke_at_ns=now)
                credited.append(workflow_id)
            except Exception as error:
                failed.append(f"{workflow_id}: {type(error).__name__}")
        if self.operation_log is not None:
            try:
                self.operation_log.emit(
                    level="WARNING" if failed else "INFO", event_type="orchestrator.workflow.sleep_credited",
                    component="orchestrator.workflow",
                    message="The machine was asleep; that time is not charged to running work",
                    details={"slept_seconds": gap // 1_000_000_000, "workflows": credited[:32],
                             "requests": len(roots), "not_credited": failed[:8]}, durable=True)
            except Exception:
                pass
        return gap // 1_000_000_000

    def _first_pass_line(self, first):
        """Source319a (the auditor's item 4): one line when the dispatcher has read every workflow stream once since
        this start: pages, streams and milliseconds. A measurement only; it never stops the dispatcher."""
        if self.operation_log is None:
            return
        try:
            self.operation_log.emit(
                level="INFO", event_type="orchestrator.workflow.first_scan", component="orchestrator.workflow",
                message="The workflow dispatcher finished its first full pass over the saved workflows",
                details={"pages": sum(first["pages"].values()), "streams": first["streams"],
                         "milliseconds": int((time.monotonic() - first["began"]) * 1000),
                         "read_milliseconds": int(first["read_seconds"] * 1000),
                         "pages_by_scan": dict(first["pages"]), "queued": first["queued"],
                         "unreadable": first["unreadable"]}, durable=True)
        except Exception:
            pass

    def _release_orphaned_coordinators(self):
        """Once per start: release the coordinator leases an ended AR process left, without waiting for the scan to
        reach their workflows, and queue those workflows. Holding the workflow's job lock proves that no process still
        runs it; _reconcile then applies its own exact checks. Nothing is run or recorded as finished here."""
        try:
            views = self.broker.active_leases(limit=4096)
        except Exception as error:
            self._record_failure(None, type(error).__name__,
                                 scan_diagnostic=_scan_diagnostic(error, "lease_recovery", "skip_scan"))
            return
        for view in views:
            if self._stop.is_set():
                return
            request = view.receipt.request
            # Any other status stays for the workflow's own launch, which asks for cleanup.
            if view.status != "active" or request.workload_id != "workflow-coordinator":
                continue
            workflow_id = None
            try:
                stream_id = operation_stream_id(self.controller.session, request.operation_id)
                suffix = _digest(stream_id)[:32]
                owner = "workflow-coordinator-" + suffix
                if request.owner_instance_id != owner:
                    continue
                found = self.store.enumerate_streams(
                    at_or_after_stream_id=stream_id, stream_kind="operation",
                    session=self.controller.session, limit=1,
                )
                if not found or found[0].stream_id != stream_id:
                    continue
                workflow_id = self._directory_item(found[0], use_hint=True, _stop=self._stop)["workflow_id"]
                with self._lock:
                    if workflow_id in self._jobs or workflow_id in self._cleanup_workflows:
                        continue
                journal = self.controller._journal(workflow_id)
                with self._owned(self.store.acquire_execution_lease("workflow-job-" + suffix), workflow_id):
                    self._reconcile(journal, workflow_id, owner)
                # It was mid-run when that process ended: queue it first, however old it is.
                self._enqueue(workflow_id, directory_head=(found[0].sequence, found[0].head_hash))
            except HarnessExecutionLeaseUnavailable:
                continue  # A live process owns it.
            except WorkflowScanStopped:
                return
            except Exception as error:
                self._record_failure(workflow_id, type(error).__name__,
                                     scan_diagnostic=_scan_diagnostic(error, "lease_recovery", "skip_row"))

    def _newest_scan_page(self, before):
        """One dispatcher page of workflows, newest first, in _directory_page's shape; `next_before` is None at
        the oldest. A row that cannot be read is left to the full scan, which reports it."""
        found = self.store.enumerate_workflow_creations(session=self.controller.session, before=before, limit=33)
        page = found[:32]
        items, heads, states = [], {}, {}
        for descriptor, _created_at_ns in page:
            if self._stop.is_set():
                break
            self._launch_pending(fresh_only=True)
            try:
                item = self._directory_item(descriptor, use_hint=True, _state_out=states, _stop=self._stop)
            except WorkflowScanStopped:
                break
            except Exception:
                continue
            items.append(item)
            heads[item["workflow_id"]] = (descriptor.sequence, descriptor.head_hash)
        return {"items": items, "_head_hints": heads, "_state_hints": states,
                "next_before": (page[-1][1], page[-1][0].stream_id) if len(found) > 32 else None}

    def _queue_scanned(self, page):
        """Queue the scanned workflows of one page that may have work; returns how many were queued."""
        queued = 0
        for item in page["items"]:
            if self._stop.is_set():
                break
            self._launch_pending(fresh_only=True)
            if item["has_run_request"] or item["status"] == "cancelled":
                wf_id = item["workflow_id"]
                head = page.get("_head_hints", {}).get(wf_id)
                with self._hint_lock:
                    settled = head is not None and self._settled.get(wf_id) == head
                    if not settled:
                        self._settled.pop(wf_id, None)
                if not settled and head is not None and self._scan_retry_waiting(wf_id, head):
                    continue
                if not settled:
                    hint_state = page.get("_state_hints", {}).get(wf_id)
                    if hint_state is not None and head is not None:
                        try:
                            if not self._eligible(wf_id, directory_head=head, _state=hint_state):
                                continue
                        except Exception:
                            pass
                    self._enqueue(wf_id, directory_head=head)
                    queued += 1
        return queued

    def _dispatch(self):
        # Independent indexed cursors recover cancellation without inventing run intent.
        event_types = ("workflow.run_requested", "workflow.control")
        cursors = dict.fromkeys(event_types)
        next_scans = dict.fromkeys(event_types, 0.0)
        # Source319a: counted until both scans have reached their end once, then said in one line.
        first = {"began": time.monotonic(), "pages": dict.fromkeys(event_types, 0), "streams": 0, "queued": 0,
                 "unreadable": 0, "read_seconds": 0.0, "ended": set()}
        yield_began = None  # When the first scan began waiting, before its next page, for a foreground chat.
        try:
            if self._held:
                self._await_serving()
                first["began"] = time.monotonic()
            startup = getattr(self, "_startup_recovery", False) and not self._stop.is_set()
            newest_pages, newest_before, backlog = 0, None, False
            if startup:
                self._release_orphaned_coordinators()
                if callable(getattr(self.store, "enumerate_workflow_creations", None)):
                    newest_pages = _NEWEST_SCAN_PAGES
            while not self._stop.is_set():
                self._wake.clear()
                self._credit_sleep()
                self._launch_pending()
                if newest_pages:
                    if self._held and first is not None and self._chat_active():
                        yield_began = time.monotonic() if yield_began is None else yield_began
                        left = self.chat_yield_seconds - (time.monotonic() - yield_began)
                        if left > 0:
                            self._wake.wait(self._dispatch_delay(min(left, 1.0)))
                            continue
                    self._launch_pending(fresh_only=True)
                    if self._stop.is_set() or self._dispatch_delay(1.0) == 0:
                        continue
                    yield_began = None
                    newest_pages -= 1
                    try:
                        page = self._newest_scan_page(newest_before)
                    except Exception as error:
                        retry = is_sqlite_busy(error)
                        self._record_failure(None, type(error).__name__, scan_diagnostic=
                            _scan_diagnostic(error, "enumeration", "retry_scan" if retry else "skip_scan"))
                        if retry:
                            self._wake.wait(1.0)
                        else:
                            newest_pages = 0  # The full scan below still finds every workflow.
                    else:
                        self._queue_scanned(page)
                        newest_before = page["next_before"]
                        backlog = newest_before is not None
                        if not backlog:
                            newest_pages = 0
                    if not newest_pages and backlog:
                        next_scans = dict.fromkeys(event_types, time.monotonic() + _STARTUP_GRACE_SECONDS)
                    continue
                event_type = min(event_types, key=next_scans.__getitem__)
                due = time.monotonic() >= next_scans[event_type] and not self._stop.is_set()
                if due and self._held and first is not None and self._chat_active():
                    # The historical first scan yields between pages to a running chat turn (bounded per page).
                    # A newly submitted workflow wakes this wait and launches at the top of the loop.
                    yield_began = time.monotonic() if yield_began is None else yield_began
                    left = self.chat_yield_seconds - (time.monotonic() - yield_began)
                    if left > 0:
                        self._wake.wait(self._dispatch_delay(min(left, 1.0)))
                        continue
                if due:
                    self._launch_pending(fresh_only=True)
                    if self._stop.is_set() or self._dispatch_delay(1.0) == 0:
                        continue
                    yield_began = None
                    read_began = time.monotonic()
                    try:
                        page = self._directory_page(cursors[event_type], 32, event_type, _scan_hints=True)
                    except Exception as error:
                        retry = is_sqlite_busy(error)
                        self._record_failure(None, type(error).__name__, scan_diagnostic=
                            _scan_diagnostic(error, "enumeration", "retry_scan" if retry else "halt"))
                        if not retry:
                            self._halt(dispatcher_failed=True)
                            return
                        # Retry only this observational page after the ordinary
                        # scan delay. Preserve its cursor and every saved effect.
                        next_scans[event_type] = time.monotonic() + 5
                    else:
                        cursors[event_type] = page["next_cursor"] if page["has_more"] else None
                        pause = _BACKLOG_PAGE_SECONDS if backlog and first is not None else 0.25
                        next_scans[event_type] = time.monotonic() + (pause if page["has_more"] else 5)
                        for index, error_type in enumerate(page["failures"]):
                            if self._stop.is_set():
                                break
                            self._launch_pending(fresh_only=True)
                            diagnostics = page.get("failure_details", ())
                            self._record_failure(None, error_type, scan_diagnostic=
                                diagnostics[index] if index < len(diagnostics) else None)
                        queued = self._queue_scanned(page)
                        if first is not None:
                            first["queued"] += queued
                        if first is not None and not self._stop.is_set():
                            first["read_seconds"] += time.monotonic() - read_began
                            first["pages"][event_type] += 1
                            first["streams"] += len(page["items"]) + len(page["failures"])
                            first["unreadable"] += len(page["failures"])
                            if not page["has_more"]:
                                first["ended"].add(event_type)
                            if len(first["ended"]) == len(event_types):
                                self._first_pass_line(first)
                                first = None
                self._launch_pending()
                delay = max(0, min(next_scans.values()) - time.monotonic())
                self._wake.wait(self._dispatch_delay(delay))
        except Exception as error:
            self._failure(None, error)
            self._halt(dispatcher_failed=True)

    @contextmanager
    def _owned(self, lease, workflow_id):
        # H1 factories acquire immediately; __enter__ does not acquire ownership.
        original = None
        try:
            yield lease
        except BaseException as error:
            original = error
            raise
        finally:
            try:
                lease.__exit__(
                    type(original) if original is not None else None,
                    original, original.__traceback__ if original is not None else None,
                )
            except Exception as error:
                self._failure(workflow_id, error, cleanup=True)
                if original is None:
                    raise

    @contextmanager
    def _admitted(self, request, workflow_id):
        guard = GlobalResourceLeaseGuard(self.broker, request)
        receipt = guard.__enter__()
        original = None
        try:
            yield receipt
        except BaseException as error:
            original = error
            raise
        finally:
            try:
                try:
                    guard.__exit__(
                        type(original) if original is not None else None,
                        original,
                        original.__traceback__ if original is not None else None,
                    )
                finally:
                    # Inspect even when guard exit raises or preserves a body error.
                    # Cleanup proof is read-only: never release a second time.
                    # W19.5 review P1-8: retry transient SQLITE_BUSY/SQLITE_LOCKED on the read-only proof so one
                    # busy snapshot does not trip the global cleanup halt after a successful release.
                    view = _retry_resource_cleanup(
                        lambda: self.broker.lease_view(receipt.lease_id)
                    )
                    actual = view.receipt
                    if (view.status not in {"released", "expired", "revoked"}
                            or actual.lease_id != receipt.lease_id
                            or actual.fencing_token != receipt.fencing_token
                            or actual.request.request_id != request.request_id
                            or actual.request.operation_id != request.operation_id
                            or actual.request.workload_id != request.workload_id
                            or actual.request.owner_instance_id != request.owner_instance_id
                            or receipt.request.request_id != request.request_id
                            or receipt.request.operation_id != request.operation_id
                            or receipt.request.workload_id != request.workload_id
                            or receipt.request.owner_instance_id != request.owner_instance_id):
                        raise WorkflowRuntimeCleanupRequired()
            except Exception as error:
                try:
                    self._failure(workflow_id, error, cleanup=True)
                except Exception:
                    # Failure logging must not replace the cleanup or body error.
                    pass
                if original is None:
                    raise

    def _reconcile(self, journal, workflow_id, owner):
        # The caller holds the separate job OS lease throughout this proof and scan.
        driver_lease = journal.execution_lease()
        with self._owned(driver_lease, workflow_id):
            for view in self.broker.active_leases(limit=4096):
                receipt = view.receipt
                request = receipt.request
                if (request.operation_id != journal.operation_id
                        or request.workload_id != "workflow-coordinator"
                        or request.owner_instance_id != owner
                        or request.workload_kind != "system"
                        or request.requested != _RESOURCES
                        or request.requested.provider_slots_by_provider
                        or request.provider_token_budget_by_provider
                        or request.provider_cost_microunits_budget_by_provider
                        or request.exclusive_workspace_ids):
                    continue
                try:
                    # A matching unresolved lease blocks recovery; release does not
                    # settle cleanup_required and must not widen binding authority.
                    if view.status != "active":
                        raise WorkflowRuntimeCleanupRequired()
                    released = self.broker.release(
                        lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                        owner_instance_id=owner, operation_id=journal.operation_id,
                        now_ns=time.time_ns(), reason="runtime_coordinator_recovery",
                    )
                    actual = released.receipt
                    if (released.status not in {"released", "expired", "revoked"}
                            or actual.lease_id != receipt.lease_id
                            or actual.fencing_token != receipt.fencing_token
                            or actual.request.request_id != request.request_id
                            or actual.request.owner_instance_id != owner
                            or actual.request.operation_id != journal.operation_id
                            or actual.request.workload_id != request.workload_id):
                        raise WorkflowRuntimeCleanupRequired()
                except Exception as error:
                    try:
                        self._failure(workflow_id, error, cleanup=True)
                    except Exception:
                        pass
                    raise

    def _drive(self, workflow_id, journal, job):
        from .orchestration_workflow_journal import waiting_for_start, waiting_for_message

        delay_index = 0
        drain_deadline = None
        while not self._stop.is_set():
            job.wake.clear()
            release_seen = self._release_count()
            state = journal.snapshot()
            if not state["run_requests"]:
                return
            # The wall clock may move backward after admission. Release this
            # coordinator rather than sleeping with resources until due again.
            if (waiting_for_start(state, time.time_ns())
                    and not self.nested.expired(state['config'])):
                return
            if (waiting_for_message(state) and self.controller.trigger_message(state) is None
                    and not self.nested.expired(state['config'])):
                return
            public = self.controller.read(workflow_id)
            if public["status"] in _TERMINAL and public["resource_status"] == "clear":
                return
            if (state["desired_control"] == "paused" and public["resource_status"] == "clear"
                    and not self.nested.expired(state["config"])):
                return
            # Never re-enter a supervisor that is still unwinding cancellation.
            # Other terminal, unclean workflows retain their cleanup attempt.
            if not _terminal_draining(state, public):
                self.controller.run(
                    workflow_id=workflow_id,
                    run_id=state["latest_run_request"]["run_id"],
                    cancellation=self.nested.cancellation(state["config"], self._stop),
                )
                state = journal.snapshot()
            if self.nested.cleanup_pending(workflow_id):
                return
            # A child's H1 owner may exit between the returned projection and
            # the cleanup probe. Classify current resource evidence, not the
            # earlier view which still included that finishing descendant.
            result = self.controller.read(workflow_id)
            # Source310b: a `cleanup_required` reading here is read again, on the drain deadline the waits below
            # share, before it is believed. The wait only reads: it runs nothing, releases nothing and admits
            # nothing. A lease that is truly stuck still ends in WorkflowRuntimeCleanupRequired at the deadline.
            rereads = 0
            while _lease_settling(state, result) and not self._stop.is_set():
                if drain_deadline is None:
                    drain_deadline = time.monotonic() + _DRAIN_TIMEOUT_SECONDS
                remaining = drain_deadline - time.monotonic()
                if remaining <= 0:
                    raise WorkflowRuntimeCleanupRequired()
                self._stop.wait(min(_SETTLE_WAITS[min(rereads, len(_SETTLE_WAITS) - 1)], remaining))
                rereads += 1
                state = journal.snapshot()
                result = self.controller.read(workflow_id)
            if _native_cancel_pending(result):
                if result["resource_status"] == "cleanup_required":
                    raise WorkflowRuntimeCleanupRequired()
                if drain_deadline is None:
                    drain_deadline = time.monotonic() + _DRAIN_TIMEOUT_SECONDS
                remaining = drain_deadline - time.monotonic()
                if remaining <= 0:
                    raise WorkflowRuntimeCleanupRequired()
                # Stop intent is durable, but native cancellation has not yet
                # committed. Retry the same control, never admit new work. Share
                # the existing finite cleanup deadline with later drain waits.
                job.wake.wait(min(1, remaining))
                continue
            if _terminal_draining(state, result):
                if drain_deadline is None:
                    drain_deadline = time.monotonic() + _DRAIN_TIMEOUT_SECONDS
                remaining = drain_deadline - time.monotonic()
                if remaining <= 0:
                    raise WorkflowRuntimeCleanupRequired()
                # A short bounded wait observes current exact resource evidence;
                # it never restarts work, releases another owner's lease or
                # publishes completion while that supervisor still owns work.
                job.wake.wait(min(1, remaining))
                continue
            if (result["status"] == "cleanup_required"
                    or result["resource_status"] == "cleanup_required"
                    or (state["status"] in _TERMINAL
                        and result["resource_status"] != "clear")):
                raise WorkflowRuntimeCleanupRequired()
            if result["status"] == "indeterminate":
                raise WorkflowRuntimeIndeterminate()
            if result["status"] in _TERMINAL:
                return
            if result["status"] in {"paused", "waiting_children"}:
                if result["resource_status"] != "clear":
                    raise WorkflowRuntimeCleanupRequired()
                return
            if self._stop.is_set():
                return
            delay = _RESOURCE_WAIT_DELAYS[min(delay_index, len(_RESOURCE_WAIT_DELAYS) - 1)]
            if result["status"] == "waiting_resources" and release_seen is not None:
                if self._wait_for_release(job, release_seen, delay):
                    delay_index = 0  # Room was freed: retry admission promptly.
                    continue
            else:
                job.wake.wait(delay)
            delay_index += 1

    def _release_count(self):
        count = getattr(self.broker, "release_count", None)
        if not callable(count) or not callable(getattr(self.broker, "wait_for_release", None)):
            return None
        try:
            value = count()
        except Exception:
            return None
        return value if type(value) is int else None

    def _wait_for_release(self, job, seen, timeout):
        """Wait for a broker release, a job wake or stop; True only on a release."""
        deadline = time.monotonic() + timeout
        while not self._stop.is_set() and not job.wake.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                current = self.broker.wait_for_release(seen, min(_RELEASE_WAIT_SLICE_SECONDS, remaining))
            except Exception:
                job.wake.wait(remaining)  # Fall back to the plain bounded wait.
                return False
            if current != seen:
                return True
        return False

    def _execution_failed(self, workflow_id, journal, error):
        self._failure(
            workflow_id, error, cleanup=isinstance(error, WorkflowRuntimeCleanupRequired),
        )
        try:
            # Preserve job ownership and exclude a direct controller driver as well.
            with self._owned(journal.execution_lease(), workflow_id):
                state = journal.snapshot()
                if state["status"] in _TERMINAL:
                    return
                if state["desired_control"] == "cancelled":
                    self._halt()
                    return
                self.controller._finish(
                    journal, "blocked", "runtime_error:" + type(error).__name__[:128],
                )
        except Exception as finish_error:
            with self._lock:
                already_quarantined = workflow_id in self._cleanup_workflows
            is_cleanup = isinstance(finish_error, WorkflowRuntimeCleanupRequired) or already_quarantined
            if not already_quarantined:
                self._failure(workflow_id, finish_error, cleanup=is_cleanup)
            if not is_cleanup:
                self._halt()

    def _execute_owned(self, workflow_id, journal, job, owner):
        if "repeat" in journal.snapshot()["config"]:
            try:
                if not self._stop.is_set():
                    state = journal.snapshot()
                    self.controller.run(workflow_id=workflow_id,
                        run_id=(state["latest_run_request"] or {}).get("run_id", "repeat-cleanup"),
                        cancellation=self.nested.cancellation(state["config"], self._stop))
            except HarnessExecutionLeaseUnavailable:
                self._mark_lease_unavailable(workflow_id)
                return
            except Exception as error:
                self._execution_failed(workflow_id, journal, error)
            try:
                self._complete(journal)
            except Exception as error:
                self._failure(workflow_id, error)
            return
        try:
            self._reconcile(journal, workflow_id, owner)
        except HarnessExecutionLeaseUnavailable:
            self._mark_lease_unavailable(workflow_id)
            return
        except Exception as error:
            self._execution_failed(workflow_id, journal, error)
            return
        if self._stop.is_set():
            return
        try:
            state = journal.snapshot()
            if not state["run_requests"] and state["status"] != "cancelled":
                return
            public = self._read(workflow_id)
            terminal_clear = (public["status"] in _TERMINAL
                              and public["resource_status"] == "clear")
            # Completion-only jobs retain OS ownership and never admit native work.
            if not state["run_requests"] and not terminal_clear:
                raise WorkflowRuntimeCleanupRequired()
            paused_clear = (state["desired_control"] == "paused"
                            and public["resource_status"] == "clear"
                            and not self.nested.expired(state["config"]))
            if not terminal_clear and not paused_clear:
                request = GlobalResourceRequest(
                    schema_version=1,
                    request_id="workflow-coordinator-" + uuid.uuid4().hex,
                    operation_id=journal.operation_id,
                    workload_id="workflow-coordinator", workload_kind="system",
                    owner_instance_id=owner, admission_class=AdmissionClass("batch"),
                    requested=ResourceVector(25, 8388608, 0, 0, 0, {}),
                    submitted_at_ns=time.time_ns(),
                    lease_duration_ns=3 * 60 * 60 * 1_000_000_000,
                    priority=100, preemptible=False,
                )
                with self._admitted(request, workflow_id):
                    self._drive(workflow_id, journal, job)
            # H2 has been released before either cleanup verification or notification.
            cleanup_pending = self._cleanup_pending(workflow_id, journal.snapshot())
            public = self._read(workflow_id)
            if public["resource_status"] != "clear" and not cleanup_pending:
                raise WorkflowRuntimeCleanupRequired()
        except GlobalResourceAdmissionDenied:
            with self._lock:
                if (
                    self._state == "running"
                    and not self._stop.is_set()
                    and workflow_id not in self._cleanup_workflows
                    and workflow_id not in self._pending
                ):
                    if getattr(job, "directory_head", None) is None or len(self._deferred) < _PENDING_SCAN_LIMIT:
                        self._deferred[workflow_id] = time.time_ns() + _COORDINATOR_RETRY_DELAY_NS
                    else:
                        job.lease_rejected = True
            return
        except Exception as error:
            self._execution_failed(workflow_id, journal, error)
        try:
            # Notification errors never enter execution failure classification.
            self._complete(journal)
        except Exception as error:
            self._failure(workflow_id, error)

    def _worker(self, workflow_id, job):
        try:
            journal = self.controller._journal(workflow_id)
            suffix = _digest(journal.stream_id)[:32]
            try:
                lease = self.store.acquire_execution_lease("workflow-job-" + suffix)
            except HarnessExecutionLeaseUnavailable:
                self._mark_lease_unavailable(workflow_id)
                return
            with self._owned(lease, workflow_id):
                if not self._stop.is_set():
                    self._execute_owned(
                        workflow_id, journal, job, "workflow-coordinator-" + suffix,
                    )
        except Exception as error:
            # No journal mutation here: ownership may not have been acquired or may
            # already have been released. Execution classification happens inside it.
            with self._lock:
                already_quarantined = workflow_id in self._cleanup_workflows
            is_cleanup = isinstance(error, WorkflowRuntimeCleanupRequired) or already_quarantined
            if not already_quarantined:
                self._failure(workflow_id, error, cleanup=is_cleanup)
            if not is_cleanup:
                self._halt()
        finally:
            finished = getattr(job, "finished", None)
            if finished is not None:
                finished.set()
            self._wake.set()


class WorkflowRuntimeShutdownParticipant:
    participant_id = "activity-orchestration-workflows"

    def __init__(self, runtime: BoundedWorkflowRuntime, *, timeout_seconds=WORKFLOW_SHUTDOWN_TIMEOUT_SECONDS):
        self.runtime = runtime
        self.timeout_seconds = _timeout(timeout_seconds)

    def stop(self):
        result = self.runtime.stop(timeout_seconds=self.timeout_seconds)
        if result["thread_count"] or not result["clean"]:
            # Source158: say what is still running, so the log names the cause. Host-written only: thread names
            # and code places, never workflow content.
            reason = (f"workflow runtime shutdown incomplete: state {result.get('state')}; live threads: "
                      + (", ".join(result.get("live_threads") or ()) or "none")
                      + f"; completion delivery threads: {result['delivery']['thread_count']}")
            error = DistroShutdownIncomplete(reason)
            error.log_safe_reason = reason
            raise error
        return result
