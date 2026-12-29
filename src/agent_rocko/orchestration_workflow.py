"""Bounded, opt-in repair rounds over immutable native operations."""

import hashlib
import json
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from .harness_artifacts import ImmutableHarnessArtifact
from .durable_operation_graph import DurableOperationGraphConflict
from .staged_self_build import AUTHOR_PHASE, COMBINED_PHASE, _candidate_id, validate_build_stages
from .harness_event_store import HarnessExecutionLeaseUnavailable, is_sqlite_busy, operation_stream_id
from .model_request_context import (
    DEFAULT_BYTES_PER_TOKEN, HTTP_STREAM_ALLOWANCE_BYTES,
    bytes_for, estimate_http_context_tokens, packing_http_body, route_bytes_per_token, tokens_for,
)
from .model_provider import review_identities_conflict, review_refusal, shared_review_sign_in
from .model_tool_contracts import ModelToolDefinition
from .mediated_model_tools import (
    DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS,
    MAX_MEDIATED_MODEL_TOTAL_TOOL_CALLS,
    MediatedModelToolTurnRunner, context_encoded, host_feedback_version_for_binding, mediated_model_turn_limit,
)
from .mediated_tool_registry import provider_tool_name
from .orchestration_review import (
    _object as _unique_pairs, _reject_number as _reject_nonfinite, parse_workflow_review,
)
from .workflow_task_requirements import bind_task_request, verify_bound_task_request
from .orchestration_workflow_journal import WorkflowControlPoll, WorkflowJournal, waiting_for_start, waiting_for_message
from .orchestration_workflow_journal import MAX_ROUND_INDEX, round_limit
from .harness_reportable_errors import REPORTABLE, HarnessReportableError, reportable, reportable_reason_code
from .log_failure_note import note_failure
from .orchestration_workflow_plan import (
    CONTEXT_LIMIT, canonical_bytes, evidence_prompt, make_context, normalize_policy,
    plan_sha256, select_repairs,
)

_TERMINAL = {"accepted", "blocked", "cancelled"}
# Source136: a request stops starting workflows after this many finished in a row were blocked the same way.
_REPEATED_FAILURE_STOP = 2
_KEYED_REASONS = ("workload_execution_failed:", "workload_task_timeout:", "review_approved_failed_test:",
                  "test_command_not_runnable:", "test_stage_config_failed:",
                  *(code + ":" for code in REPORTABLE))  # Source281: `<limit>:<workload>`.
# Model or route trouble (busy, unhealthy, marked out, no backup left, no safe receipt) may repeat, since a route can
# free up (auditor 094449 item 3), but the same trouble 3 times in a row stops the request (auditor 115000, Source140).
_WAITING_PREFIX = "model_recovery_blocked:"
_REPEATED_WAITING_STOP = 3
# Source319a (baby step 5, build 2b): the workflow stopped because AR restarted under a running step whose result
# cannot be known. Not a failed attempt at the files, so it stands with model or route trouble in the stops below.
RESTART_REASON = "ar_restarted"


def hold_checks(held, original, entry, clash_findings, test_findings):
    """merge1b (fix 5): the host tests and reviews owed a run, after one round. In a round where a capture met a
    clash, the host tests and reviews that ran were on a copy whose recorded files held marks: they do not count
    against their steps (only the clash findings stand; their reviews are taken out of coverage) and are owed a run.
    A round without a clash that ran one of them pays it. Returns (held, the round's findings, the voided ones)."""
    ran = {row["workload_id"] for row in entry["workloads"]}
    checks = {spec["workload_id"] for spec in original if "test_command" in spec or spec["role"] == "reviewer"}
    if clash_findings:
        return set(held) | (ran & checks), list(clash_findings), ran & checks
    return set(held) - ran, test_findings, set()


def held_round(original, held):
    """merge1b (fix 5): the round that runs the held host tests and reviews again on the copy as it is now, with the
    reviews that depend on a held test (the work they check is frozen, as for a stale review)."""
    tests = {spec["workload_id"] for spec in original if spec["workload_id"] in held and "test_command" in spec}
    # merge1b round 2 (the auditor's way 1): the fabric takes no tests-only round, and an acceptance must rest on a
    # review that saw a valid test, so each review depending on a held test runs with it. A test runs alone (its
    # workers' outputs are frozen); a review waits on this round's tests only.
    chosen = [spec for spec in original if spec["workload_id"] in held
              or (spec["role"] == "reviewer" and tests.intersection(spec["depends_on"]))]
    return [{**spec, "depends_on": [key for key in spec["depends_on"] if key in tests]
             if spec["role"] == "reviewer" else []} for spec in chosen]


def _not_an_attempt(reason) -> bool:
    """A block that says nothing about the work: model or route trouble that may clear, or an AR restart."""
    reason = reason or ""
    return reason.startswith(_WAITING_PREFIX) or reason == RESTART_REASON
# Source231 (auditor 065128 F3): a request stops starting workflows on the same files after this many there in a row
# were blocked, whatever the reasons, with no change accepted to those files since.
_REPEATED_TARGET_STOP = 2
_NATIVE_TERMINAL = {"completed", "failed", "cancelled"}
_WAITING = {"backpressured": "waiting_resources", "pass_limit": "waiting",
            "waiting_children": "waiting_children", "busy": "busy"}
_MISSING_PLAN = "operation has no unique durable execution plan"


def _bounded_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
        raise ValueError("invalid bounded workflow/run ID")
    return value


def _hash(*parts):
    return hashlib.sha256(canonical_bytes(list(parts))).hexdigest()[:32]


class WorkflowStatusBusyError(Exception):
    """A read can be retried; this provides no resource or completion evidence."""


class RepeatedTargetRefused(ValueError):
    """Source243: the repeat cap's stop, typed: its files and blocked reasons travel as fields (auditor 130419)."""

    kind = "repeated_target"

    def __init__(self, message, *, files, reasons):
        super().__init__(message)
        self.files, self.reasons = tuple(files), tuple(reasons)


class NoProgressFollowUpRefused(RepeatedTargetRefused):
    """Source305 (item 4): the last workflow re-checked the work without changing anything and was blocked again."""
    kind = "no_progress_followup"


class _Blocked(Exception):
    def __init__(self, reason, *, restart=None):
        super().__init__(reason)
        self.restart = restart  # Source319a: what a restart's stop tells the lead (_restart_stop).


# Source305: the reasons a workflow's own reviews (or the repair rules after them) block it with.
_REVIEW_BLOCKS = ("review_", "repair_budget_exhausted", "repair_round_guard", "no_progress")


# Source309d: a workflow that reached the round guard while its repairs still made progress hands over to the lead.
# This reason is deliberately outside _REVIEW_BLOCKS: it is not a failed review, so the re-review stop doesn't count it.
HANDOVER = "round_guard_handover"
# Slice 6 fix round B2: the blocked endings that are the workflow's normal course (a handover to the planning agent,
# steering waiting for a review, a predecessor that was cancelled): no failure row.
NORMAL_BLOCKED_REASONS = frozenset({HANDOVER, "steering_requires_review", "predecessor_cancelled"})
HANDOVER_EVENT = "workflow.round_guard.handover"
REVIEW_ROW_EVENT = "workflow.review.row_written"  # sbfix1 (4): a review's row is written once (_record_reviews).
# Source318a (baby step 5, build 2): what the result alone doesn't show, for the lead's completion notice.
JOB_REPORT_EVENT = "workflow.job_report"
CLASH_REASON = "executor_error:capture_clash"  # merge1: a step whose capture met a clash (cli_job_fabric.CAPTURE_CLASH).
MAX_JOB_REPORT_BYTES = 3 * 1024
JOB_REPORT_NOTE = ("AR's own record of this workflow: whether a running job moved its time limit, and each own-tools "
                   "job that was stopped, with the reason and what was kept.")
# Source323a (A5): said in the report's place when it could not be saved or read, instead of saying nothing.
JOB_REPORT_UNAVAILABLE = ("AR's job report for this workflow is not available: AR could not save or read it. Whether a "
                          "job of it was stopped, and what was kept, is in each job's own record, not here.")
JOB_REPORT_READ_WAITS = (0.1, 0.3, 0.6)  # Seconds before each further try of a failed read (a busy record).
MAX_HANDOVER_FINDINGS, MAX_HANDOVER_FILES, MAX_HANDOVER_BYTES = 8, 64, 12 * 1024
HANDOVER_SCAN_SECONDS = 5  # All the copies together. Past it the changed files are "not known".
HANDOVER_NOTE = ("The repair rounds reached the round guard while each round was still making progress. This is a "
                 "hand-over, not a failed review: the work so far is saved. Decide whether a follow-up workflow on "
                 "the open findings is worth starting, and say why if you start one.")


def _finding_key(item):
    return item["workload_id"], item["kind"], item["detail"]


def _shown(key):
    return f"{key[0]}: {key[2]}"[:200]


class _RepairProgress:
    """Source305 (item 4, auditor 110500): with no round cap, repairs go on while each round makes progress.

    A round makes progress when its open blocking findings differ from the last round's and are not more, or when its
    failing test result changed. Two rounds in a row without progress, or a finding coming back after a round fixed it,
    stop the workflow with no_progress. Findings are compared by their exact text (workload, kind, detail), so a
    reworded finding counts as new; the storage guard and the deadline bound that case. A review finding counts as
    fixed only between two rounds whose reviews were read (no failed test in either); a test failure counts as fixed
    when the next round's test passed. Rebuilt from the saved rounds on resume, like the loop itself."""

    def __init__(self):
        self.previous, self.stalled, self.fixed = None, 0, set()
        self.progressed = False  # Source309c: whether the round just checked made progress over the one before.
        self.left_tests = set()  # Source309c: failing-test results this workflow had and moved away from.

    def check(self, findings, test_findings, newest=True):
        tests = frozenset(_finding_key(item) for item in test_findings)
        reviews = frozenset(_finding_key(item) for item in findings) - tests
        returned = sorted((reviews | tests) & self.fixed)
        if returned:
            raise _Blocked("no_progress:finding_returned:" + _shown(returned[0]))
        if self.previous is not None:
            old_reviews, old_tests = self.previous
            if tests != old_tests:
                # Source309c: T1, T2, T1 is a loop, not progress. Without this each change counted, and the loop
                # fed the request's growth until the storage guard.
                # A strict reduction of the round just finished (T1,T2 back to T1) is progress, whatever came before.
                if newest and tests and tests in self.left_tests and not tests < old_tests:
                    raise _Blocked("no_progress:test_returned:" + _shown(sorted(tests)[0]))
                if old_tests:
                    self.left_tests.add(old_tests)
                progressed = True
            elif tests:
                progressed = False  # The same failing test result again.
            else:
                progressed = reviews != old_reviews and len(reviews) <= len(old_reviews)
            if not tests:
                self.fixed |= old_tests
                if not old_tests:
                    self.fixed |= old_reviews - reviews
            self.stalled = 0 if progressed else self.stalled + 1
            self.progressed = progressed
            if self.stalled >= 2:
                raise _Blocked("no_progress:not_reduced:" + _shown(sorted(reviews | tests)[0]))
        self.previous = reviews, tests


MAX_STEP_LEASE_SECONDS = 7 * 24 * 3600  # The broker's own maximum lease.
LEASE_CLOSE_SECONDS = 60


SUGGESTIONS_KEPT = 64  # Source312a: recommendations kept per job; decide_suggestions takes this many in one call.
REVIEW_READ_BUDGET = 512 * 1024  # Bytes of saved reviews one read of a job's recommendations may open.


def stops_not_shown(total, shown):
    """Source327a (item 10): the job report's own line for the stopped jobs it does not list (it lists the newest
    MAX_STOPS_SAID, fewer when the notice is short of room). Before, only the two numbers said so. None when every
    stop is listed."""
    hidden = total - shown
    if hidden <= 0:
        return None
    return {"count": hidden, "line": (
        f"{hidden} earlier stopped job{' of this workflow is' if hidden == 1 else 's of this workflow are'} not "
        f"listed here ({'none is' if shown == 0 else 'only the newest ' + str(shown) + (' is' if shown == 1 else ' are')}"
        "). The reason for each, and what it kept, is in AR's own record of that job.")}


def catch_all_of(snapshot, now_ns=None):
    """Source307a/307b: the workflow's time limit as it stands: when it ends, its seconds, and whether it was set (a
    ceiling) or is the catch-all. The catch-all is max(the start value, the sum of the rounds' frozen extensions)
    (307b, B1). Either way it is counted from the first round, as the run counts it (a repeat series parent, which
    has no rounds, from its start), plus the time spent paused (307b), and never after the campaign's end
    (Source327a: which a running job moves with the workflow's own, below).
    Source317a: plus what running jobs added while their watch vouched for them (a set limit grows this way too: it
    is where the workflow's time starts, not a stop for work that is getting somewhere)."""
    config, rounds = snapshot["config"], snapshot["rounds"]
    seconds = config["policy"]["deadline_seconds"]
    limit_set = config.get("deadline_set", True)
    if not limit_set:
        seconds = max(seconds, sum(row.get("catch_all", {}).get("extension_s", 0) for row in rounds))
    seconds += snapshot.get("job_extension_s", 0)  # Source317a
    paused = snapshot.get("paused_ns", 0)
    if snapshot.get("paused_since_ns") is not None:
        paused += max(0, (time.time_ns() if now_ns is None else now_ns) - snapshot["paused_since_ns"])
    start = rounds[0]["created_at_ns"] if rounds else snapshot["created_at_ns"] if "repeat" in config else None
    # Source327a (item 1): a campaign's end is its first plan's limit counted from the campaign's start. It is a
    # limit like the workflow's own (set by a person or the catch-all), so a running job its watch vouches for moves
    # it by the same seconds, in this workflow's record. Before, it stood: a move of the workflow's limit could not
    # move the nearer campaign end, and the job was cut there.
    campaign = config.get("campaign", {}).get("root", {}).get("deadline_unix_ns")
    if campaign is not None:
        campaign += snapshot.get("job_extension_s", 0) * 1_000_000_000
    ends = [end for end in (start + seconds * 1_000_000_000 + paused if start is not None else None, campaign)
            if end is not None]
    return {"ends_at_ns": min(ends) if ends else None,
            "seconds": seconds, "basis": "set" if limit_set else "start"}


def _cancel_cause(snapshot, cancellation):
    """STEP1-D (F8): who cancelled a workflow, for its cancel-run's end row only (a plain logging value): the caller's
    own signal when it is set (its cause: a host stop, a caller's cancel, a deadline), else the journal's Stop
    (desired_control "cancelled": the person's, or Rocko's control_workflow cancel, which _Cancellation latches as
    user_cancelled), else None. Never raises."""
    try:
        from .model_cancellation import cancellation_cause
        cause = cancellation_cause(cancellation) if cancellation is not None else None
        if cause is not None:
            return cause
        return "user_cancelled" if snapshot.get("desired_control") == "cancelled" else None
    except Exception:
        return None


class _Cancellation:
    def __init__(self, journal, caller, deadline_ns, refresh=None, extend=None):
        self.journal, self.caller, self.deadline_ns = journal, caller, deadline_ns
        self.refresh = refresh  # Source307b: the deadline recomputed from the journal (it only grows).
        # Source317a: `jobs` are the watches of the jobs running under this signal. `extend(seconds, from_end_ns)`
        # writes one move of the limit that ends at from_end_ns and returns (is that move in a record, this
        # workflow's end as its record then has it).
        self.extend = extend
        self.jobs = []
        self._moving = False  # One thread writes a move at a time; the others go on.
        self._move_after = 0.0  # A try is not repeated within a quarter second (the control poll's pace).
        self._hold_until = 0  # Source323a (A4): until when a move being written holds the end it is moving.
        self._stands_at = None  # The end the record refused to move: the limit stands there.
        from .model_call_watch import HardEndGrace
        self.grace = HardEndGrace()  # Source307b: a call streaming at the end gets its quiet window once.
        self.reason = None
        self.control_poll = WorkflowControlPoll()
        self.lock = threading.Lock()
        self._deadline_unread = None  # The error of a failed deadline read, kept under the lock and noted after it.

    @property
    def deadline_unix_ns(self):
        from .model_cancellation import cancellation_deadline_unix_ns
        caller = cancellation_deadline_unix_ns(self.caller)
        return self.deadline_ns if caller is None else min(self.deadline_ns, caller)

    def is_set_now(self):
        """Source339a F5: is_set with a fresh answer, for a look at the door: this workflow's journal is read once, at
        once (WorkflowControlPoll.read_now; the paced poll inside is_set then does not read it again), and the
        caller's own fresh answer is asked when it gives one. Raises when the journal can't be read: for a look at the
        door that is "unknown", not "not stopped". A Stop found is latched as is_set latches it, in its order."""
        with self.lock:
            if self.reason is not None:
                return True
        cancelled = self.control_poll.read_now(self.journal)
        if self.is_set():  # The caller's ordinary answer and the deadline, as before.
            return True
        with self.lock:
            # F6: the caller is asked as is_set asks it (Source323a A4): while a move is being written, a caller
            # whose end has come is not asked (it would latch the end that is being moved).
            writing = self._moving and time.time_ns() < self._hold_until
        fresh = getattr(self.caller, "is_set_now", None)
        if callable(fresh) and not (writing and self._caller_end_came()) and fresh():
            with self.lock:
                if self.reason is None:
                    cause = getattr(self.caller, "reason", None)
                    self.reason = cause if cause in {"workflow_deadline", "application_deadline"} else "caller_cancelled"
            return True
        if cancelled:
            with self.lock:
                if self.reason is None:
                    self.reason = "user_cancelled"
            return True
        return False

    def is_set(self):
        with self.lock:
            if self.reason is not None:
                return True
            move = self._move_due()
        if move is not None:
            self._move(*move)  # Source317a: before the caller is asked (its end is this same limit).
        with self.lock:
            if self.reason is not None:
                return True
            # Source323a (A4): while another thread is writing a move, the end that move is of is not latched here.
            # Before, a second thread asking during the write found the old end passed and the record not yet
            # moved, and ended the workflow under a job its watch vouched for. So during the write: this workflow's
            # own end waits for it, and a caller whose end has come is not asked (it is the same limit, and the
            # caller re-reads when the write is done). A Stop is still seen at once, and a caller whose end has not
            # come is still asked. The wait has an end of its own: a write that never comes back holds the end for
            # at most LEASE_CLOSE_SECONDS past the end it was moving; after that the end is latched as before.
            writing = self._moving and time.time_ns() < self._hold_until
            if (self.caller is not None and not (writing and self._caller_end_came())
                    and self.caller.is_set()):
                cause = getattr(self.caller, "reason", None)
                self.reason = cause if cause in {"workflow_deadline", "application_deadline"} else "caller_cancelled"
            elif (not writing and time.time_ns() >= self.deadline_ns and not self._grew()
                  and not self.grace.holds()):
                self.reason = "workflow_deadline"
            elif self.control_poll.is_cancelled(self.journal):
                self.reason = "user_cancelled"
            stopped = self.reason is not None
            unread, self._deadline_unread = self._deadline_unread, None
        if unread is not None:
            note_failure("workflow.deadline_read_failed",
                         "The workflow's moved time limit could not be read; the saved limit stands.",
                         component="orchestration_workflow", error=unread, code="deadline_unreadable")
        return stopped

    def _caller_end_came(self):
        """Source323a (A4): whether the caller's own end has come (it has none, or it cannot be read: no)."""
        from .model_cancellation import cancellation_deadline_unix_ns
        try:
            end = cancellation_deadline_unix_ns(self.caller)
        except ValueError:
            return False
        return end is not None and time.time_ns() >= end

    def _grew(self):
        """Source307b: at the cached deadline, read the journal once: a round prepared or a pause since may have moved
        it. A failed read keeps the cached deadline (fails closed)."""
        if self.refresh is None:
            return False
        try:
            fresh = self.refresh()
        except Exception as noted:
            self._deadline_unread = noted  # Only called with self.lock held: noted by the caller after it.
            return False
        if fresh is None or fresh <= self.deadline_ns:
            return False
        self.deadline_ns = fresh
        return time.time_ns() < fresh

    def _move_due(self):
        """Source317a (TRIAL17B: this limit cut a job its watch saw as model_active). Called with the lock held. From
        a minute before the step's end (the minute a lease keeps to close; the end is this workflow's limit or a
        nearer one of its caller's), a running job its watch vouches for moves that end by one watch period: the
        watch vouches a period at a time. Returns (seconds, the end to move), or None when the end stands: no such
        job, no way to write, a move already being written, or an end the record has refused to move."""
        if not self.jobs or self.extend is None or self._moving:
            return None
        try:
            end = self.deadline_unix_ns
        except ValueError:
            return None
        if (end == self._stands_at or time.time_ns() < end - LEASE_CLOSE_SECONDS * 1_000_000_000
                or time.monotonic() < self._move_after):
            return None
        self.jobs = [watch for watch in self.jobs if not watch.finished]
        watch = next((watch for watch in self.jobs if watch.vouched()), None)
        if watch is None:
            return None
        self._moving = True
        self._hold_until = end + int(LEASE_CLOSE_SECONDS * 1_000_000_000)  # Source323a (A4)
        return int(watch.limits.ceiling_seconds), end

    def _move(self, seconds, from_end_ns):
        """Source317a: write the move, with the lock not held (a busy record can take seconds; a Stop and the watch's
        own check must not wait behind it). Whether it moved is taken from what the write returns, never from a
        later read. A write or read that fails is tried again a quarter second later, for as long as the old end
        has not come; a move the record refused is not tried again for that end. A move that is in the record is
        written once (the record names it by the end it moved), so trying again only reads."""
        recorded = own_end = None
        try:
            recorded, own_end = self.extend(seconds, from_end_ns)
        except Exception as noted:
            if not (isinstance(noted, HarnessExecutionLeaseUnavailable) or is_sqlite_busy(noted)):  # A busy record is retried.
                note_failure("workflow.job_limit_move_failed",
                             "A running job's time-limit move could not be written; it is tried again until the old end.",
                             component="orchestration_workflow", error=noted, code="limit_move_unwritten")
        with self.lock:
            self._moving = False
            self._move_after = time.monotonic() + 0.25
            if recorded is None:
                return
            if not recorded:
                self._stands_at = from_end_ns
                return
            if own_end is not None and own_end > self.deadline_ns:
                self.deadline_ns = own_end
        refresh = getattr(self.caller, "refresh_now", None)
        if refresh is not None:
            try:
                refresh()  # The caller's end follows the same records: it re-reads now, so the lease can follow.
            except Exception as refresh_noted:
                if not (isinstance(refresh_noted, HarnessExecutionLeaseUnavailable) or is_sqlite_busy(refresh_noted)):
                    note_failure("workflow.caller_end_read_failed",
                                 "The caller's end could not be re-read after a time-limit move; it follows later.",
                                 component="orchestration_workflow", error=refresh_noted, code="caller_end_unreadable")

    def refresh_now(self):
        refresh = getattr(self.caller, "refresh_now", None)
        if refresh is not None:
            refresh()
        with self.lock:
            self._grew()
            unread, self._deadline_unread = self._deadline_unread, None
        if unread is not None:
            note_failure("workflow.deadline_read_failed",
                         "The workflow's moved time limit could not be read; the saved limit stands.",
                         component="orchestration_workflow", error=unread, code="deadline_unreadable")

    def attach_watch(self, watch):
        from .model_call_watch import attach_watch
        if hasattr(watch, "vouched"):  # Source317a: a job's watch. The grace below reads a call's watch only.
            with self.lock:
                self.jobs = [*(known for known in self.jobs if not known.finished and known is not watch), watch]
        else:
            self.grace.attach_watch(watch)
        attach_watch(self.caller, watch)


CURRENT_WORKFLOW_CONTEXT_VERSION = 20  # Source257: run_tests wording follows the tools; a no-change round ends.


def _round_test_sources(fabric, original, saved, operation_id):
    """Source257: the source each host test stage ran on in this round's operation, from its verified record."""
    from .workflow_test_stage import is_test_stage, verified_result
    outputs = saved.get("outputs") or {}
    found = {}
    for spec in original:
        receipt = outputs.get(spec["workload_id"])
        if not is_test_stage(spec) or not isinstance(receipt, dict) or receipt.get("operation_id") != operation_id:
            continue
        result = verified_result(fabric, receipt)
        # Source258: with a generate step, the editor's tree without the generated files, so generated content that
        # changes every run (a timestamp) can't hide a round that changed nothing.
        source = None if result is None else result.get("generated_from_sha256", result.get("source_sha256"))
        if isinstance(source, str):
            found[spec["workload_id"]] = source
    return found


class OrchestrationWorkflowController:
    def __init__(self, fabric):
        self.fabric = fabric
        self.session = fabric._operation_authority("workflow-controller").session
        self._observed = OrderedDict()
        self._stage_memo = OrderedDict()  # Source295: immutable saved model evidence -> who ran a stage.
        self._extension_tried = set()  # Source309c: (workflow, round) whose progress this process already offered.
        self._lock = threading.Lock()
        self._create_locks_guard = threading.Lock()
        self._create_locks = {}  # Wave 19: workflow_id -> [lock, holders]; a key leaves with its last holder.
        self.delivery_journal = None
        from .workflow_campaigns import WorkflowCampaigns
        self.campaigns = WorkflowCampaigns(self)
        from .workflow_failure_recovery import WorkflowFailureRecovery
        self.failure_recovery = WorkflowFailureRecovery(self)

    @contextmanager
    def _workflow_create_lock(self, workflow_id):
        """Wave 19: serialize creates of one workflow_id in this process, so a second create re-reads the first's
        saved workflow and is refused before reserve_workflow instead of spending a second continuation slot."""
        guard = self.__dict__.setdefault('_create_locks_guard', threading.Lock())  # object.__new__ test doubles.
        locks = self.__dict__.setdefault('_create_locks', {})
        with guard:
            entry = locks.setdefault(workflow_id, [threading.Lock(), 0])
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with guard:
                entry[1] -= 1
                if entry[1] == 0:
                    del locks[workflow_id]

    def _journal(self, workflow_id):
        return WorkflowJournal(self.fabric.event_store, self.fabric.artifact_store,
                               session=self.session, workflow_id=_bounded_id(workflow_id))

    def _validate_task_budgets(self, specs, policy, limit_set=True):
        explicit = [spec['task_budget_seconds'] for spec in specs if 'task_budget_seconds' in spec]
        if not explicit:
            return
        # Source307b: only a set limit bounds a step here; on the catch-all a step's budget is capped at run time by
        # what is left and by its lease, which each round sizes to the catch-all (A1).
        if limit_set and max(explicit) > policy['deadline_seconds']:
            raise ValueError('A phase task budget cannot exceed the workflow deadline')

    def _artifact(self, ref):
        return self.fabric.artifact_store.read(ImmutableHarnessArtifact(**dict(ref)))

    def _text_artifact(self, ref):
        return self._artifact(ref).decode("utf-8")

    def _sealed_candidate_id_from_output(self, mapping, wid) -> str | None:
        from .self_build_workspace import SelfBuildWorkspaceError

        self_build = getattr(self.fabric, "self_build", None)
        if not isinstance(mapping, dict) or self_build is None:
            return None
        row = mapping.get(wid)
        art = row.get("artifact") if isinstance(row, dict) else None
        size = art.get("size_bytes") if isinstance(art, dict) else None
        if type(size) is not int or not 1 <= size <= 65536:
            return None
        try:
            raw = self._artifact(art)
            if len(raw) > 65536:
                return None
            content = raw.decode("utf-8").strip()
            lines = content.split("\n")
            opener = lines[0].strip()
            if len(lines) >= 3 and lines[-1].strip() == "```" and (
                opener == "```" or opener.lower() == "```json"
            ):
                content = "\n".join(lines[1:-1])
            parsed = json.loads(content, object_pairs_hook=_unique_pairs, parse_constant=_reject_nonfinite)
            cid = parsed.get("candidate_id") if type(parsed) is dict else None
            if isinstance(cid, str) and 1 <= len(cid) <= 256:
                self_build.candidate(cid)
                return cid
        except SelfBuildWorkspaceError as exc:
            note_failure("workflow.sealed_candidate_read_failed",
                         "A workflow output's sealed candidate could not be read; "
                         "the immutable-candidate check treats it as unreadable.",
                         component="orchestration_workflow", error=exc, code="sealed_candidate_unreadable",
                         correlation={"workload_id": wid}, log=getattr(self.fabric, "operation_log", None))
            return None
        except (LookupError, OSError, RecursionError, TypeError, ValueError):
            return None
        return None

    def _fingerprint(self, owner, specs, *, recovery_workflow_id=None, resolved_routes=None, seen=None):
        capsules = self.fabric._validated_operation_capsules(owner, specs)
        participants = {s["capsule_id"] for s in specs}
        self.fabric._validate_operation_session_policies(capsules, specs)
        used = {owner} | participants
        bindings = []
        routes = {}
        for spec in specs:
            capsule = capsules[spec["capsule_id"]]
            key = (capsule.capsule_id, spec['role'])
            if 'test_command' in spec:
                from .workflow_test_stage import policy_binding
                binding = policy_binding(self.fabric, capsule, spec)
                _, manifest = self.fabric._recursive_tool_manifest(capsule, binding)
                bindings.append({'workload_id': spec['workload_id'], 'execution_kind': 'workspace_test',
                                 'binding': binding.as_dict(), 'manifest': manifest})
                continue
            if key not in routes:
                routes[key] = self.failure_recovery.inspection_route(recovery_workflow_id, capsule, spec['role'],
                    dispatch_id="workflow-binding-" + _hash(owner, spec["workload_id"]), seen=seen)
            binding = self.fabric._recursive_routing_binding(
                capsule, spec["routing_phase"], spec["role"], route=routes[key],
                review_contract=(
                    "orchestration.v2" if spec["role"] == "reviewer" else None
                ))
            _, manifest = self.fabric._recursive_tool_manifest(capsule, binding)
            if ('task_budget_seconds' in spec
                    and not self.fabric._recursive_has_executable_tools(manifest)):
                raise ValueError('task_budget_seconds requires a mediated model phase with executable tools: '
                                 f"workload {spec['workload_id']} has no tools here, so remove it")
            bindings.append({"workload_id": spec["workload_id"],
                             "binding": binding.as_dict(), "manifest": manifest})
        if resolved_routes is not None:
            resolved_routes.update(routes)
        return hashlib.sha256(canonical_bytes({
            "original_workloads": specs,
            "capsules": {key: capsules[key].as_dict() for key in sorted(used)},
            "bindings": bindings,
            "routing_policy": self.fabric.harness.runtime.routing_policy.policy_sha256,
        })).hexdigest()

    def _config_fingerprint(self, owner, specs, policy, *, workflow_id=None, resolved_routes=None, seen=None):
        original = self._fingerprint(owner, specs,
            recovery_workflow_id=workflow_id if policy.get('failure_recovery') is not None else None,
            resolved_routes=resolved_routes, seen=seen)
        if policy.get('failure_recovery') is None:
            return original
        backups = self.failure_recovery.authority(owner, specs, policy)
        return hashlib.sha256(canonical_bytes({'original':original, 'backups':backups})).hexdigest()

    def _check_authority(self, config):
        try:
            self.campaigns.validate_workflow(config)
            current = self._config_fingerprint(config["owner_capsule_id"], config["original_workloads"], config['policy'],
                workflow_id=config['workflow_id'])
            verify_bound_task_request(self.fabric, self.delivery_journal, config)
            if 'project_evidence' in config:
                from .workflow_project_evidence import verify
                verify(self, owner=config['owner_capsule_id'], reference=config['project_evidence'])
        except HarnessExecutionLeaseUnavailable:
            raise
        except (ValueError, LookupError, PermissionError, RuntimeError) as exc:
            raise _Blocked("authority_unavailable:" + str(exc)[:200]) from exc
        if current != config["authority_fingerprint"]:
            raise _Blocked("authority_changed")

    @staticmethod
    def _primary_review_independence(specs, routes):
        """Compare known primary pairs without resolving routes again or calling models."""
        from .workflow_failure_recovery import reviewed_authors
        by_id = {spec['workload_id']: spec for spec in specs}
        identities = {}
        conflicts, unavailable = [], []
        conflict_count = unavailable_count = checked = 0

        def identity(spec):
            key = (spec['capsule_id'], spec['role'])
            if key not in identities:
                try:
                    identities[key] = routes[key].review_identity
                except ValueError:
                    identities[key] = None
            return identities[key]

        for reviewer in specs:
            if reviewer['role'] != 'reviewer':
                continue
            # A host test runs no model: compare with the model work it tests.
            for dependency in reviewed_authors(reviewer['depends_on'], by_id):
                checked += 1
                author, review = identity(by_id[dependency]), identity(reviewer)
                row = {'workload_id': dependency, 'reviewer_workload_id': reviewer['workload_id']}
                if author is None or review is None:
                    unavailable_count += 1
                    if len(unavailable) < 16:
                        unavailable.append(row)
                elif review_identities_conflict(author, review):
                    conflict_count += 1
                    if len(conflicts) < 16:
                        conflicts.append(row)
        return {'status': 'conflicts' if conflict_count else 'unavailable' if unavailable_count
                else 'compatible' if checked else 'not_required',
                'basis': 'current_primary_routes', 'checked_pair_count': checked,
                'conflict_count': conflict_count, 'conflicts': conflicts,
                'unavailable_pair_count': unavailable_count, 'unavailable_pairs': unavailable,
                'details_truncated': conflict_count > len(conflicts) or unavailable_count > len(unavailable)}

    def _reviewer_conflict_text(self, pair, specs, routes, policy):
        """Source308a: the refusal for a reviewer on its author's model names that model and up to 5 connected routes
        on another one, so the lead can change it instead of retrying the same plan."""
        by_id = {spec['workload_id']: spec for spec in specs}
        author, reviewer = by_id[pair['workload_id']], by_id[pair['reviewer_workload_id']]
        shared = routes[(author['capsule_id'], author['role'])]
        reviewer_route = routes[(reviewer['capsule_id'], reviewer['role'])]
        antigravity_conflict = (
            shared.review_identity[1][0] == reviewer_route.review_identity[1][0] == "google.antigravity-cli"
        )
        if shared_review_sign_in(shared.review_identity, reviewer_route.review_identity) and not antigravity_conflict:
            return "reviewer_not_independent: " + review_refusal(shared.review_identity, reviewer_route.review_identity)
        from .workflow_failure_recovery import reviewed_authors
        authors = []  # every author this reviewer reviews: a listed route must differ from all of them
        for wid in reviewed_authors(reviewer['depends_on'], by_id):
            try:
                authors.append(routes[(by_id[wid]['capsule_id'], by_id[wid]['role'])].review_identity)
            except (KeyError, ValueError):
                continue  # no stable identity: create refuses that pair on its own
        from .workflow_failure_recovery import DEFAULT_RECOVERY
        minimum = (policy.get('failure_recovery') or DEFAULT_RECOVERY)['minimum_context_tokens']
        others = self._independent_reviewer_routes(reviewer, authors, minimum)
        if antigravity_conflict:
            text = (
                f"reviewer_not_independent: reviewer {pair['reviewer_workload_id']} ({reviewer_route.model}) "
                f"cannot review {pair['workload_id']} ({shared.model}): "
                f"{review_refusal(shared.review_identity, reviewer_route.review_identity)} "
            )
        else:
            text = (f"reviewer_not_independent: reviewer {pair['reviewer_workload_id']} uses the same model "
                    f"({shared.model}) as {pair['workload_id']}. ")
        if others:
            text += ("Connected routes on another model: " + ", ".join(f"{ref} ({model})" for ref, model in others)
                     + f". Move the reviewer's agent to one: read application.orchestrators.read with "
                     f"action=model_selection and capsule_id={reviewer['capsule_id']}, then call "
                     "application.orchestrators.manage with action=model_select, that capsule_id, the chosen "
                     "model_route_ref, the returned graph_revision as expected_graph_revision, capsule_revision as "
                     "expected_capsule_revision and observed_at_ns, and a unique command_id. Or choose a reviewer "
                     "agent already on one. ")
        elif antigravity_conflict:
            text += ("No connected route on another independent Antigravity model family or provider; "
                     "add one or run without a separate reviewer. ")
        else:
            text += ("No connected route on another model; add one or run without a separate reviewer. ")
        return text + "No workflow was queued and no provider was called."

    def _independent_reviewer_routes(self, reviewer, author_identities, minimum_context_tokens, limit=5):
        """Source308a: connected routes the reviewer's agent could take, on a model other than its authors': each
        selectable for the reviewer role now (published, healthy, the route's privacy kept, at least the context
        recovery requires to pick this reviewer's backup) and identified as create identifies routes, with no provider
        call. At most `limit`; any route that can't be read is skipped."""
        from .model_route_selection import AgentToolsUnsupported, require_agent_tool_support, select_model_route
        resolver = self.fabric.model_route_execution_resolver
        if resolver is None:
            return []
        try:
            inventory = resolver.configured_model_routes()
            reader = getattr(resolver, 'route_statuses', None)
            statuses = reader() if callable(reader) else []
            capsule = {c.capsule_id: c for c in self.fabric.agent_graph.snapshot().capsules}[reviewer['capsule_id']]
        except Exception as noted:
            note_failure("workflow.reviewer_routes_read_failed",
                         "The route list, route status or reviewer record could not be read; no route is suggested.",
                         component="orchestration_workflow", error=noted, code="routes_unreadable")
            return []
        current = capsule.model_route_ref or 'model-route:reviewer'
        current_row = next((row for row in inventory if row.get('route_ref') == current), {})
        privacy = 'remote_allowed' if current_row.get('privacy') == 'remote_allowed' else 'local_only'
        found = []
        for row in inventory:
            ref = row['route_ref']
            try:
                require_agent_tool_support(row, capsule.capability_ids)
                if select_model_route({'candidate_route_refs': [ref], 'role': 'reviewer', 'privacy': privacy,
                                       'minimum_context_tokens': minimum_context_tokens},
                                      routes=inventory, statuses=statuses)['selected_route_ref'] != ref:
                    continue
                if ref.startswith('model-route:lmstudio/'):
                    # Resolving an LM Studio route inspects the instance through its SDK. A refusal makes no
                    # provider call, so judge it from the manager's own record; none means skip it.
                    reader = getattr(resolver, 'lmstudio_recorded_route', None)
                    route = reader(ref) if callable(reader) else None
                    if route is None:
                        continue
                else:
                    route = self.failure_recovery.inspection_route(
                        None, replace(capsule, model_route_ref=ref), 'reviewer', dispatch_id='reviewer-independence')
                if any(review_identities_conflict(author, route.review_identity) for author in author_identities):
                    continue
            except Exception as route_noted:
                if not isinstance(route_noted, AgentToolsUnsupported):  # A route without agent tools is simply not offered.
                    note_failure("workflow.reviewer_route_inspect_failed",
                                 "One route could not be inspected; it is left out of the suggested routes.",
                                 component="orchestration_workflow", error=route_noted, code="route_not_inspected",
                                 correlation={"route_ref": ref})
                continue
            found.append((ref, route.model_key or route.model))  # an LM Studio instance shows its model
            if len(found) == limit:
                break
        return found

    def preview_context(self, *, owner_capsule_id, workloads, policy=None, revision_source=None,
                        _continuation=None, project_evidence=None, _project_evidence_context=None):
        """Read-only planning evidence; creation still performs its real admission."""
        if revision_source is not None:
            from .workflow_revisions import bind_revision_source
            workloads, _ = bind_revision_source(self, workflow_id=None, owner=owner_capsule_id,
                workloads=workloads, source=revision_source, existing=None)
        specs = list(self.fabric._normalize_workload_specs(workloads))
        validate_build_stages(specs)
        plan_sha256(specs)
        if len(specs) > 64:
            raise ValueError("workflow workload limit exceeded")
        recovery = self.failure_recovery.preview(owner_capsule_id, specs, policy)
        routes = {}
        config = {"workflow_id": "context-preview",
                  "owner_capsule_id": owner_capsule_id, "original_workloads": specs,
                  "policy": normalize_policy(policy or {}), "context_version": CURRENT_WORKFLOW_CONTEXT_VERSION}
        self._validate_task_budgets(specs, config['policy'], 'deadline_seconds' in (policy or {}))
        if project_evidence is not None:
            from .workflow_project_evidence import bind
            config['project_evidence'] = bind(self, owner=owner_capsule_id, requested=project_evidence,
                context=_project_evidence_context, continuation=_continuation)
        read_artifact = self._text_artifact
        if _continuation is not None:
            from .workflow_task_requirements import preview_task_request
            reference, prompt = preview_task_request(self.fabric, self.delivery_journal, _continuation)
            if reference is not None:
                config['original_request'] = reference
                def read_artifact(artifact):
                    return prompt if artifact == reference['artifact'] else self._text_artifact(artifact)
        rows = self._validate_initial_context(config, preview=True,
            resolved_routes=routes, read_artifact=read_artifact, continuation=_continuation)
        workers = [spec for spec in specs if spec['role'] == 'worker']
        reviewers = [spec for spec in specs if spec['role'] == 'reviewer']
        review_counts = {spec['workload_id']: 0 for spec in workers}
        for reviewer in reviewers:
            for dependency in reviewer['depends_on']:
                review_counts[dependency] += 1
        return {"workloads": rows, "recovery": recovery,
            "plan_shape": {
                "worker_assignments": len(workers),
                "reviewer_assignments": len(reviewers),
                "review_dependency_pairs": sum(review_counts.values()),
                "workers_with_multiple_reviewers": sum(count > 1 for count in review_counts.values()),
                "initial_assignments": len(specs),
                "basis": "Initial planned assignments, not model-call counts or a latency estimate. "
                    "An assignment may require several calls. Repairs/retries add work; "
                    "reused evidence or an early failure can skip assignments. "
                    "Multiple reviews may be intentional; no plan is changed automatically.",
            },
            "review_independence": self._primary_review_independence(specs, routes),
            **({'project_evidence': config['project_evidence']} if 'project_evidence' in config else {}),
            "workflow_created": False, "provider_called": False,
            "guidance": "Check tool_access before assigning work: capability grants alone do not expose tools. "
                "Check execution_limits too: each phase with executable mediated tools has a "
                f"default {DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS}-second total budget across all model calls and tools. "
                "An explicitly supplied task_budget_seconds changes that phase's total budget; "
                "a larger per-call timeout or workflow deadline alone do not extend it. "
                "Workflow deadlines, cancellation and resource leases may stop work sooner. "
                "Initial resource admission wait counts against the workflow deadline, before the phase budget starts. "
                "Time in line for a busy model slot does not consume the phase budget; model calls, "
                "provider retry waits and tool execution do. The workflow deadline keeps running. "
                "Check configured_route_capacity when present: max_workers is a workflow-wide upper "
                "bound, not extra per-route capacity. Use genuine worker prerequisites, not fake "
                "ordering edges. Reviewers cannot depend on other reviewers. Resource admission "
                "enforces route limits; independent assignments do not need ordering edges just "
                "to share a single-slot route. Lower max_workers only to deliberately cap total "
                "concurrency: max_workers=1 also serializes workers on other routes. "
                "Admission can still block for unavailable resources; waiting for admission "
                "does not extend the workflow deadline. "
                "This snapshot reserves nothing. Check plan_shape before committing the workflow: "
                "related outputs can share one independent reviewer that depends "
                "directly on every worker it checks. Preserve full evidence coverage and distinct "
                "review responsibilities where needed; fewer assignments alone do not prove speed "
                "or quality. Create the same dependency graph you previewed, or preview the changed plan. "
                "Direct and CLI-owned phases still use their provider and parent limits. "
                "For Codex and Grok CLI routes, max_output_tokens is a requested target, not a "
                "hard native generation cap passed by AR. Grok uses an explicit native turn cap "
                "only when configured; otherwise its CLI default applies. Claude SDK passes the "
                "output-token setting and permits at most one native response for plain output, "
                "or two when its structured formatter is needed. Native responses are not AR "
                "tool rounds. A requested allowance does not establish a provider minimum; "
                "do not infer identical token enforcement or native turn floors across routes. "
                "Primary worker/reviewer models must differ; creation rejects known conflicts. "
                "Review still checks the actual saved author after execution. Older unfinished runs "
                "with a same-model reviewer or a managed local author missing its stable identity stop safely at review. "
                "A phase with no executable tools can only analyze supplied or dependency evidence; "
                "workflows do not automatically inspect repository files. Check repository_file_reads "
                "for assigned-workspace source access through operation.repository-tool.worker/reviewer. "
                "For owned-copy reads use operation.application-service.worker with workspaces.read. "
                "A supplied file path does not project that file into the native CLI working directory; "
                "provide a permitted AR read path with the matching phase or exact source evidence, not a summary. "
                "Use minimum_input_tokens and maximum_initial_output_tokens to choose an explicit "
                "max_output_tokens. Completion allowance includes model reasoning. Leave room for tools "
                "and later results; the maximum is not a recommended default. New API-based tool runs may "
                "lower the reply ceiling to retain complete fresh evidence, while preserving a usable reply allowance. "
                "Check evidence_capacity.available_result_bytes at your requested reply ceiling: "
                "initial prompt fit does not mean full files or multiple pages fit on later turns. "
                "That capacity includes assembled copy context, required tool/archive schemas, and "
                "canonical request/grant context when original_request_included is true, plus the "
                "mandatory initial-turn host note. Optional "
                "schemas, later calls/receipts/feedback and dependency evidence need additional room. "
                "If file results exceed it, lower the reply ceiling or read narrow relevant regions; "
                "do not repeatedly page whole files with a large unused reply reserve. "
                "Without an owned task origin the preview excludes its request/grant overhead. "
                "The request's brief is counted as it stands now: a brief given at creation or by later "
                "steering can add up to about 700 tokens, and the real admission at each call still enforces the limit. "
                "CLI-owned context is not estimated here. Actual creation and every inference still "
                "enforce their full context limits; this preview grants no admission or resources."}

    def _validate_initial_context(self, config, *, preview=False, resolved_routes=None,
                                  read_artifact=None, continuation=None):
        """Reject an impossible first API request before reserving a workflow.

        This is a minimum, not a promise that future tool results fit. Dependent
        workloads remain checked at execution when their real evidence exists.
        Existing workflows retain their original requests and recovery policy.
        """
        from .mediated_tool_builtin import tool_discovery_version_for_binding
        specs = config["original_workloads"]
        from .workflow_workspace_scopes import validate_assignments
        validate_assignments(self.fabric, config)
        capsules = self.fabric._validated_operation_capsules(config["owner_capsule_id"], specs)
        if preview:
            self.fabric._validate_operation_session_policies(capsules, specs)
        from .workflow_campaigns import initial_workloads
        context = make_context(config["workflow_id"], 0, specs, config.get("campaign", {}).get("prior_outputs", {}), [],
                               original_request=config.get("original_request"), inbox_input=config.get("inbox_input"), project_evidence=config.get("project_evidence"), context_version=config.get("context_version"))
        def read_initial_sources(receipt, *, include_failure_details=False, workflow_context=None):
            # Admission has no prepared consumer round yet. Only a campaign's
            # explicitly frozen output is available, as a direct source bundle.
            from .workflow_public_source_evidence import public_source_evidence
            plan = self.fabric._operation_plan(receipt['operation_id'])
            if (context['prior_outputs'].get(receipt['workload_id']) != receipt
                    or plan['owner_capsule_id'] != config['owner_capsule_id']
                    or (plan.get('workflow_context') or {}).get('workflow_id') == config['workflow_id']):
                raise ValueError('Initial public source evidence failed verification')
            return public_source_evidence(self.fabric, receipt, include_failure_details=include_failure_details)
        rows = []
        route_capacities = {}
        if preview:
            reader = getattr(self.fabric.model_route_execution_resolver, "configured_model_routes", None)
            if callable(reader):
                route_capacities = {item["route_ref"]: item["capacity"] for item in reader()
                                    if type(item.get("capacity")) is int and item["capacity"] > 0}
        for spec in initial_workloads(config):
            from .workflow_test_stage import has_dependent_host_test
            host_test_scheduled = has_dependent_host_test(spec, config['original_workloads'])
            row = {"workload_id": spec["workload_id"], "requested_output_tokens": spec["max_output_tokens"]}
            rows.append(row)
            if preview and spec['workload_id'] in config['policy'].get('file_scopes', {}):
                from .workflow_workspace_scopes import sizing_preview
                row['assignment_size'] = sizing_preview(self.fabric, config, spec)
            if 'test_command' in spec:
                from .workflow_test_stage import preflight
                row.update(execution_kind='workspace_test', model_call=False,
                    status='host_test', command=spec['test_command'], requested_output_tokens=None,
                    workspace_permission=preflight(self.fabric, spec, config.get('original_request'), preview=preview))
                continue
            public_research_limit = None
            if spec['routing_phase'] == 'operation.public-research.worker':
                original = config.get('original_request')
                if preview and original is None:
                    row['public_research_permission'] = {'state': 'original_request_required'}
                else:
                    authority = self.fabric.task_execution_authority
                    if authority is None:
                        raise PermissionError('Public research task permissions are unavailable')
                    research_budget = authority.preflight_public_research(original)
                    public_research_limit = authority.public_research_context(original)
                    if preview:
                        row['public_research_permission'] = {'state': 'available_at_preview', **research_budget}
            creative_effect_grant = None
            from .workflow_creative_effects import (
                CREATIVE_EFFECT_TOOL_IDS,
                creative_effect_grant_context,
                is_creative_effect_stage,
                preflight_creative_effect,
            )
            if is_creative_effect_stage(spec):
                original = config.get('original_request')
                if preview and original is None:
                    row['creative_effect_permission'] = {'state': 'original_request_required'}
                else:
                    creative_budget = preflight_creative_effect(self.fabric, original, require_remaining=True)
                    creative_effect_grant = creative_effect_grant_context(self.fabric, original)
                    if preview:
                        row['creative_effect_permission'] = {'state': 'available_at_preview', **creative_budget}
            capsule = capsules[spec["capsule_id"]]
            provider = None
            if spec.get('reasoning_effort') is not None:
                provider = self.fabric._capsule_model_executor(capsule, role=spec['role'],
                    dispatch_id=self.fabric._model_dispatch_id('workflow-thinking-preflight', config['workflow_id'], spec['workload_id']))
                from .model_thinking import honours, sendable_effort
                if not honours(provider, sendable_effort(provider, spec['reasoning_effort'])):  # thinkfit1: or a load that honours it
                    raise ValueError('reasoning_effort requires a local route that honours it: a Rocko-owned local '
                                     'HTTP route, or a load whose thinking check found a way to send it')
            workspace_task = None
            workspace_task_loaded = False
            review_contract = "orchestration.v2" if spec["role"] == "reviewer" else None
            if preview:
                if capsule.model_route_ref in route_capacities:
                    row["configured_route_capacity"] = route_capacities[capsule.model_route_ref]
                provider = self.fabric._capsule_model_executor(capsule, role=spec["role"],
                    dispatch_id=self.fabric._model_dispatch_id("workflow-context-preview", config["workflow_id"], spec["workload_id"]))
                if resolved_routes is not None:
                    resolved_routes[(capsule.capsule_id, spec['role'])] = provider.route
                binding = self.fabric._recursive_routing_binding(capsule, spec["routing_phase"], spec["role"],
                    provider=provider, review_contract=review_contract)
                if tool_discovery_version_for_binding(binding) >= 56:
                    workspace_task = (self.fabric.task_workspace_authority.assignment_context(
                        capsule.capsule_id, context.get('original_request'))
                        if self.fabric.task_workspace_authority is not None else None)
                    workspace_task_loaded = True
                _, manifest = self.fabric._recursive_tool_manifest(capsule, binding, workspace_task=workspace_task,
                    host_test_scheduled=host_test_scheduled)
                count = sum(tool["tool_id"] not in {"tool.catalog_page", "tool.schema"} for tool in manifest["tools"])
                row["routing_phase"] = spec["routing_phase"]
                mediated = self.fabric._recursive_has_executable_tools(manifest)
                if 'task_budget_seconds' in spec and not mediated:
                    raise ValueError('task_budget_seconds requires a mediated model phase with executable tools: '
                                     f"workload {spec['workload_id']} has no tools here, so remove it")
                row["execution_limits"] = {
                    "model_turns": mediated_model_turn_limit(binding) if mediated else None,
                    "mediated_task_budget_seconds": (
                        spec.get('task_budget_seconds', DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS) if mediated else None),
                    "budget_scope": "all_model_calls_and_tools" if mediated else "provider_and_parent_limits",
                }
                row["tool_access"] = {
                    "mediated_executable_tools": mediated,
                    "mediated_tool_count": count,
                    "repository_file_reads": any(
                        tool["tool_id"] == "repository.read_range" for tool in manifest["tools"]),
                    "native_tools": "cli_owned_not_inspected" if getattr(provider, "native_tool_owner", False) else "none",
                    "automatic_repository_inspection": False,
                }
                if tool_discovery_version_for_binding(binding) >= 56:
                    row["tool_access"]["canonical_workspace_task_attached"] = workspace_task is not None
                if host_test_scheduled and tool_discovery_version_for_binding(binding) >= 71:
                    row['tool_access']['test_execution'] = 'dependent_host_stage'
                if preview and spec['routing_phase'] == 'operation.public-research.worker':
                    # Source203: the manifest above refuses a research worker without network capacity; state what
                    # the host checked, so a planner can verify it instead of guessing.
                    governor = self.fabric.harness.runtime.resource_governor if self.fabric.harness else None
                    resources = None if governor is None else governor.phase_resources.get('worker')
                    if resources is not None:
                        row['tool_access']['public_research'] = {
                            'tools': sorted(tool['tool_id'] for tool in manifest['tools']
                                            if tool['tool_id'] in ('web.search', 'web.read_page')),
                            'worker_network_bytes_per_second': {
                                'receive': resources.network_receive_bytes_per_second,
                                'send': resources.network_send_bytes_per_second},
                            'network_capacity': 'checked; reserved when the worker is admitted'}
                if preview and is_creative_effect_stage(spec):
                    row['tool_access']['creative_effect'] = {
                        'tools': sorted(tool['tool_id'] for tool in manifest['tools']
                                        if tool['tool_id'] in CREATIVE_EFFECT_TOOL_IDS),
                        'requires_active_full_auto_grant': True,
                    }
            if preview and not getattr(provider, "native_tool_owner", False):
                capacity = getattr(provider, "context_tokens", None)
                if type(capacity) is int and capacity > 0:
                    # The route's loaded limit is known even before dependency
                    # evidence exists. It does not establish prompt fit.
                    row["context_tokens"] = capacity
            if spec["depends_on"]:
                row["status"] = "dependent_evidence_pending"
                continue
            if provider is None:
                provider = self.fabric._capsule_model_executor(capsule, role=spec["role"],
                    dispatch_id=self.fabric._model_dispatch_id("workflow-context-preview", config["workflow_id"], spec["workload_id"]))
            capacity = getattr(provider, "context_tokens", None)
            if getattr(provider, "native_tool_owner", False) or capacity is None:
                row["status"] = "cli_owned" if getattr(provider, "native_tool_owner", False) else "context_unknown"
                continue  # CLI-owned context has its own admission boundary.
            from .workspace_session_bindings import capsule_workspace_context
            from .project_guidance import read_project_guidance
            if not workspace_task_loaded:
                workspace_task = (self.fabric.task_workspace_authority.assignment_context(
                    capsule.capsule_id, context.get('original_request'))
                    if self.fabric.task_workspace_authority is not None else None)
            if spec['workload_id'] in config['policy'].get('file_scopes', {}):
                from .workflow_workspace_scopes import narrow_assignment
                workspace_task = narrow_assignment(workspace_task, config['policy']['file_scopes'][spec['workload_id']])
            prompt, _ = evidence_prompt(spec, {}, context, read_artifact=read_artifact or self._text_artifact,
                context_tokens=capacity,
                read_public_sources=read_initial_sources,
                read_observations=self._observation_evidence,
                workspace_copy=capsule_workspace_context(self.fabric, capsule.capsule_id),
                project_guidance=read_project_guidance(self.fabric, capsule.capsule_id),  # Source221
                workspace_task=workspace_task, public_research_limit=public_research_limit,
                creative_effect_grant=creative_effect_grant)
            from .workflow_workspace_review import guidance
            prompt = guidance(config, spec) + prompt
            if preview:
                # The text a step is given as it starts, from the function that gives it (Source312a).
                prompt += self.fabric._step_start_text(spec, None, preview=True, continuation=continuation)
            _, request, routed = self.fabric.harness.runtime._recursive_model_request(
                operation_id="workflow-context-preview", workload_id=spec["workload_id"], attempt=1,
                role=spec["role"], routing_phase=spec["routing_phase"], prompt=prompt,
                max_output_tokens=spec["max_output_tokens"], stream=True,
                reasoning_effort=spec.get("reasoning_effort"),
                system_context=self.fabric._capsule_system_context(capsule), executor=provider,
                review_contract=review_contract)
            registry, manifest = self.fabric._recursive_tool_manifest(capsule, routed.binding, workspace_task=workspace_task,
                host_test_scheduled=host_test_scheduled)
            required = []
            host_note_bytes = 0
            if self.fabric._recursive_has_executable_tools(manifest):
                from .mediated_context_rollover import CURRENT_CONTEXT_VERSION
                from .workspace_task_tools import workspace_task_tool_preferences, workspace_task_tool_prerequisites
                turn_limits = {'feedback_version': host_feedback_version_for_binding(routed.binding)}
                budget = SimpleNamespace(feedback_started_ns=0,
                    deadline_ns=spec.get('task_budget_seconds', DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS) * 10**9,
                    feedback_parent_deadline_ns=config['policy']['deadline_seconds'] * 10**9)
                note = MediatedModelToolTurnRunner._execution_host_note(turn_limits,
                    1, mediated_model_turn_limit(routed.binding), MAX_MEDIATED_MODEL_TOTAL_TOOL_CALLS,
                    budget, [], CURRENT_CONTEXT_VERSION, request_target={
                        'provider_id': provider.route.provider_id, 'requested_model': provider.route.model})
                preferences = workspace_task_tool_preferences(workspace_task,
                    discovery_version=tool_discovery_version_for_binding(routed.binding),
                    visible_tool_ids=tuple(tool['tool_id'] for tool in manifest['tools']))
                if preferences is not None:
                    note = MediatedModelToolTurnRunner._discovery_host_note(note)
                host_note_bytes = len(context_encoded([note.as_dict()]))
                prerequisites = workspace_task_tool_prerequisites(workspace_task,
                    discovery_version=tool_discovery_version_for_binding(routed.binding),
                    visible_tool_ids=tuple(tool['tool_id'] for tool in manifest['tools']))
                mandatory = {"tool.catalog_page", "tool.schema", *prerequisites}
                for tool in manifest["tools"]:
                    if tool["tool_id"] in mandatory:
                        schema = registry.schema(tool["tool_id"], routed.binding)
                        required.append(ModelToolDefinition(
                            provider_tool_name(tool["tool_id"], catalog_sha256=manifest["catalog_sha256"]),
                            schema["description"], schema["argument_schema"], strict=False))
            rate = route_bytes_per_token(provider.route, getattr(provider, "limits_scope", None))
            wire_allowance = 0 if rate == DEFAULT_BYTES_PER_TOKEN else HTTP_STREAM_ALLOWANCE_BYTES

            raw = packing_http_body(provider.route, replace(request, tools=tuple(required)),
                                    wire_allowance=wire_allowance)
            # Round the separately serialized mandatory cue conservatively,
            # just as the runtime subtracts it from its message budget.
            minimum = (estimate_http_context_tokens(raw, request.max_output_tokens, bytes_per_token=rate)
                       + tokens_for(host_note_bytes, rate))
            headroom = max(0, capacity - (minimum - request.max_output_tokens))
            row.update(status="estimated", context_tokens=capacity,
                minimum_input_tokens=minimum - request.max_output_tokens,
                maximum_initial_output_tokens=headroom, minimum_total_tokens=minimum,
                fits_initial_minimum=minimum <= capacity)
            if preview:
                from .mediated_context_rollover import CURRENT_CONTEXT_VERSION, READ_TOOL_NAME
                from .mediated_context_tools import context_read_definitions
                evidence_tools = list(required)
                if self.fabric._recursive_has_executable_tools(manifest):
                    reader = context_read_definitions()[CURRENT_CONTEXT_VERSION]
                    evidence_tools.append(ModelToolDefinition(READ_TOOL_NAME, reader.description,
                        reader.as_dict()['argument_schema'], strict=False))
                evidence_request = replace(request, tools=tuple(evidence_tools))
                wire_bytes = len(packing_http_body(provider.route, evidence_request,
                                                   wire_allowance=wire_allowance)) + host_note_bytes
                from .model_provider import MAX_MODEL_REQUEST_BYTES
                from .model_request_context import HTTP_CONTEXT_OVERHEAD_TOKENS
                available = max(0, min(MAX_MODEL_REQUEST_BYTES,
                    bytes_for(capacity - request.max_output_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS, rate)) - wire_bytes)
                row['evidence_capacity'] = {
                    'available_result_bytes': available,
                    'estimated_result_tokens': tokens_for(available, rate, round_up=False),
                    'requested_reply_tokens': request.max_output_tokens,
                    'assembled_request_bytes': wire_bytes,
                    'host_note_bytes': host_note_bytes,
                    'host_note_basis': 'initial_turn_default_task_budget',
                    'original_request_included': 'original_request' in config,
                    'workspace_grant_included': workspace_task is not None,
                    'basis': 'assembled_initial_request_with_required_archive_schemas_and_host_note',
                    'future_dependencies_included': False,
                }
                if 'assignment_size' in row:
                    size = row['assignment_size']
                    size['all_source_within_initial_result_room'] = size['source_bytes'] <= available
                    size['warning'] = (
                        'Raw source exceeds initial result room: narrow the assignment or reply reserve before running.'
                        if size['source_bytes'] > available else
                        'Raw source fits the initial estimate; JSON framing and later tool evidence still need room.')
            if minimum > capacity and not preview:
                raise ValueError(
                    f"Workload {spec['workload_id']} cannot fit its initial API context: "
                    f"at least {minimum} estimated tokens required, route capacity {capacity}, "
                    f"requested answer {request.max_output_tokens}. At most about {headroom} "
                    "tokens remain for an answer before optional tools or later results. "
                    "Reduce max_output_tokens or narrow the assignment, or explicitly choose a larger context. "
                    "No workflow was queued and no provider was called.")
        return rows

    def create(self, *, owner_capsule_id, **options):
        """Wave 19: create (or exactly replay) a workflow while its owner's admission is held. A retiring owner is
        refused before anything is read or reserved, an archived one before a new workflow reserves continuation
        capacity, and retire_capsules sees the owner busy until the journal is written. Creates of one workflow_id
        run one at a time, from the saved-workflow read through journal.create."""
        admit = getattr(self.fabric, "_admit_capsules", None)
        # A campaign version's own child create takes the workflow lock (it re-enters create), so this level does not.
        serial = (nullcontext() if options.get('campaign') is not None
                  else self._workflow_create_lock(options.get('workflow_id')))
        with nullcontext() if not callable(admit) else admit((owner_capsule_id,), refuse_archived=False), serial:
            return self._create(owner_capsule_id=owner_capsule_id, **options)

    def _create(self, *, workflow_id, owner_capsule_id, workloads, policy, command_id,
               _continuation=None, repeat=None, _repeat_parent=None, _inbox_input=None,
               revision_source=None, campaign=None, _campaign_binding=None,
               project_evidence=None, _project_evidence_context=None, _deadline_set=None,
               _follow_up_reason=None, _follow_up_suggestion=None):
        if project_evidence is not None and any(value is not None for value in
                (repeat, _repeat_parent, _inbox_input)):
            raise ValueError('Project evidence requires a single explicitly reviewed workflow')
        if campaign is not None:
            if any(value is not None for value in (repeat, _repeat_parent, _inbox_input, revision_source, _campaign_binding)):
                raise ValueError("campaign versions cannot also be repeats or linked revisions")
            return self.campaigns.create_version(workflow_id=workflow_id, owner_capsule_id=owner_capsule_id,
                workloads=workloads, policy=policy, command_id=command_id, campaign=campaign, continuation=_continuation,
                project_evidence=project_evidence, project_evidence_context=_project_evidence_context,
                follow_up_reason=_follow_up_reason)
        from .workflow_repetitions import validate_repeat
        repeat = validate_repeat(repeat)
        if (repeat is not None or _repeat_parent is not None) and _continuation is None:
            raise ValueError("repeated workflows require the original task continuation budget")
        if repeat is not None and _repeat_parent is not None:
            raise ValueError("repetitions cannot themselves repeat")
        journal = self._journal(workflow_id)
        existing = journal._read()
        if existing is None:
            archived = getattr(self.fabric, "_capsule_archived", None)
            if callable(archived) and archived(owner_capsule_id):
                raise self.fabric._retiring_error()  # Wave 19: before reserve_workflow can spend a slot.
        revision_receipt = None
        if revision_source is not None:
            from .workflow_revisions import bind_revision_source
            if repeat is not None or _repeat_parent is not None:
                raise ValueError('A revised plan must be a single explicitly reviewed run')
            workloads, revision_receipt = bind_revision_source(self, workflow_id=workflow_id,
                owner=owner_capsule_id, workloads=workloads, source=revision_source, existing=existing)
        original = list(self.fabric._normalize_workload_specs(workloads))
        validate_build_stages(original)
        plan_sha256(original)
        if len(original) > 64:
            raise ValueError("workflow workload limit exceeded")
        normalized_policy = normalize_policy(policy)
        if existing is not None and 'max_repair_rounds' not in policy:
            # Source305: an exact create replay of a workflow made while 2 was the default keeps its saved setting.
            normalized_policy['max_repair_rounds'] = existing['config']['policy']['max_repair_rounds']
        limit_set = (existing['config'].get('deadline_set', True) if existing is not None
                     else self._deadline_set(policy, normalized_policy, _deadline_set, revision_receipt))
        self._validate_task_budgets(original, normalized_policy, limit_set)
        routes = {} if existing is None else None
        # R5 (auditor review): the rows are saved only when recovery is on, the only time they are read.
        seen = {} if existing is None and normalized_policy.get('failure_recovery') is not None else None
        config = {"workflow_id": workflow_id, "owner_capsule_id": owner_capsule_id,
                  "original_workloads": original, "policy": normalized_policy,
                  "authority_fingerprint": self._config_fingerprint(owner_capsule_id, original, normalized_policy,
                                                                    resolved_routes=routes, seen=seen)}
        # Source330a (decision 1): a new workflow saves the routes its fingerprint was made with, so a step whose
        # route goes away before its first call can still be checked and moved. An exact create replay keeps what
        # was saved; an older workflow has no such record and behaves as before.
        from .workflow_failure_recovery import SAVED_ROUTES_KEY
        if seen is not None:
            config[SAVED_ROUTES_KEY] = [seen[key] for key in sorted(seen)]
        elif existing is not None and SAVED_ROUTES_KEY in existing['config']:
            config[SAVED_ROUTES_KEY] = existing['config'][SAVED_ROUTES_KEY]
        # Persist prompt semantics for fresh workflows; exact create replays of
        # old workflows retain their saved context format without migration.
        if existing is None:
            config['context_version'] = CURRENT_WORKFLOW_CONTEXT_VERSION
        elif 'context_version' in existing['config']:
            config['context_version'] = existing['config']['context_version']
        # Source307a: a time limit given by the lead or the person is a ceiling; the default is the catch-all's start
        # value (307b sizes it from the work). An older workflow has no mark: its saved value stays a ceiling.
        if existing is None:
            config['deadline_set'] = limit_set
        elif 'deadline_set' in existing['config']:
            config['deadline_set'] = existing['config']['deadline_set']
        # Source309a: follow-up work started by itself carries why; an exact create replay keeps what was saved.
        if existing is None and _follow_up_reason is not None:
            config['follow_up'] = {'reason': _follow_up_reason,
                                   **({} if _follow_up_suggestion is None else {'suggestion_id': _follow_up_suggestion})}
        elif existing is not None and 'follow_up' in existing['config']:
            config['follow_up'] = existing['config']['follow_up']
        if _campaign_binding is not None:
            config["campaign"] = _campaign_binding
        if existing is None:
            from .workflow_campaigns import initial_workloads
            # Reused campaign outputs retain their already-reviewed identity;
            # only pairs executing in this version use today's primary routes.
            independence = self._primary_review_independence(initial_workloads(config), routes)
            if independence['conflict_count']:
                pair = independence['conflicts'][0]
                raise ValueError(self._reviewer_conflict_text(pair, initial_workloads(config), routes,
                                                              config['policy']))
            if independence['unavailable_pair_count']:
                raise ValueError("review_identity_unavailable: a primary pair lacks a stable model identity; "
                                 "select current model routes. No workflow was queued and no provider was called.")
        if project_evidence is not None:
            from .workflow_project_evidence import bind
            config['project_evidence'] = bind(self, owner=owner_capsule_id, requested=project_evidence,
                context=_project_evidence_context, continuation=_continuation, existing=existing)
        if revision_receipt is not None:
            config['revision_source'] = revision_receipt
        if repeat is not None:
            if (repeat["count"] - 1) * repeat["interval_seconds"] >= config["policy"]["deadline_seconds"]:
                raise ValueError("repetition intervals do not fit within the workflow deadline")
            config["repeat"] = repeat
            if "inbox" in repeat:
                self.fabric._workflow_repetitions.inbox._access({"config": config})
        if _repeat_parent is not None:
            config["repeat_parent"] = dict(_repeat_parent)
        if _inbox_input is not None:
            from .workflow_inbox import validate_inbox_input
            if _repeat_parent is None or repeat is not None:
                raise ValueError("inbox inputs require a series-owned occurrence")
            config["inbox_input"] = validate_inbox_input(_inbox_input)
        if _continuation is not None:
            if self.delivery_journal is None:
                raise RuntimeError("workflow completion delivery is not composed")
            # The intent is part of creation, so historical workflows cannot be
            # enrolled accidentally by a later restart or duplicate create call.
            if existing is not None and "completion_delivery" not in existing["config"]:
                raise ValueError("existing workflow has no completion delivery intent")
            if existing is not None:
                # Source303: the id belongs to another request's workflow. Refuse before reserve_workflow, so this
                # request's root never lists that workflow (its blocks would count here) or spends a slot on it.
                root = (self.delivery_journal.root_id(_continuation["origin"])
                        if _continuation.get("origin") is not None else _continuation.get("root_id"))
                if existing["config"]["completion_delivery"].get("root_id") != root:
                    raise ValueError(f"workflow_id {workflow_id!r} belongs to earlier work, so nothing was reserved "
                                     "or created. Use a new workflow_id (with start_change, a new project name).")
            # Old durable configurations keep their exact evidence prompts. New
            # task roots and descendants share immutable canonical request bytes.
            if existing is None or 'original_request' in existing['config']:
                original_request = bind_task_request(self.fabric, self.delivery_journal, _continuation)
                if original_request is not None:
                    config['original_request'] = original_request
            if existing is None:
                self._validate_initial_context(config)
                if _continuation.get("parent") is None:
                    self._refuse_repeated_target(_continuation, config)
                    self._refuse_progressless_rereview(_continuation)
                    self._refuse_repeated_failure(_continuation)
                from .workflow_delivery_journal import validate_parent_workload
                self._fit_saved_routes(config, {"schema_version": 1, "root_id": (
                    self.delivery_journal.root_id(_continuation["origin"]) if _continuation.get("origin") is not None
                    else _continuation.get("root_id")), **({"parent": validate_parent_workload(_continuation["parent"])}
                                                         if _continuation.get("parent") is not None else {})})
                self._check_journal_owner(journal, owner_capsule_id)
            config["completion_delivery"] = self.delivery_journal.reserve_workflow(
                config, **_continuation,
            )
            if existing is None:
                # Wave 19: bound only once the reservation succeeded, so a refused one never strands the route.
                self._settle_journal_owner(journal, owner_capsule_id)
        elif existing is None:
            self._validate_initial_context(config)
            self._fit_saved_routes(config)
            self._settle_journal_owner(journal, owner_capsule_id)
        journal.create(config, command_id=command_id, created_at_ns=time.time_ns())
        return self.read(workflow_id)

    def _check_journal_owner(self, journal, owner_capsule_id):
        """Wave 19: before reserve_workflow can spend a slot, refuse (read-only, nothing bound) a journal stream
        _settle_journal_owner would refuse: bound to another owner, claimed for core work, or tombstoned."""
        check_wf = getattr(self.fabric, "_check_workflow_branch", None)
        if callable(check_wf):
            check_wf(journal.stream_id, owner_capsule_id, journal.workflow_id)
            return
        check = getattr(self.fabric, "_check_owner_branch", None)
        if callable(check):
            check(journal.stream_id, owner_capsule_id)

    def _settle_journal_owner(self, journal, owner_capsule_id):
        """Wave 19: settle a new workflow journal stream's ownership after every validation (and after a continuation's
        reserve_workflow succeeded) and before its first event: a branch owner's journal is routed to its branch file
        and a core-owned workflow gets its own per-workflow branch DB (delivery and round operation streams follow it
        there), while a stream bound to another owner or tombstoned is refused."""
        bind_wf = getattr(self.fabric, "_bind_workflow_branch", None)
        if callable(bind_wf):
            bind_wf(journal.stream_id, owner_capsule_id, journal.workflow_id)
            return
        bind = getattr(self.fabric, "_bind_owner_branch", None)
        if callable(bind):
            bind(journal.stream_id, owner_capsule_id)

    @staticmethod
    def _fit_saved_routes(config, delivery=None):
        """R5 (auditor review): the saved routes are never the reason a create is refused. When the config with them is
        over the journal's limit and without them is not, the workflow is saved without them, and it then behaves as a
        workflow made before Source330a. `delivery`: the completion intent the saved config will also hold (it is
        added after the reservation, which records the config's hash, so this runs before it)."""
        from .orchestration_workflow_journal import MAX_WORKFLOW_CONFIG_BYTES, _json
        from .workflow_failure_recovery import SAVED_ROUTES_KEY
        if SAVED_ROUTES_KEY not in config:
            return
        extra = {} if delivery is None else {"completion_delivery": delivery}
        if (len(_json({**config, **extra})) > MAX_WORKFLOW_CONFIG_BYTES
                and len(_json({**{k: v for k, v in config.items() if k != SAVED_ROUTES_KEY}, **extra}))
                <= MAX_WORKFLOW_CONFIG_BYTES):
            del config[SAVED_ROUTES_KEY]

    def control(self, *, workflow_id, action, command_id):
        journal = self._journal(workflow_id)
        journal.control(action, command_id=command_id)
        snapshot = journal.snapshot()
        repetitions = getattr(self.fabric, "_workflow_repetitions", None)
        if repetitions is not None and "repeat" in snapshot["config"]:
            repetitions.sync_controls(snapshot)
        if snapshot["desired_control"] == "cancelled":
            self._cancel_current(snapshot)
            nested = getattr(self.fabric, "_nested_workflows", None)
            if nested is not None:
                nested.control_children(snapshot["config"])
        else:
            self._sync_pause_control(journal)
        return self.read(workflow_id)

    def _sync_pause_control(self, journal):
        """Apply durable pause/resume intent to admission in the current round.

        A pause lets already-running work settle. It prevents the supervisor
        from admitting dependent work; cancellation remains a separate control.
        Re-reading after one optimistic revision conflict is safe for these
        idempotent controls and never repeats a model or tool effect.
        """
        for attempt in range(2):
            snapshot = journal.snapshot()
            if snapshot['status'] in _TERMINAL or snapshot['desired_control'] == 'cancelled':
                return
            entry, saved = self._current_operation(snapshot)
            if saved is None or saved['operation']['status'] in _NATIVE_TERMINAL:
                return
            desired = snapshot['desired_control']
            current = saved['operation']['status']
            if desired == current or (desired == 'active' and current != 'paused'):
                return
            self._validate_cancel_plan(snapshot, entry)
            try:
                self.fabric.control_operation(operation_id=entry['operation_id'],
                    action='pause' if desired == 'paused' else 'resume',
                    command_id='workflow-control-' + _hash(snapshot['workflow_id'],
                        snapshot['revision'], entry['operation_id'], desired))
                return
            except HarnessExecutionLeaseUnavailable:
                raise
            except DurableOperationGraphConflict:
                if attempt:
                    raise

    def _failure_signature(self, snapshot):
        """How a blocked workflow failed, without the stage names the model chose (Source136), and how far it got:
        the number of its last round's workloads that completed (Source144)."""
        reason = snapshot["reason"] or ""
        kind = reason.split(":", 1)[0] if reason.startswith(_KEYED_REASONS) else reason
        failures, completed = (), 0
        if snapshot["rounds"]:
            saved = self._saved(snapshot["rounds"][-1]["operation_id"])
            if saved is not None:
                workloads = saved["operation"]["workloads"]
                failures = tuple(sorted({str(w.get("failure_reason")) for w in workloads if w.get("state") == "failed"}))
                completed = sum(1 for w in workloads if w.get("state") == "completed")
        return kind, failures, completed

    def _finished_in_request(self, continuation):
        """This request's finished top-level workflows, newest first."""
        root_id = (self.delivery_journal.root_id(continuation["origin"])
                   if continuation.get("origin") is not None else continuation.get("root_id"))
        if root_id is None:
            return
        try:
            state = self.delivery_journal.root(root_id)
        except KeyError:
            return
        for workflow_id, row in reversed(list(state["workflows"].items())):
            if "parent" in row:
                continue
            try:
                snapshot = self._journal(workflow_id).snapshot()
            except KeyError:
                continue
            if snapshot["status"] in _TERMINAL:
                yield snapshot

    def _refuse_repeated_target(self, continuation, config):
        """Source231: refuse a third workflow on the same files when the last two there were blocked.

        Proof 4: blocked, blocked (different reasons), then a stub was accepted. An accepted workflow on these files is
        progress. A cancel, or model/route trouble that may clear (auditor 094449), neither counts nor resets.
        Source246 (auditor S4): counted per file. Blocks on a.py and on b.py don't stop a workflow on both, and an
        acceptance on a.py clears a.py only."""
        target = {path for paths in config["policy"].get("file_scopes", {}).values() for path in paths}
        if not target:
            return
        accepted, counts, blocked = set(), {}, []  # Newest first: a file accepted since its blocks made progress.
        for snapshot in self._finished_in_request(continuation):
            scopes = snapshot["config"]["policy"].get("file_scopes", {})
            shared = target.intersection(path for paths in scopes.values() for path in paths) - accepted
            if not shared:
                continue
            if snapshot["status"] == "accepted":
                accepted |= shared
            else:
                reason = snapshot["reason"] or "none recorded"
                if snapshot["status"] != "blocked" or _not_an_attempt(reason):
                    continue
                blocked.append((shared, reason.split(":", 1)[0]))
                for path in shared:
                    counts[path] = counts.get(path, 0) + 1
            if all(path in accepted or counts.get(path, 0) >= _REPEATED_TARGET_STOP for path in target):
                break  # Every file is settled; older workflows can't change the answer.
        files = sorted(path for path, count in counts.items() if count >= _REPEATED_TARGET_STOP)
        if not files:
            return
        stopped = [item for item in blocked if item[0].intersection(files)]
        shown = ", ".join(files[:6]) + (f" and {len(files) - 6} more" if len(files) > 6 else "")
        raise RepeatedTargetRefused(
            f"repeated_target: the last {len(stopped)} workflows for this request on {shown} were blocked "
            f"({'; '.join(item[1] for item in stopped)}), and no change to those files was accepted since. "
            "A third would repeat the attempt, so none was queued. Tell the user what blocked them and stop; "
            "a new message from them can start again.", files=files, reasons=[item[1] for item in stopped])

    def _refuse_progressless_rereview(self, continuation):
        """Source305 (item 4, auditor design): a follow-up is refused when the last one made no progress.

        A workflow that edits nothing, run after a block and blocked again by its reviews, made none unless something
        changed since:
        its failed test result, or the project revision its evidence names (the brief joins this with item 1). Counted
        as the repeated-target stop counts: a cancel, or model/route trouble that may clear, neither counts nor resets.
        An editing workflow is left to the per-file repeated-target stop.

        OW33: an author workflow that sealed a candidate not named by the workflow before it did make progress, so
        it is not refused. A seal counts only when its saved proposal verifiably binds to that round; anything
        unreadable in the earlier workflow is unsure and never lets a follow-up through on that basis."""
        counted = []
        for snapshot in self._finished_in_request(continuation):
            if snapshot["status"] == "cancelled" or _not_an_attempt(snapshot["reason"]):
                continue
            counted.append(snapshot)
            if len(counted) == 2:
                break
        if len(counted) < 2 or any(snapshot["status"] != "blocked" for snapshot in counted):
            return
        last, before = counted
        # A workflow that failed in execution is left to the repeated-failure stop, which counts getting further.
        if not (last["reason"] or "").startswith(_REVIEW_BLOCKS):
            return
        if any(last["config"]["policy"].get("file_scopes", {}).values()):
            return
        sealed_last, sealed_before = self._sealed_candidates(last), self._sealed_candidates(before)
        if not sealed_before.unsure and (sealed_last.seals - sealed_before.referenced):
            return
        if (last["config"].get("project_evidence", {}).get("selection")
                != before["config"].get("project_evidence", {}).get("selection")):
            return
        results = [self._test_result(snapshot) for snapshot in counted]
        if None in results or results[0] != results[1]:
            return
        reasons = [(snapshot["reason"] or "none recorded").split(":", 1)[0] for snapshot in counted]
        raise NoProgressFollowUpRefused(
            "no_progress_followup: the last workflow for this request re-checked the work without changing it and "
            f"was blocked again ({'; '.join(reasons)}); its test result and project are as they were after the block "
            "before it. Another would repeat it, so none was queued. Tell the user what blocked them and stop; a new "
            "message from them can start again.", files=[], reasons=reasons)

    def _sealed_candidates(self, snapshot):
        """OW33: (seals, referenced, unsure) over the author/combined workloads of a finished workflow's final round.

        A seal is a candidate its handoff names whose journal reads and whose saved proposal binds to this round,
        workload and capsule. A candidate whose proposal has no ownership record here, or binds to another
        operation, is referenced only (a confirmed foreign candidate). Anything else unreadable makes it unsure.
        Never raises."""
        from .self_build_workspace import SelfBuildProposalReferenceError, SelfBuildWorkspaceError
        seals, referenced, state = set(), set(), {"unsure": False}
        unreadable = (KeyError, ValueError, UnicodeDecodeError, TypeError, AttributeError, OSError, LookupError,
                      SelfBuildWorkspaceError)

        def unsure(noted):
            state["unsure"] = True
            note_failure("workflow.sealed_candidate_read_failed",
                         "A finished workflow's candidate handoff could not be read; the no-progress stop does not let a follow-up through on a new candidate.",
                         component="orchestration_workflow", error=noted, code="sealed_candidate_unreadable",
                         correlation={"workflow_id": snapshot.get("workflow_id")})

        try:
            if snapshot["rounds"]:
                operation_id = snapshot["rounds"][-1]["operation_id"]
                saved = self._saved(operation_id)
                if saved is None:
                    state["unsure"] = True
                else:
                    for receipt in list(saved["outputs"].values()):
                        try:
                            if not isinstance(receipt, dict) or not isinstance(receipt.get("routing_phase"), str):
                                raise TypeError("malformed workflow output receipt")
                            phase = receipt["routing_phase"]
                            if phase not in (AUTHOR_PHASE, COMBINED_PHASE):
                                continue
                            workload_id, capsule_id = receipt["workload_id"], receipt["capsule_id"]
                            content = self.fabric.artifact_store.read(
                                ImmutableHarnessArtifact(**receipt["artifact"])).decode("utf-8")
                            candidate_id = _candidate_id(content, combined=phase == COMBINED_PHASE)
                            referenced.add(candidate_id)
                            journal = self.fabric.self_build.candidate(candidate_id)
                            try:
                                proposal = self.fabric.self_build.saved_proposal(
                                    journal["request_sha256"], request_operation_id=operation_id,
                                    request_workload_id=workload_id, proposer_capsule_id=capsule_id)
                            except SelfBuildProposalReferenceError:
                                continue  # No ownership record for this round: confirmed foreign.
                            if proposal["operation_id"] == journal["operation_id"]:
                                seals.add(candidate_id)
                        except unreadable as noted:
                            unsure(noted)
        except unreadable as noted:
            unsure(noted)
        return SimpleNamespace(seals=frozenset(seals), referenced=frozenset(referenced | seals),
                               unsure=state["unsure"])

    def _test_result(self, snapshot):
        """Source305: a finished workflow's failed host tests in its last round, without the stage names the model
        chose. None when they can't be read, so an unreadable result never stops a follow-up."""
        if not snapshot["rounds"]:
            return frozenset()
        saved = self._saved(snapshot["rounds"][-1]["operation_id"])
        if saved is None:
            return None
        from .workflow_test_stage import FAILED_REASON, failure_detail, verified_result
        try:
            return frozenset(failure_detail("test", verified_result(self.fabric, saved["outputs"][row["workload_id"]]))
                             for row in saved["operation"]["workloads"] if row.get("failure_reason") == FAILED_REASON)
        except (ValueError, KeyError, StopIteration) as noted:
            note_failure("workflow.test_result_read_failed",
                         "A finished workflow's failed host-test result could not be read; the no-progress stop does not apply and the follow-up goes ahead.",
                         component="orchestration_workflow", error=noted, code="test_result_unreadable",
                         correlation={"workflow_id": snapshot.get("workflow_id")})
            return None

    def _record_reviews(self, workflow_id, round_index, reviews):
        """sbfix1 (4; review 4, 5): one row per (workflow, round, reviewer), however often the round is walked. Each
        reviewer is marked in the workflow's delivery journal before its row is written (a restart between the two
        loses that row; it never writes it twice), and in this process, so a rewalk reads the journal once per round.
        It can't fail a round."""
        try:
            seen = self.__dict__.setdefault("_reviews_recorded", set())
            new = {key: value for key, value in reviews.items() if (workflow_id, round_index, key) not in seen}
            if not new:
                return
            journal = self.delivery_journal
            identity = f"{workflow_id}/{round_index}"
            if journal is not None:
                done = {event.payload.get("reviewer") for event in journal._events("review_rows", identity)}
                for key in sorted(new):
                    if key in done:
                        continue
                    journal._append("review_rows", identity, REVIEW_ROW_EVENT, {"reviewer": key}, "row-" + key)
            else:
                done = set()
            seen.update((workflow_id, round_index, key) for key in new)
            _review_rows(self.fabric, workflow_id, round_index,
                         {key: value for key, value in new.items() if key not in done})
        except Exception:
            pass

    def _refuse_repeated_failure(self, continuation):  # sbfix1 (3): names the candidate limit (_LIMIT_SAID).
        """Refuse a new top-level workflow when this request's last finished ones were all blocked the same way.

        P133U: Rocko started nine workflows for one request, and each author failed with the same host error. The
        stop counts no plan change, because workflow recovery already moves a failed stage to a backup route inside
        a workflow, and a past workflow's config doesn't record the routes it ran on. A new message from the user is
        a new request and starts again (Source136)."""
        signatures = []
        for snapshot in self._finished_in_request(continuation):
            if snapshot["status"] != "blocked":
                return
            signatures.append(self._failure_signature(snapshot))
            if len(signatures) == _REPEATED_WAITING_STOP:
                break
        if not signatures:
            return
        waiting = signatures[0][0].startswith(_WAITING_PREFIX)
        # Source319a: a restart's stop repeats as route trouble does (three in a row), not as a failure of the work.
        stop = _REPEATED_WAITING_STOP if _not_an_attempt(signatures[0][0]) else _REPEATED_FAILURE_STOP
        window = signatures[:stop]
        # Source144: the same failure only counts as a repeat when the newest got no further than the best before it.
        if (len(window) >= stop and len({signature[:2] for signature in window}) == 1
                and window[0][2] <= max(signature[2] for signature in window[1:])):
            kind, failures, _ = signatures[0]
            raise ValueError(
                f"repeated_failure: the last {stop} workflows for this request were blocked the "
                f"same way ({kind}; failed work: {', '.join(failures) or 'none recorded'}), and the newest got no "
                "further than the ones before it. "
                + ("The model routes kept failing the same way. " if waiting else "")
                + (_LIMIT_SAID if any("candidate_limit_reached" in failure for failure in failures) else "")
                + "Another workflow would repeat it, so none was queued. Tell the user that cause and stop; a new "
                "message from them can start again.")

    def _current_operation(self, snapshot):
        if not snapshot["rounds"]:
            return None, None
        entry = snapshot["rounds"][-1]
        saved = self._saved(entry["operation_id"])
        self._check_operation_identity(snapshot, entry, saved)
        return entry, saved

    @staticmethod
    def _check_operation_identity(snapshot, entry, saved):
        if saved is not None:
            operation = saved["operation"]
            if (operation["operation_id"] != entry["operation_id"]
                    or operation["owner_capsule_id"] != snapshot["config"]["owner_capsule_id"]):
                raise ValueError("workflow operation owner or identity mismatch")

    def _validate_cancel_plan(self, snapshot, entry):
        try:
            plan = self.fabric._operation_plan(entry["operation_id"])
        except RuntimeError as exc:
            if str(exc) == _MISSING_PLAN:
                return False
            raise
        context = plan.get("workflow_context")
        if (plan.get("operation_id") != entry["operation_id"]
                or plan.get("owner_capsule_id") != snapshot["config"]["owner_capsule_id"]
                or not isinstance(context, dict)
                or context.get("workflow_id") != snapshot["workflow_id"]):
            raise ValueError("workflow cancellation plan mismatch")
        return True

    def _cancel_current(self, snapshot):
        entry, saved = self._current_operation(snapshot)
        if saved is None:
            return None
        self._validate_cancel_plan(snapshot, entry)
        if saved["operation"]["status"] in _NATIVE_TERMINAL:
            return saved
        for attempt in range(2):
            try:
                return self.fabric.control_operation(
                    operation_id=entry["operation_id"], action="cancel",
                    command_id="workflow-cancel-" + _hash(
                        snapshot["workflow_id"], entry["operation_id"]))
            except HarnessExecutionLeaseUnavailable:
                _, current = self._current_operation(snapshot)
                if current is not None and current["operation"]["status"] in _NATIVE_TERMINAL:
                    return current
                if not attempt:
                    continue  # One exact retry for a short mutation-lease clash.
                if current is not None:
                    # Durable workflow intent remains pending. Return actual
                    # native state, never a fabricated cancellation receipt.
                    # The normal driver retries; resources stay owned meanwhile.
                    return current
                raise
            except RuntimeError as exc:
                _, current = self._current_operation(snapshot)
                if current is not None and current["operation"]["status"] in _NATIVE_TERMINAL:
                    return current
                raise _Blocked("operation_cancel_conflict:" + str(exc)[:200]) from exc

    def _resource_status(self, snapshot, saved, *, include_descendants=True,
                         include_observed_failure=True):
        if "repeat" in snapshot["config"]:
            repetitions = getattr(self.fabric, "_workflow_repetitions", None)
            return repetitions.resource_status(snapshot) if repetitions is not None else "cleanup_required"
        if saved is None:
            return "clear"
        operation = saved["operation"]
        if operation["owner_capsule_id"] != snapshot["config"]["owner_capsule_id"]:
            raise ValueError("workflow resource owner mismatch")
        workloads = operation["workloads"]
        if len(workloads) > 64:
            raise ValueError("workflow workload lease bound exceeded")
        active, cleanup = False, False
        for state in workloads:
            lease_id = state.get("lease_id")
            if lease_id is None:
                continue
            view = self.fabric.resource_broker.lease_view(lease_id)
            receipt = view.receipt
            request = receipt.request
            if (receipt.fencing_token != state["fencing_token"]
                    or request.operation_id != operation["operation_id"]
                    or request.workload_id != state["workload_id"]
                    or request.owner_instance_id != state["owner_capsule_id"]):
                raise ValueError("workflow resource lease receipt mismatch")
            if view.status in {"released", "expired", "revoked"}:
                continue
            if view.status == "active" and state["state"] not in {
                    "completed", "failed", "cancelled"}:
                active = True
            else:
                cleanup = True
        if include_observed_failure:
            with self._lock:
                cleanup = cleanup or self._observed.get(operation["operation_id"]) == "cleanup_failed"
        nested = getattr(self.fabric, "_nested_workflows", None)
        if (include_descendants and nested is not None and (snapshot["status"] in _TERMINAL
                                   or snapshot["desired_control"] == "cancelled")
                and ((snapshot["desired_control"] == "cancelled"
                      and operation["status"] not in _NATIVE_TERMINAL
                      and nested.children(snapshot["config"]))
                     or not nested.terminal_children_clear(snapshot["config"]))):
            # Pending native Stop is not clear, regardless of child delivery.
            # Validate descendants after that exact stop reaches the operation;
            # a bad child receipt must not prevent already-authorized cleanup.
            active = True
        return "cleanup_required" if cleanup else "active" if active else "clear"

    def _reconcile_cancelled(self, journal, run_id, cancellation=None):
        snapshot = journal.snapshot()
        saved = self._cancel_current(snapshot)
        if saved is not None and saved["operation"]["status"] == "cancelled":
            entry = snapshot["rounds"][-1]
            if self._validate_cancel_plan(snapshot, entry):
                result = self.fabric.run_operation(
                    operation_id=entry["operation_id"],
                    run_id="workflow-cancel-run-" + _hash(run_id, entry["operation_id"]),
                    max_workers=snapshot["config"]["policy"]["max_workers"],
                    _workflow_id=snapshot["workflow_id"], _end_cause=_cancel_cause(snapshot, cancellation))
                self._observe(entry["operation_id"], result)
                if (result.get("cleanup_error_workload_ids")
                        or result.get("supervisor_status") == "cleanup_failed"):
                    with self._lock:
                        self._observed[entry["operation_id"]] = "cleanup_failed"
        return self.read(snapshot["workflow_id"])

    def _saved(self, operation_id):
        try:
            return self.fabric.operation(operation_id)
        except KeyError:
            return None

    def _stages(self, outputs):
        """Source295 (auditor 213500 b): who actually ran each finished stage, read from its saved model evidence
        (the provider and model the result recorded), never from the configured routes. A host step (tests) says so;
        evidence that can't be read says unknown. Saved evidence never changes, so a found answer is kept."""
        from .recorded_model_identity import recorded_output_model_identity
        stages = []
        streams = {}  # Cold start: stages of one operation share one stream read in this call, never kept after it.
        for key, receipt in sorted(outputs.items())[:16]:
            if not isinstance(receipt, dict):
                continue
            row = {"workload_id": key, "role": receipt.get("role")}
            if "model_result_sha256" not in receipt:
                stages.append({**row, "ran_by": "host"})
                continue
            memo = (receipt.get("operation_id"), key, receipt.get("attempt"), receipt["model_result_sha256"])
            with self._lock:
                found = self._stage_memo.get(memo)
            if found is None:
                try:
                    identity = recorded_output_model_identity(self.fabric, receipt, observed_outputs=outputs,
                                                              stream_cache=streams)
                except Exception as noted:  # A status read never fails over this; the stage shows as unknown this time.
                    note_failure("workflow.stage_evidence_read_failed",
                                 "A stage's saved model evidence could not be read; the stage shows as unknown this time.",
                                 component="orchestration_workflow", error=noted, code="stage_evidence_unreadable",
                                 correlation={"operation_id": receipt.get("operation_id"), "workload_id": key})
                    identity = None
                found = ({"provider_id": identity["provider_id"],
                          "model": identity["observed_model"] or identity["requested_model"]}
                         if identity is not None and identity.get("status") == "recorded" else {"ran_by": "unknown"})
                # The evidence is written before its receipt and never changes, so a read answer (recorded, or no
                # evidence) is kept. Source296 (kick-off 3): a read that raised is not an answer; it is read again.
                if identity is not None:
                    with self._lock:
                        self._stage_memo[memo] = found
                        while len(self._stage_memo) > 256:
                            self._stage_memo.popitem(last=False)
            stages.append({**row, **found})
        return stages

    def _observe(self, operation_id, result):
        if "supervisor_status" in result:
            with self._lock:
                self._observed[operation_id] = result["supervisor_status"]
                self._observed.move_to_end(operation_id)
                while len(self._observed) > 128:
                    self._observed.popitem(last=False)

    def earlier_recommendations(self, workflow_id, reviewer_id):
        """Source312a: the titles of the recommendations this reviewer already made in this job, oldest first."""
        snapshot = self._journal(workflow_id).snapshot()
        info = {}
        self._suggestions(snapshot["config"], [(entry, self._saved(entry["operation_id"]))
                                               for entry in snapshot["rounds"]], info=info)
        return list(info.get("by_reviewer", {}).get(reviewer_id, ()))

    def _suggestions(self, config, collected, *, strict=False, info=None):
        """A finished workflow's review recommendations. Source312a: outside a campaign every finished review of
        the job counts (each round, each reviewer, approved or rejected), oldest first; the same recommendation
        made again (the same text, or the same title about the same work, whatever its case and spacing) counts once and its latest
        wording is shown. At most SUGGESTIONS_KEPT are returned; info['omitted'] says how many more were made and
        info['unread'] how many finished reviews could not be read here.
        A campaign (strict) reads each reviewer's current review only, as before."""
        outputs, candidates = dict(config.get("campaign", {}).get("prior_outputs", {})), {}
        originals = {s["workload_id"]: s for s in config["original_workloads"]}
        kept = []  # Every finished review: [reviewer, round, spec, receipt, states, the worker outputs it judged].
        for entry, saved in collected:
            for row in kept:
                if row[5] is None:
                    row[5] = dict(outputs)
            selected = {s["workload_id"] for s in entry["workloads"]}
            # A prepared replacement retires old advice even before it has output.
            # Unaffected reviewers retain their own original review/context pair.
            for key, original in originals.items():
                if key in selected or selected.intersection(original["depends_on"]):
                    candidates.pop(key, None)
            for key in selected:
                outputs.pop(key, None)
            if not saved:
                continue
            try:
                context = entry["context"]
                self.failure_recovery.validate_plan(config, entry, [round_entry for round_entry, _ in collected])
                originals.update({s['workload_id']: s for s in context['original_workloads']})
                expected = make_context(
                    config["workflow_id"], entry["round_index"],
                    context["original_workloads"], context["prior_outputs"],
                    context["blocking_findings"], original_request=config.get('original_request'), inbox_input=config.get('inbox_input'), project_evidence=config.get('project_evidence'), context_version=config.get('context_version'))
                if canonical_bytes(context) != canonical_bytes(expected):
                    continue
            except (ValueError, KeyError, TypeError) as noted:
                note_failure("workflow.review_round_invalid",
                             "A round's plan or context did not validate; its review recommendations were left out.",
                             component="orchestration_workflow", error=noted, code="round_context_invalid",
                             correlation={"workflow_id": config.get("workflow_id"),
                                          "round_index": str(entry.get("round_index"))})
                continue
            states = {w["workload_id"]: w["state"] for w in saved["operation"]["workloads"]}
            for spec in entry["workloads"]:
                key = spec["workload_id"]
                original = originals.get(key)
                deps = spec["depends_on"]
                if (original is None or spec != {**original, "depends_on": deps}
                        or type(deps) is not list
                        or any(type(d) is not str for d in deps)
                        or len(set(deps)) != len(deps)
                        or not set(deps) <= set(original["depends_on"])):
                    continue
                receipt = saved.get("outputs", {}).get(key)
                if (not self._receipt_matches(receipt, spec)
                        or receipt.get("operation_id") != entry["operation_id"]
                        or receipt.get("routing_phase") != spec["routing_phase"]):
                    continue
                if spec["role"] == "worker" and states.get(key) == "completed":
                    outputs[key] = receipt
                elif (spec["role"] == "reviewer"
                      and saved["operation"]["status"] in _NATIVE_TERMINAL):
                    candidates[key] = entry, spec, receipt, states
                    kept.append([key, entry, spec, receipt, states, None])
        for row in kept:
            if row[5] is None:
                row[5] = dict(outputs)
        if strict and set(candidates) != {key for key, row in originals.items() if row['role'] == 'reviewer'}:
            raise ValueError('campaign requires readable current review evidence')
        suggestions, seen, evidence, budget = [], set(), {}, REVIEW_READ_BUDGET
        made, unread = [], 0  # unread: finished reviews of the job this read could not open or check.
        # Oldest round first; within a round by reviewer, whatever order the round listed them in.
        rounds = {id(entry): index for index, (entry, _) in enumerate(collected)}
        kept.sort(key=lambda row: (rounds[id(row[1])], row[0]))

        def read_evidence(ref):
            size = ref.get("size_bytes")
            if type(size) is not int or not 0 <= size <= CONTEXT_LIMIT:
                raise ValueError("suggestion evidence exceeds byte bound")
            identity = canonical_bytes(ref)
            if identity not in evidence:
                evidence[identity] = self._text_artifact(ref)
            return evidence[identity]

        observed_outputs = {entry['operation_id']: saved['outputs']
                            for entry, saved in collected if saved is not None}

        def read_observations(receipt, *, include_execution_deadline=False):
            # Reuse this response's H1/H2-verified operation outputs. Receipt,
            # completion identity and each observation artifact still verify.
            return self._observation_evidence(receipt,
                observed_outputs=observed_outputs.get(receipt['operation_id']),
                include_execution_deadline=include_execution_deadline)

        for key, entry, spec, receipt, states, judged in (
                [(key, *candidates[key], outputs) for key in sorted(candidates)] if strict else kept):
            ref = receipt["artifact"]
            size = ref.get("size_bytes")
            if type(size) is not int or not 0 <= size <= budget:
                if strict:
                    raise ValueError('campaign review evidence exceeds its aggregate byte bound')
                unread += 1
                continue
            budget -= size
            try:
                body = self._artifact(ref)
                if len(body) != size:
                    if strict:
                        raise ValueError('campaign review evidence size differs')
                    continue
                original = originals[key]
                # Require current outputs explicitly: prior context is not a
                # fallback for a dependency whose replacement is missing/invalid.
                current = {wid: judged[wid] for wid in original["depends_on"]}
                _, hashes = evidence_prompt(
                    spec, current, entry["context"], read_artifact=read_evidence, read_public_sources=self._public_source_evidence, read_observations=read_observations)
                review = parse_workflow_review(
                    body.decode("utf-8"), hashes,
                    plan_sha256=entry["context"]["plan_sha256"],
                    worker_ids=original["depends_on"])
                self._review_state(key, review, states)
                for task in review["suggested_tasks"]:
                    identity = canonical_bytes(task)
                    if not strict:
                        made.append((key, task))
                        continue
                    if identity not in seen:
                        if strict and len(suggestions) == 64:
                            raise ValueError('campaign has more than 64 unresolved suggestions')
                        seen.add(identity)
                        suggestions.append(task)
                        if len(suggestions) == 64 and not strict:
                            break
            except (ValueError, KeyError, TypeError, UnicodeError, OSError, _Blocked) as exc:
                if strict:
                    if reportable(exc) is not None:
                        raise  # Source281: a limit AR enforces keeps its registered code and words.
                    raise ValueError('campaign requires readable current review evidence') from exc
                note_failure("workflow.saved_review_unread",
                             "A saved review could not be opened or parsed; its recommendations were left out.",
                             component="orchestration_workflow", error=exc, code="saved_review_unreadable",
                             correlation={"workflow_id": config.get("workflow_id"),
                                          "round_index": str(entry.get("round_index")), "workload_id": key})
                unread += 1
                continue
        if strict:
            return suggestions
        merged, by_reviewer = {}, {}
        for key, task in made:
            title = " ".join(str(task.get("title") or "").lower().split())
            # The same title about the same work is the same recommendation: first place in the list, latest wording.
            same = (title, *sorted(str(item) for item in task.get("workload_ids") or ())) if title else canonical_bytes(task)
            merged[same] = task
            shown = by_reviewer.setdefault(key, [])
            label = " ".join(str(task.get("title") or "untitled").split())[:160]
            if label.lower() not in {item.lower() for item in shown} and len(shown) < SUGGESTIONS_KEPT:
                shown.append(label)
        suggestions = list(merged.values())
        omitted, suggestions = max(0, len(suggestions) - SUGGESTIONS_KEPT), suggestions[:SUGGESTIONS_KEPT]
        if info is not None:
            info.update(omitted=omitted, unread=unread, by_reviewer={k: list(v) for k, v in by_reviewer.items()})
        return suggestions

    def _deadline_set(self, policy, normalized, given, revision_receipt):
        """Source307a: whether a new workflow's limit was set. A campaign version or repeat child passes its own
        (read before normalizing, or the parent's). A revision that leaves the source's limit as it was keeps the
        source's basis; one that changes it set it."""
        if given is not None:
            return bool(given)
        if revision_receipt is not None and 'deadline_seconds' in policy:
            source = self._journal(revision_receipt['request']['workflow_id']).snapshot()['config']
            if (source.get('deadline_set', True) is False
                    and normalized['deadline_seconds'] == source['policy']['deadline_seconds']):
                return False
        return 'deadline_seconds' in policy

    @staticmethod
    def _catch_all(snapshot):
        """Source307a: the workflow's time limit as it stands (catch_all_of). A nested workflow's ancestry deadline is
        not read here: that walks other journals from inside a read; the run enforces it (nested cancellation)."""
        return catch_all_of(snapshot)

    def _projection(self, snapshot, override=None, *, strict_suggestions=False, include_suggestions=True):
        config = snapshot["config"]
        original = config["original_workloads"]
        originals = {s["workload_id"]: s for s in original}
        collected = [(entry, self._saved(entry["operation_id"]))
                     for entry in snapshot["rounds"]]  # Source305: every round; the journal bounds them.
        rounds = []
        initial = config.get("campaign", {})
        reused = initial.get("reuse_workload_ids", [])
        outputs = {key: initial["prior_outputs"][key] for key in reused}
        states = {key: "completed" for key in reused}
        for entry, saved in collected:
            originals.update({s['workload_id']:s for s in entry['context']['original_workloads']})
            row = {"round_index": entry["round_index"], "operation_id": entry["operation_id"],
                   "operation_status": saved["operation"]["status"] if saved else "prepared"}
            if 'recovery' in entry:
                row['recovery'] = entry['recovery']
            with self._lock:
                observed = self._observed.get(entry["operation_id"])
            if observed is not None:
                row["supervisor_status"] = observed
            if saved and saved.get("outputs"):
                row["stages"] = self._stages(saved["outputs"])
            rounds.append(row)
            for spec in entry["workloads"]:
                key = spec["workload_id"]
                states[key] = "pending"
                outputs.pop(key, None)
            if saved:
                current = {w["workload_id"]: w["state"] for w in saved["operation"]["workloads"]}
                states.update(current)
                for key, receipt in saved.get("outputs", {}).items():
                    spec = originals.get(key)
                    if (spec and spec["role"] == "worker" and current.get(key) == "completed"
                            and self._receipt_matches(receipt, spec)):
                        outputs[key] = receipt
        status = snapshot["status"]
        if status not in _TERMINAL:
            if snapshot["desired_control"] == "cancelled":
                status = "cancelled"
            elif snapshot["desired_control"] == "paused":
                status = "paused"
            elif rounds:
                last = rounds[-1]
                native = last["operation_status"]
                # A cancelled operation may still be draining and nothing is under review.
                # The next driver tick reports the block; the panel treats busy as in flight.
                status = ("paused" if native == "paused" else
                          "busy" if native == "cancelled" else
                          "reviewing" if native in _NATIVE_TERMINAL else
                          "repair_pending" if native == "prepared" else
                          _WAITING.get(last.get("supervisor_status"), "active"))
            if override is not None:
                status = override
        # Reuse this projection's observation. Reading the latest round again
        # repeats verified history/output reconstruction and can mix two states
        # in one response when an active operation advances between reads.
        latest = collected[-1][1] if collected else None
        if collected:
            self._check_operation_identity(snapshot, *collected[-1])
        if (snapshot["status"] not in _TERMINAL and snapshot["desired_control"] == "active"
                and override is None and latest is not None
                and latest["operation"]["status"] == "active"):
            # A supervisor observation describes its previous pass. The saved
            # workloads can already be executing a continuation or review.
            # Use this same verified observation, without another journal read.
            working = [w for w in latest["operation"]["workloads"]
                       if w["state"] in {"admitted", "running", "verifying", "reviewing"}]
            if working:
                status = ("reviewing" if all(originals[w["workload_id"]]["role"] == "reviewer"
                                             for w in working) else "active")
            elif any(w["state"] == "waiting_children" for w in latest["operation"]["workloads"]):
                status = "waiting_children"
            elif status == "waiting_children":
                status = "active"
        resource_status = self._resource_status(snapshot, latest)
        if snapshot["desired_control"] == "cancelled" or snapshot["status"] == "cancelled":
            native_pending = latest is not None and latest["operation"]["status"] not in _NATIVE_TERMINAL
            status = "cancelled" if resource_status == "clear" and not native_pending else "stopping"
        elif snapshot["status"] in {"accepted", "blocked"} and resource_status != "clear":
            status = "cleanup_required"
        elif snapshot["desired_control"] == "paused" and snapshot["status"] not in _TERMINAL:
            status = "pausing" if resource_status != "clear" else "paused"
        tasks = None
        if config["policy"]["task_list_requested"]:
            if "repeat" in config and snapshot["status"] in _TERMINAL:
                task_status = {"accepted": "completed", "blocked": "failed", "cancelled": "cancelled"}[snapshot["status"]]
                states = {spec["workload_id"]: task_status for spec in original}
            tasks = [{"workload_id": s["workload_id"], "prompt": s["prompt"],
                      "role": s["role"], "depends_on": s["depends_on"],
                      "configured_max_output_tokens": None if 'test_command' in s else s["max_output_tokens"],
                      **({'execution_kind': 'workspace_test', 'test_command': s['test_command']}
                         if 'test_command' in s else {}),
                      "status": states.get(s["workload_id"], "pending")} for s in original[:64]]
        suggestion_info: dict[str, Any] = {}
        suggested_tasks = (
            self._suggestions(config, collected, strict=strict_suggestions, info=suggestion_info)
            if include_suggestions
            else []
        )
        return {"schema_version": 1, "workflow_id": snapshot["workflow_id"],
                "owner_capsule_id": config["owner_capsule_id"], "status": status,
                "resource_status": resource_status,
                **({'campaign': {'campaign_id': config['campaign']['campaign_id'],
                                  'version': config['campaign']['version'],
                                  'deadline_unix_ns': config['campaign']['root']['deadline_unix_ns'],
                                  'reused_workload_ids': config['campaign']['reuse_workload_ids']}}
                   if 'campaign' in config else {}),
                "has_run_request": bool(snapshot["run_requests"]),
                **({"repeat": self.fabric._workflow_repetitions.projection(snapshot)}
                   if "repeat" in config else {}),
                **({"repeat_parent": config["repeat_parent"]} if "repeat_parent" in config else {}),
                **({'not_before_at_ms': snapshot['latest_run_request']['not_before_at_ms']}
                   if (snapshot['latest_run_request'] or {}).get('not_before_at_ms') is not None else {}),
                **({'wait_for_message': snapshot['latest_run_request']['wait_for_message'],
                    'message_received': 'message_trigger' in snapshot}
                   if (snapshot['latest_run_request'] or {}).get('wait_for_message') is not None else {}),
                "reason": snapshot["reason"], "desired_control": snapshot["desired_control"],
                "revision": snapshot["revision"], "policy": config["policy"], "rounds": rounds,
                "current_operation_id": rounds[-1]["operation_id"] if rounds else None,
                "catch_all": self._catch_all(snapshot),
                "outputs": outputs, "suggested_tasks": suggested_tasks,
                **({'suggested_tasks_omitted': suggestion_info['omitted']} if suggestion_info.get('omitted') else {}),
                **({'suggested_reviews_unread': suggestion_info['unread']} if suggestion_info.get('unread') else {}),
                **({'revision_source':config['revision_source']} if 'revision_source' in config else {}),
                **({'follow_up': config['follow_up']} if 'follow_up' in config else {}),  # Source309b
                **({'request_limits': limits} if (limits := self._request_limits(config)) is not None else {}),
                **({'handover': handed} if (handed := self._shown_handover(snapshot)) is not None else {}),
                # Source318a: how often a running job moved this workflow's limit (catch_all holds the end it has).
                **({'limit_moves': {'count': snapshot['job_extensions'],
                                    'seconds': snapshot.get('job_extension_s', 0)}}
                   if snapshot.get('job_extensions') else {}),
                **({'project_evidence':config['project_evidence']} if 'project_evidence' in config else {}),
                "task_list": tasks}

    def read(self, workflow_id):
        try:
            return self._projection(self._journal(workflow_id).snapshot())
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", None)
            if isinstance(code, int) and code & 0xff in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise WorkflowStatusBusyError(
                    "Workflow status is temporarily unavailable while its records are busy. "
                    "Retry this status read; do not restart or resubmit the work."
                ) from exc
            raise

    def trigger_message(self, state):
        """Observe the exact sender/ID in the owner's current mailbox; never its text."""
        if not waiting_for_message(state):
            return None
        wanted = state['latest_run_request']['wait_for_message']
        owner = state['config']['owner_capsule_id']
        graph = self.fabric.agent_graph.snapshot()
        mailbox = next(box for box in graph.mailboxes if box.owner_agent_id == owner)
        return next((message for message in mailbox.messages
                     if message.message_id == wanted['message_id']), None)

    def _changed_files(self, config, original):
        """Source309d: the paths changed in the workspace copies this workflow's workers edit. None when it has no
        copy. The scan reads and hashes every file of a copy and runs as the workflow finishes, so all of it together
        gets HANDOVER_SCAN_SECONDS; past that it stops itself (the scan's own cancel check) and the caller records
        "not known"."""
        from .workspace_commands import compare_changes
        authority = getattr(self.fabric, "task_workspace_authority", None)
        if authority is None:
            return None
        paths, seen = set(), set()
        deadline = time.monotonic() + HANDOVER_SCAN_SECONDS
        for spec in original:
            if spec["role"] != "worker" or "test_command" in spec:
                continue
            task = authority.assignment_context(spec["capsule_id"], config.get("original_request"))
            experiment = None if task is None else task["options"].get("experiment_id")
            if experiment is None or experiment in seen:
                continue
            seen.add(experiment)
            now = compare_changes(self.fabric.workspace_experiments, self.fabric, experiment,
                                  principal_id="capsule/" + spec["capsule_id"],
                                  cancel_check=lambda: time.monotonic() >= deadline)
            paths.update(change["path"] for change in now["changes"])
        return sorted(paths) if seen else None

    def _save_handover(self, config, index, findings, failed_stages, original):
        """Source309d: record, once, where the work stood at the round guard: rounds run, the open findings in their
        exact text (the first 8, and how many there were), the last test result and the changed files. The lead's
        completion notice carries it. Best-effort: the workflow ends the same way whether or not this is saved."""
        if self.delivery_journal is None or "completion_delivery" not in config:
            return
        try:
            if self.handover(config["workflow_id"]) is not None:
                return  # A run interrupted after the save: the first record stands, with no second scan.
            try:
                files = self._changed_files(config, original)
            except Exception as noted:  # A copy that can't be compared (over 128 changes, gone, or too slow) is left out.
                from .workspace_experiments import WorkspaceExperimentCancellationError  # Loaded by the scan itself.
                if not isinstance(noted, WorkspaceExperimentCancellationError):  # The scan's own time bound is no failure.
                    note_failure("workflow.handover_files_unknown",
                                 "The changed files of the workspace copy could not be listed (the copy is gone, has too many changes, or the scan failed); the hand-over goes without them.",
                                 component="orchestration_workflow", error=noted, code="changed_files_unscanned",
                                 correlation={"workflow_id": config.get("workflow_id")})
                files = None
            keys = list(dict.fromkeys(_finding_key(item) for item in findings))
            if failed_stages:
                test = {"result": "failed", "stages": sorted(failed_stages)[:8]}
            else:
                test = {"result": "no_failed_test" if any("test_command" in spec for spec in original)
                        else "no_test_stage"}
            payload = {"schema_version": 1, "rounds_run": index + 1, "open_finding_count": len(keys),
                       "open_findings": [{"workload_id": key[0], "kind": key[1], "detail": key[2]}
                                         for key in keys[:MAX_HANDOVER_FINDINGS]],
                       "last_test": test, "changed_file_count": None if files is None else len(files),
                       "changed_files": None if files is None else files[:MAX_HANDOVER_FILES], "note": HANDOVER_NOTE}
            # The notice has a byte bound. Findings stay whole: drop files from the end first, then findings.
            while len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_HANDOVER_BYTES:
                if payload["changed_files"]:
                    payload["changed_files"] = payload["changed_files"][:-1]
                elif payload["open_findings"]:
                    payload["open_findings"] = payload["open_findings"][:-1]
                else:
                    break
            self.delivery_journal._append("handover", config["workflow_id"], HANDOVER_EVENT, payload, "handover")
        except Exception as error:
            self.fabric._emit(level="WARNING", event_type="orchestrator.workflow.handover_not_saved",
                              message="The round guard hand-over was not saved; the workflow's reason still says it.",
                              outcome="degraded",
                              details={"workflow_id": config["workflow_id"], "error_type": type(error).__name__})

    def handover(self, workflow_id):
        """Source309d: the saved hand-over of a workflow that ended at the round guard, or None."""
        if self.delivery_journal is None:
            return None
        events = self.delivery_journal._events("handover", workflow_id)
        return dict(events[0].payload) if events else None

    def _job_steps(self, config):
        """Source318a: (workload_id, experiment_id) for each step that can run as an own-tools job: a worker on a
        workspace copy, and a reviewer of one (its record sits under the worker's copy)."""
        authority = getattr(self.fabric, "task_workspace_authority", None)
        if authority is None:
            return []
        experiments = {}
        for spec in config["original_workloads"]:
            if spec["role"] != "worker" or "test_command" in spec:
                continue
            task = authority.assignment_context(spec["capsule_id"], config.get("original_request"))
            experiment = None if task is None else task["options"].get("experiment_id")
            if experiment is not None:
                experiments[spec["workload_id"]] = experiment
        steps = list(experiments.items())
        by_id = {spec["workload_id"]: spec for spec in config["original_workloads"]}
        for spec in config["original_workloads"]:
            if spec["role"] != "reviewer":
                continue
            # The editing worker it reviews: a direct dependency, or one behind a test stage it depends on.
            waiting, seen = list(spec["depends_on"]), set()
            while waiting:
                key = waiting.pop(0)
                if key in seen or key not in by_id:
                    continue
                seen.add(key)
                if key in experiments:
                    steps.append((spec["workload_id"], experiments[key]))
                    break
                waiting += by_id[key]["depends_on"]
        return steps

    def _restart_stop(self, entry, saved):
        """Source319a: what a restart's stop tells the lead, or None when this is not one. Every step the supervisor
        left unknown must have gone to running before this AR process started: two times AR wrote itself, the step's
        own record and the fabric's start. A step this process itself left unknown is not a restart's stop."""
        started = getattr(self.fabric, "started_at_ns", None)
        left = set(saved.get("indeterminate_workload_ids") or ())
        rows = [row for row in saved["operation"]["workloads"] if row["workload_id"] in left]
        if (type(started) is not int or not rows or len(rows) != len(left)
                or any(type(row.get("updated_at_ns")) is not int or row["updated_at_ns"] >= started for row in rows)):
            return None
        specs = {spec["workload_id"]: spec for spec in entry["workloads"]}
        steps = []
        for row in sorted(rows, key=lambda item: item["workload_id"]):
            spec = specs.get(row["workload_id"], {})
            steps.append({"workload_id": row["workload_id"], "role": str(spec.get("role") or "worker"),
                          "host_test": "test_command" in spec})
        said = [f"{step['workload_id']} ({'the host test' if step['host_test'] else 'a ' + step['role']})"
                for step in steps[:4]]
        more = len(steps) - len(said)
        names = (said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]) + (
            f" and {more} more" if more else "")
        one = len(steps) == 1
        when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(started // 1_000_000_000))
        return {"restarted_at_ms": started // 1_000_000, "steps": steps[:8],
                "line": (f"AR restarted at {when} while step{'' if one else 's'} {names} "
                         f"{'was' if one else 'were'} running. {'Its result is' if one else 'Their results are'} "
                         "unknown, so the workflow stopped here. This is not a failure of the work.")}

    def _clash_findings(self, config, original, saved):
        """merge1 (addition 1): one repairable finding per editing step whose capture met a clash
        (executor_error:capture_clash), naming its files from AR's record, as a failed host test's finding names its
        test. Its test and review never ran (they depend on it), and no route is tried again (model_failure_steps).
        Empty when no step clashed."""
        failed = [row["workload_id"] for row in saved["operation"]["workloads"]
                  if row.get("state") == "failed" and row.get("failure_reason") == CLASH_REASON]
        if not failed:
            return []
        from .cli_job_fabric import clash_detail, step_clashes
        specs = {spec["workload_id"]: spec for spec in original}
        authority = getattr(self.fabric, "task_workspace_authority", None)
        findings = []
        for key in failed:
            try:
                task = authority.assignment_context(specs[key]["capsule_id"], config.get("original_request"))
                files = step_clashes(self.fabric, task["options"]["experiment_id"], key, config["workflow_id"])
            except Exception as noted:
                note_failure("workflow.clash_record_read_failed",
                             "AR's clash record could not be read; the step still goes to repair and its finding says so.",
                             component="orchestration_workflow", error=noted, code="clash_record_unreadable",
                             correlation={"workflow_id": config.get("workflow_id"), "workload_id": key})
                files = None  # The finding says AR's record could not be read; the step still goes to repair.
            findings.append(dict(workload_id=key, kind="repairable", detail=clash_detail(key, files)))
        return findings

    def _marks_left(self, config, kept=False):
        """merge1 (addition 3): the files AR's record holds as written with clash marks that still have them, in each
        copy this workflow's editing steps work in. A copy that cannot be checked counts as marks left.
        merge1b (fix 2b): `kept`, the files a step of this workflow changed that its newest capture left as the
        project has them (cli_job_fabric.kept_left) instead."""
        from .cli_job_fabric import clash_marks_left, kept_left
        authority = getattr(self.fabric, "task_workspace_authority", None)
        if authority is None:
            return []
        left, seen = [], set()
        for spec in config["original_workloads"]:
            if spec["role"] != "worker" or "test_command" in spec:
                continue
            try:
                task = authority.assignment_context(spec["capsule_id"], config.get("original_request"))
                experiment = None if task is None else task["options"].get("experiment_id")
                if experiment is None or experiment in seen:
                    continue
                seen.add(experiment)
                left.extend(kept_left(self.fabric, experiment, config.get("workflow_id")) if kept else
                            clash_marks_left(self.fabric, experiment, principal_id="capsule/" + spec["capsule_id"]))
            except Exception as noted:
                note_failure("workflow.clash_marks_check_failed",
                             "A workspace copy could not be checked for clash marks; it counts as having marks left.",
                             component="orchestration_workflow", error=noted, code="clash_marks_unchecked",
                             correlation={"workflow_id": config.get("workflow_id"), "workload_id": spec.get("workload_id")})
                left.append(f"(the copy of step {spec['workload_id']} could not be checked)")
        return list(dict.fromkeys(left))

    def _save_job_report(self, snapshot, restart=None, *, settled=False, reason=None):
        """Source318a: record, once, as the workflow finishes: a time limit that a running job moved (how often, the
        limit it started with, the time the workflow took), and each own-tools job that was stopped, with its reason
        and what was kept. The lead's completion notice carries it. Nothing to say: nothing is saved, and the notice
        keeps its exact bytes. Best-effort: the workflow ends the same way whether or not this is saved.
        Source319a: `restart`, when the workflow stopped because AR restarted under a running step (_restart_stop).
        Source322a: the finish is not always the moment for this look. At the workflow's limit or its caller's
        signal the run returns as soon as the stop is recorded, and the finish follows while the stopped job is
        still ending: a job whose row has no end yet has not said what it kept, so that look is not saved. And a
        person's Cancel has no finish at all (the journal records the cancel itself), so no look was taken. The look
        is therefore taken (again) with `settled`, when the workflow's completion is written, which is only after
        its work has let go of its resources. A run with no end even then is counted in one line that says where its
        kept work is; the report never says nothing was kept, and no stop is left out to make room for that line.
        Source330a (decision 4): `reason`, the blocked workflow's reason when it is not saved in the snapshot yet (at
        the finish). A workflow that stopped because a step's route was gone and recovery found no other route says
        so here in plain words, as its own line."""
        config = snapshot["config"]
        if self.delivery_journal is None or "completion_delivery" not in config:
            return
        only_line = False  # Source328a (item g): whether the one line "not available" is all that was saved.
        try:
            from .cli_job_fabric import MAX_STOPS_SAID, jobs_root_of, jobs_seen
            rounds, moves = snapshot["rounds"], snapshot.get("job_extensions", 0)
            if reason is None and snapshot.get("status") == "blocked":
                reason = snapshot.get("reason")
            try:
                gone = self._route_gone_line(snapshot, reason)
            except Exception as error:
                # R4 (auditor review): a gone line that can't be read is left out; the rest of the report is saved.
                gone = None
                self.fabric._emit(level="WARNING", event_type="orchestrator.workflow.route_gone_line_not_read",
                                  message="The line about a gone route could not be read; the rest of the job report "
                                          "is saved.", outcome="degraded",
                                  details={"workflow_id": config["workflow_id"], "error_type": type(error).__name__})
            root = jobs_root_of(self.fabric)
            # merge1 (addition 3): a workflow that ends blocked says which files still carry AR's clash marks.
            marked = self._marks_left(config) if snapshot.get("status") == "blocked" or reason is not None else []
            if (not moves and restart is None and gone is None and not marked
                    and (not rounds or root is None or not root.is_dir())):
                return  # No job moved the limit and no own-tools job has ever run here.
            saved = self.job_report(config["workflow_id"])
            # Source328a (item g): only the one line "not available" was saved (the last look failed, and the
            # completion is being tried again): this look may save the report itself. Before, that line stood
            # for good although the report could now be read.
            only_line = saved is not None and "unavailable" in saved
            if saved is not None and not only_line:
                return  # A finish interrupted after the save: the first record stands.
            began = rounds[0]["created_at_ns"] if rounds else snapshot["created_at_ns"]
            stops, no_end, unread = (jobs_seen(self.fabric, self._job_steps(config), began) if rounds
                                     else ([], [], []))
            if no_end and not settled and restart is None:
                return  # Source322a: a job has not ended yet. The completion takes this look again.
            if (not moves and not stops and not no_end and not unread and restart is None and gone is None
                    and not marked):
                return
            payload = {"schema_version": 1, "note": JOB_REPORT_NOTE, "stop_count": len(stops),
                       "stops": stops[-MAX_STOPS_SAID:]}
            if restart is not None:
                payload["restart"] = restart
            if gone is not None:
                payload["route_gone"] = {"line": gone}
            if moves:
                took = max(0, (time.time_ns() - began) // 1_000_000_000)
                first = config["policy"]["deadline_seconds"]
                sent = config.get("deadline_set", True)
                payload["limit"] = {
                    "moves": moves, "added_seconds": snapshot.get("job_extension_s", 0),
                    "sent_seconds": first if sent else None, "took_seconds": took,
                    "line": (f"A running job that was still getting somewhere moved this workflow's time limit "
                             f"{moves} time{'s' if moves != 1 else ''}. "
                             + (f"The limit sent was {first} seconds" if sent
                                else f"The limit it started with was {first} seconds")
                             + f"; the workflow took {took} seconds.")}
            # The notice has a byte bound: the oldest stops go first; the count stays.
            while (len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_JOB_REPORT_BYTES
                   and payload["stops"]):
                payload["stops"] = payload["stops"][1:]
            hidden = stops_not_shown(len(stops), len(payload["stops"]))
            if hidden is not None:  # Source327a (item 10): after the trim, like the two lines below.
                payload["not_shown"] = hidden
            if no_end:  # Source322a: after the trim above, so it never costs a stop its place.
                one, steps = len(no_end) == 1, list(dict.fromkeys(no_end))
                names, more = steps[:4], len(steps[4:])
                said = (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]) + (
                    f" and {more} more" if more else "")
                payload["no_end"] = {"count": len(no_end), "line": (
                    f"{'One' if one else len(no_end)} own-tools job{'' if one else 's'} of this workflow had not "
                    f"recorded {'its' if one else 'their'} end when this was written. What {'it' if one else 'they'} "
                    f"kept is in {'that' if one else 'each'} job's own record, not in this list. "
                    f"Step{'' if len(steps) == 1 else 's'}: {said}.")[:400]}
            if unread:  # Source323a (A5): a step whose record could not be read is said, not skipped.
                one, names, more = len(unread) == 1, unread[:4], len(unread[4:])
                said = (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]) + (
                    f" and {more} more" if more else "")
                payload["unread"] = {"count": len(unread), "line": (
                    f"AR could not read the job record of step{'' if one else 's'} {said}, so this report is not "
                    f"complete: a stopped job of {'that step' if one else 'those steps'}, and what it kept, is not "
                    "in this list.")[:400]}
            if marked:  # merge1: after the trim, like the lines above.
                payload["clash_marks"] = {"count": len(marked), "line": (
                    "Files in the project copy that still carry AR's clash marks (both sides kept between a "
                    "'<<<<<<< AR-merge:project' line and a '>>>>>>> AR-merge:<step>' line); nothing with them is "
                    "accepted or written back: " + ", ".join(marked[:20])
                    + (f" and {len(marked) - 20} more." if len(marked) > 20 else "."))[:600]}
            self.delivery_journal._append("jobreport", config["workflow_id"], JOB_REPORT_EVENT, payload,
                                          "job-report-after-the-line" if only_line else "job-report")
        except Exception as error:
            if settled and not only_line:  # (The line is saved once.)
                # Source323a (A5): the last look failed. One plain line takes the report's place, so the notice and
                # the page say the report is not available instead of saying nothing. (An earlier look that failed
                # saves nothing: this one comes after it.)
                try:
                    self.delivery_journal._append(
                        "jobreport", config["workflow_id"], JOB_REPORT_EVENT,
                        {"schema_version": 1, "note": JOB_REPORT_NOTE, "stop_count": 0, "stops": [],
                         "unavailable": {"line": JOB_REPORT_UNAVAILABLE}}, "job-report")
                except Exception:
                    pass
            self.fabric._emit(level="WARNING", event_type="orchestrator.workflow.job_report_not_saved",
                              message="The workflow's job report was not saved; its result is unchanged.",
                              outcome="degraded",
                              details={"workflow_id": config["workflow_id"], "error_type": type(error).__name__})

    def _route_gone_line(self, snapshot, reason):
        """Source330a (decision 4): when the workflow stopped with recovery's own reason that no route was left for
        a step, and that step's last call ended because its route was gone (route_gone, decision 3), the plain line
        that says so. Otherwise None."""
        prefix = "model_recovery_blocked:recovery_candidates_exhausted:"
        if not isinstance(reason, str) or not reason.startswith(prefix) or not snapshot["rounds"]:
            return None
        wid, entry = reason[len(prefix):], snapshot["rounds"][-1]
        spec = next((row for row in entry["workloads"] if row["workload_id"] == wid), None)
        if spec is None:
            return None
        capsule = next((row for row in self.fabric.agent_graph.snapshot().capsules
                        if row.capsule_id == spec["capsule_id"]), None)
        if capsule is None:
            return None
        failed = [event.payload for event in self.fabric.event_store.read_stream(
                      operation_stream_id(capsule.session, entry["operation_id"]))
                  if event.event_type == "recursive.model.failed" and event.payload.get("workload_id") == wid]
        if not failed or failed[-1].get("route_gone") is not True:
            return None
        ref = spec.get("model_route_ref") or capsule.model_route_ref or f"the {spec['role']} role's own route"
        return (f"The {spec['role']} step {wid} did not start: its route {ref} is gone (not connected now), and no "
                "other route is connected that this step may use, so the workflow stopped. Nothing was sent to a "
                "model.")[:400]

    def job_report(self, workflow_id):
        """Source318a: the saved job report of a finished workflow, or None."""
        if self.delivery_journal is None:
            return None
        events = self.delivery_journal._events("jobreport", workflow_id)
        # Source328a (item g): the first saved report stands, except that the one line "not available" gives way
        # to a report saved after it (_save_job_report saves at most one of each).
        good = [event for event in events if "unavailable" not in event.payload]
        return dict((good or events)[0].payload) if events else None

    def job_report_or_line(self, workflow_id, waits=()):
        """Source323a (A5): the saved job report; None when there is none; or, when it cannot be read, a report that
        holds only the one line saying so. `waits`: the seconds before each further try of a failed read."""
        for wait in (0, *waits):
            if wait:
                time.sleep(wait)
            try:
                return self.job_report(workflow_id)
            except Exception as noted:
                unread = noted  # A try that fails is retried (a busy record): noted only when every try failed.
        note_failure("workflow.job_report_read_failed",
                     "The saved job report could not be read on any try; the page or lead gets the line that it is not available.",
                     component="orchestration_workflow", error=unread, code="job_report_unreadable",
                     correlation={"workflow_id": workflow_id})
        return {"schema_version": 1, "unavailable": {"line": JOB_REPORT_UNAVAILABLE}}

    def page_view(self, public):
        """Source323a (A5): a workflow's view as its own page gets it: once it has finished, with its job report
        (each stopped job and what it kept), or the one line that the report is not available. One read of the
        delivery record, no waiting. Only the read that serves the workflow's page calls this
        (orchestrator_application_services, action "workflow"). read() and _projection never do, so no wait, scan
        or list of workflows pays for it."""
        if public["status"] not in _TERMINAL:
            return public
        report = self.job_report_or_line(public["workflow_id"])
        return public if report is None else {**public, "job_report": report}

    def _shown_handover(self, snapshot):
        if snapshot["status"] != "blocked" or not (snapshot["reason"] or "").startswith(HANDOVER):
            return None
        try:
            return self.handover(snapshot["workflow_id"])
        except Exception as noted:  # The workflow's view never fails on this read.
            note_failure("workflow.handover_read_failed",
                         "The saved hand-over could not be read; the workflow's view leaves it out.",
                         component="orchestration_workflow", error=noted, code="handover_unreadable",
                         correlation={"workflow_id": snapshot.get("workflow_id")})
            return None

    def _extend_root(self, config, kind, round_index=None):
        """Source309c: progress on a workflow extends its request's caps and expiry. A workflow with no request root
        (made by hand, with no completion delivery) has nothing to extend."""
        delivery = config.get("completion_delivery")
        if self.delivery_journal is None or delivery is None:
            return
        # Best-effort: growth never fails an accepted workflow or blocks a progressing round. The root's lock is a
        # try-lock shared with every reservation, so a busy moment gets a few tries over about a second.
        for attempt in range(4):
            try:
                self.delivery_journal.extend_root(delivery["root_id"], workflow_id=config["workflow_id"], kind=kind,
                                                  round_index=round_index)
                return
            except HarnessExecutionLeaseUnavailable as exc:
                error = exc
                if attempt < 3:
                    time.sleep(0.3)
            except Exception as exc:  # Anything else won't change by trying again.
                error = exc
                break
        self.fabric._emit(level="WARNING", event_type="orchestrator.workflow.root_extension_failed",
                          message="Progress did not extend this request's limits.", outcome="degraded",
                          details={"workflow_id": config["workflow_id"], "kind": kind, "round_index": round_index,
                                   "error_type": type(error).__name__})

    def _request_limits(self, config):
        """Source309c: the request's caps and expiry as they stand, shown with the workflow. Read-only."""
        delivery = config.get("completion_delivery")
        if self.delivery_journal is None or delivery is None:
            return None
        try:
            root = self.delivery_journal.root(delivery["root_id"])
        except Exception as noted:  # A read of the limits never fails the workflow's view.
            note_failure("workflow.request_limits_read_failed",
                         "The request's limits could not be read; the workflow's view leaves them out.",
                         component="orchestration_workflow", error=noted, code="request_limits_unreadable",
                         correlation={"workflow_id": config.get("workflow_id")})
            return None
        return {"workflows": len(root["workflows"]) + len(root.get("productions", {})),
                "max_workflows": root["limits"]["max_workflows"],
                "agents": len(root["capsules"]), "max_agents": root["limits"]["max_capsules"],
                "automatic_turns": len(root["turns"]) + len(root.get("production_turns", {})),
                "max_automatic_turns": root["limits"]["max_automatic_turns"],
                # Milliseconds: a nanosecond timestamp is past what a page's numbers hold exactly.
                "expires_at_ms": root["expires_at_ns"] // 1_000_000, "extensions": root.get("extensions", 0)}

    def _finish(self, journal, status, reason, *, restart=None):
        snapshot = journal.snapshot()
        if status == "accepted" and snapshot["config"]["policy"].get("remove_paths"):
            # Source232 (auditor 065128 F3): work that had to delete files is accepted only when they are gone.
            from .workflow_workspace_review import removals_left
            left = removals_left(self.fabric, snapshot["config"])
            if left:
                status, reason = "blocked", ("removal_not_done:" + ", ".join(left))[:200]
        if status == "accepted":
            # merge1 (addition 3): nothing with AR's clash marks is accepted; the reason names the files.
            marked = self._marks_left(snapshot["config"])
            if marked:
                status, reason = "blocked", ("unresolved_clash:" + ", ".join(marked))[:200]
        if status == "accepted":
            # merge1b (fix 2b): nor while a file a step changed was left as the project has it (not_written) and that
            # step's next capture has not ended; the reason names the files.
            kept = self._marks_left(snapshot["config"], kept=True)
            if kept:
                status, reason = "blocked", ("change_not_taken:" + ", ".join(kept))[:200]
        nested = getattr(self.fabric, "_nested_workflows", None)
        if nested is not None and status in {"blocked", "cancelled"}:
            nested.control_children(snapshot["config"])
        # Source318a: before the finish, so the notice reads the same every time.
        self._save_job_report(snapshot, restart if status == "blocked" and reason == RESTART_REASON else None,
                              reason=reason if status == "blocked" else None)
        finished = journal.finish(status, reason, command_id="workflow-finish-" + _hash(
            snapshot["workflow_id"], snapshot["revision"], status, reason))
        final_status = (
            finished["status"]
            if isinstance(finished, dict) and "status" in finished
            else status
        )
        comfy_status = (
            "cancelled"
            if isinstance(finished, dict) and finished.get("desired_control") == "cancelled"
            else final_status
        )
        # imgfix2 (A): every way out (accepted, blocked, cancelled) stops the ComfyUI its workers' image tools started
        # for this workflow, and only that. It never raises.
        from .cli_job_fabric import stop_workflow_comfy
        stop_workflow_comfy(self.fabric, snapshot["workflow_id"], comfy_status)
        if final_status == "accepted":
            self._extend_root(snapshot["config"], "accepted")  # Source309c
        if "repeat" in snapshot["config"]:
            self.fabric._workflow_repetitions.sync_controls(journal.snapshot())
        result = self.read(snapshot["workflow_id"])
        if final_status == "accepted":
            # Wave 15: a backup lesson after repair rounds; best-effort, it never fails the acceptance.
            try:
                from .auto_lesson_learning import record_workflow_backup_lesson
                record_workflow_backup_lesson(self.fabric, journal.snapshot(), result)
            except Exception as noted:
                note_failure("workflow.auto_lesson_failed",
                             "The accepted workflow's backup lesson could not be saved; the workflow is unaffected.",
                             component="orchestration_workflow", error=noted, code="auto_lesson_failed",
                             correlation={"workflow_id": snapshot.get("workflow_id")})
        return result

    def _stop(self, journal, cancellation=None, *, pause=True):
        snapshot = journal.snapshot()
        if snapshot["desired_control"] == "cancelled" or snapshot["status"] == "cancelled":
            saved = self._cancel_current(snapshot)
            if saved is not None and saved["operation"]["status"] not in _NATIVE_TERMINAL:
                # Saved stop intent must reach the native operation before the
                # workflow can finish. The coordinator retries its same command
                # on the next bounded tick, including after service restart.
                return self._projection(snapshot)
            if snapshot["status"] in _TERMINAL:
                return self._projection(snapshot)
            return self._finish(journal, "cancelled", "user_cancelled")
        if snapshot["status"] in _TERMINAL:
            return self._projection(snapshot)
        if cancellation is not None and cancellation.is_set():
            reason = getattr(cancellation, "reason", None) or "caller_cancelled"
            return self._finish(journal, "blocked" if reason == "workflow_deadline"
                                else "cancelled", reason)
        if pause and snapshot["desired_control"] == "paused":
            return self._projection(snapshot)
        return None

    def _run_cancellation(self, journal, caller, snapshot):
        """Source307b: the run's cancellation at the workflow's deadline (catch_all_of), refreshed from the journal."""
        return _Cancellation(journal, caller, catch_all_of(snapshot)["ends_at_ns"],
                             refresh=lambda: catch_all_of(journal.snapshot())["ends_at_ns"],
                             extend=lambda seconds, from_end_ns: self._move_for_job(journal, seconds, from_end_ns))

    def _move_for_job(self, journal, seconds, from_end_ns):
        """Source317a: record one move of the limit that ends at `from_end_ns`. That limit is this workflow's own, or
        a parent's when the parent's is the nearer one (a workflow started by another's step, or a run of a repeat
        series): a job in a child workflow is not cut by its parent's limit either. Each record refuses a move of
        an end that is not its own, so only the workflow whose limit it is gets written. Returns (is the move in a
        record, this workflow's end as its record now has it).
        Source327a (item 1): a campaign's end moves with its workflow's (catch_all_of). And when no workflow's
        record took the move, the end may be the request's own (its expiry): then the request's record is asked to
        move it, by the same seconds, never past the request's own far bound (workflow_delivery_journal). Before,
        both stood, and a job its watch vouched for was cut there."""
        def end_of(state):
            return catch_all_of(state)["ends_at_ns"]
        recorded, own_end, seen, line = False, None, set(), journal
        while line is not None and line.workflow_id not in seen:
            seen.add(line.workflow_id)
            state = line.extend_for_job(seconds, from_end_ns=from_end_ns, end_of=end_of)
            recorded = recorded or state.get("job_moved_from_ns") == from_end_ns
            if line is journal:
                own_end = end_of(state)
            config = state["config"]
            parent = config.get("repeat_parent") or config.get("completion_delivery", {}).get("parent")
            line = None if parent is None else self._journal(parent["workflow_id"])
        if not recorded:
            delivery = journal.snapshot()["config"].get("completion_delivery")
            if self.delivery_journal is not None and delivery is not None:
                recorded = self.delivery_journal.extend_for_job(
                    delivery["root_id"], workflow_id=journal.workflow_id, seconds=seconds,
                    from_end_ns=from_end_ns) is True
        return recorded, own_end

    def _prepare_refresh(self, cancellation, journal, index, workloads, context, *, recovery=None):
        prepared = self._prepare(journal, index, workloads, context, recovery=recovery)
        if prepared and isinstance(cancellation, _Cancellation):
            cancellation.refresh_now()  # Source307b: the new round's growth reaches the steps' shares now.
        return prepared

    def _round_catch_all(self, snapshot, workloads):
        """Source307b: what a new round adds to the catch-all, frozen with it: each step's allowance (learned per
        route, else its start value; its steps read it from here), the extension (3 x their sum; none for a set
        limit) and the lease its steps get (the workflow's time left once this round is added, plus 60 s to close,
        never below the configured lease, A1)."""
        config = snapshot["config"]
        limit_set = config.get("deadline_set", True)
        allowances = self.fabric.step_allowances(config["owner_capsule_id"], workloads,
                                                 workflow_id=config["workflow_id"])
        extension = 0 if limit_set else min(MAX_STEP_LEASE_SECONDS, 3 * sum(allowances.values()))
        now_ns = time.time_ns()
        ahead = dict(snapshot, rounds=[*snapshot["rounds"],
                                       {"created_at_ns": now_ns, "catch_all": {"extension_s": extension}}])
        ends = catch_all_of(ahead, now_ns=now_ns)["ends_at_ns"]
        left = -(-max(0, ends - now_ns) // 1_000_000_000)
        governor = getattr(getattr(self.fabric, "harness", None) and self.fabric.harness.runtime,
                           "resource_governor", None)
        configured = getattr(governor, "lease_duration_ns", 0) // 1_000_000_000
        lease = min(MAX_STEP_LEASE_SECONDS, max(configured, left + LEASE_CLOSE_SECONDS))
        return {"version": 1, "allowances": allowances, "extension_s": extension, "lease_s": int(lease)}

    def _prepare(self, journal, index, workloads, context, *, recovery=None):
        snapshot = journal.snapshot()
        existing = snapshot["rounds"]
        if index < len(existing):
            entry = existing[index]
            if (entry["round_index"] != index or canonical_bytes(entry["workloads"]) != canonical_bytes(workloads)
                    or canonical_bytes(entry["context"]) != canonical_bytes(context)
                    or entry.get('recovery') != recovery):
                raise _Blocked("prepared_round_mismatch")
            return True
        try:
            journal.prepare_round(index, workloads, context, created_at_ns=time.time_ns(), recovery=recovery,
                                  catch_all=self._round_catch_all(snapshot, workloads))
        except HarnessExecutionLeaseUnavailable:
            raise
        except (ValueError, RuntimeError):
            snapshot = journal.snapshot()
            if snapshot["status"] in _TERMINAL or snapshot["desired_control"] != "active":
                return False
            raise
        return True

    def _bound(self, config, entry):
        try:
            plan = self.fabric._operation_plan(entry["operation_id"])
        except RuntimeError as exc:
            if str(exc) == _MISSING_PLAN:
                return False
            raise _Blocked("operation_plan_integrity:" + str(exc)[:200]) from exc
        except KeyError:
            return False
        expected = {"owner_capsule_id": config["owner_capsule_id"],
                    "operation_id": entry["operation_id"], "created_at_ns": entry["created_at_ns"],
                    "workloads": entry["workloads"], "workflow_context": entry["context"]}
        if any(key not in plan or canonical_bytes(plan[key]) != canonical_bytes(value)
               for key, value in expected.items()):
            raise _Blocked("operation_plan_mismatch")
        saved = self._saved(entry["operation_id"])
        if saved is None:
            raise _Blocked("operation_graph_missing")
        actual = [w["workload_id"] for w in saved["operation"]["workloads"]]
        wanted = [w["workload_id"] for w in entry["workloads"]]
        if len(actual) != len(wanted) or set(actual) != set(wanted):
            raise _Blocked("operation_graph_incomplete")
        return True

    def _ensure_operation(self, journal, config, entry, cancellation):
        if self._bound(config, entry):
            return None
        error = "bound_plan_missing"
        for _ in range(2):
            stopped = self._stop(journal, cancellation)
            if stopped is not None:
                return stopped
            try:
                self.fabric.create_operation(
                    operation_id=entry["operation_id"], owner_capsule_id=config["owner_capsule_id"],
                    workloads=entry["workloads"], attached_client_ids=[],
                    command_id="workflow-create-" + _hash(entry["operation_id"]),
                    _workflow_context=entry["context"], _created_at_ns=entry["created_at_ns"],
                    # Source307b (A1): the round's steps get the lease frozen with it; an older round, the configured.
                    _lease_duration_ns=(entry["catch_all"]["lease_s"] * 1_000_000_000 if "catch_all" in entry
                                        else None))
            except HarnessExecutionLeaseUnavailable:
                raise
            except (ValueError, RuntimeError, OSError) as exc:
                error = type(exc).__name__ + ":" + str(exc)[:200]
            if self._bound(config, entry):
                return None
        raise _Blocked("operation_creation_failed:" + error)

    @staticmethod
    def _steering_manifest(saved):
        return [{"steering_id": item["steering_id"],
                 "instruction_sha256": item["instruction_sha256"]}
                for item in saved["operation"].get("steering", [])]

    def _inherit_steering(self, journal, config, entry):
        """Keep owner direction across immutable repair operations, including resume."""
        snapshot = journal.snapshot()
        if entry["round_index"] == 0:
            instructions = config.get('campaign', {}).get('steering', [])
            if not instructions:
                return
            source = {'operation': {'status': 'completed', 'steering': instructions}}
        else:
            previous = snapshot["rounds"][entry["round_index"] - 1]
            if not self._bound(config, previous):
                raise _Blocked("operation_plan_missing")
            source = self._saved(previous["operation_id"])
            self._check_operation_identity(snapshot, previous, source)
        current = self._saved(entry["operation_id"])
        self._check_operation_identity(snapshot, entry, current)
        if source["operation"]["status"] not in _NATIVE_TERMINAL:
            raise _Blocked("predecessor_not_terminal")
        inherited = self._steering_manifest(source)
        delivered = self._steering_manifest(current)
        prefix = min(len(inherited), len(delivered))
        if delivered[:prefix] != inherited[:prefix]:
            raise _Blocked("inherited_steering_mismatch")
        if len(delivered) >= len(inherited):
            return
        if any(w["state"] != "pending" for w in current["operation"]["workloads"]):
            raise _Blocked("steering_requires_review")
        for instruction in source["operation"]["steering"][len(delivered):]:
            self.fabric.control_operation(
                operation_id=entry["operation_id"], action="steer",
                command_id="workflow-steer-" + _hash(
                    snapshot["workflow_id"], entry["operation_id"],
                    instruction["steering_id"], instruction["instruction_sha256"]),
                steering_id=instruction["steering_id"], instruction=instruction["instruction"],
            )
        # Concurrent owner steering must not move older inherited instructions
        # after a newer override. Block before dispatch if their order changed.
        current = self._saved(entry["operation_id"])
        if self._steering_manifest(current)[:len(inherited)] != inherited:
            raise _Blocked("inherited_steering_mismatch")

    def _seal_stale_review(self, entry):
        """Freeze a fully drained round before inheriting its final directions.

        The supervisor's completion gate intentionally leaves stale work active.
        Hold the same execution lease and use revision fencing so a racing steer
        is either included in the frozen predecessor or refused as terminal.
        """
        authority = self.fabric._operation_authority(entry["operation_id"])
        key = "recursive-supervisor-" + hashlib.sha256(authority.stream_id.encode()).hexdigest()
        try:
            lease = authority.event_store.acquire_execution_lease(key)
        except HarnessExecutionLeaseUnavailable:
            return None
        with lease:
            for _ in range(3):
                snapshot = authority.snapshot()
                if snapshot.status in _NATIVE_TERMINAL:
                    return self._saved(entry["operation_id"])
                if (snapshot.status != "active"
                        or any(w.state != "completed" for w in snapshot.workloads)):
                    return None
                try:
                    authority.change_status(
                        "failed", expected_operation_revision=snapshot.revision,
                        observed_at_ns=max(time.time_ns(), snapshot.updated_at_ns),
                        command_id="workflow-stale-review-" + _hash(
                            entry["operation_id"], snapshot.revision),
                    )
                except DurableOperationGraphConflict:
                    if authority.snapshot().revision == snapshot.revision:
                        raise
                    continue
                return self._saved(entry["operation_id"])
        return None

    @staticmethod
    def _receipt_matches(receipt, spec):
        return (isinstance(receipt, dict) and isinstance(receipt.get("artifact"), dict)
                and all(receipt.get(key) == spec[key]
                        for key in ("workload_id", "capsule_id", "role")))

    @staticmethod
    def _review_state(key, review, states):
        expected = {"approved": "completed", "rejected": "failed"}.get(review.get("verdict"))
        if expected is None or states.get(key) != expected:
            raise _Blocked("review_state_mismatch:" + key)

    def _assess(self, original, entry, saved, frozen, *, partial=False, workspace_config=None):
        workloads = {w["workload_id"]: w for w in saved["operation"]["workloads"]}
        states = {key: w["state"] for key, w in workloads.items()}
        # Report the initiating timeout before a dependent's missing output.
        # Only this exact persisted cause is translated; no failure is retried.
        for spec in ([] if partial else entry["workloads"]):
            key = spec["workload_id"]
            if (states.get(key) == "failed"
                    and workloads[key].get("failure_reason") == "executor_error:task_timeout"):
                raise _Blocked("workload_task_timeout:" + key)
            if (states.get(key) == "failed"
                    and workloads[key].get("failure_reason") == "executor_error:ReviewApprovedFailedTest"):
                raise _Blocked("review_approved_failed_test:" + key)
            if states.get(key) == "failed" and workloads[key].get("failure_reason") == "host_test_not_runnable":
                raise _Blocked("test_command_not_runnable:" + key)
            if states.get(key) == "failed" and workloads[key].get("failure_reason") == "host_test_config_failed":
                from .workflow_test_stage import config_failure_reason  # Source303
                raise _Blocked(config_failure_reason(self.fabric, key, saved.get("outputs", {}).get(key)))
        # A failed dependency has no review receipt. Report the initiating
        # executor failure before inspecting those absent downstream outputs.
        # Rejected reviews with valid evidence remain eligible for repair.
        for spec in ([] if partial else entry["workloads"]):
            key = spec["workload_id"]
            reason = workloads[key].get("failure_reason")
            if states.get(key) == "failed" and reason == "executor_error:worker_no_change":
                # imgfix2 (C3): a fix round's worker changed nothing twice; no further review of the same candidate.
                raise _Blocked("no_progress:no_change:" + key)
            if (states.get(key) == "failed" and isinstance(reason, str)
                    and reason.startswith("executor_error:")):
                # Source281: a limit AR enforces names itself, so the person and the agent can act on it.
                raise _Blocked((reportable_reason_code(reason) or "workload_execution_failed") + ":" + key)
        # A nested parent can fail without producing an output. Surface that
        # persisted cause before checking any dependent reviewer receipt,
        # regardless of alphabetical workload order. Child details stay
        # behind the existing authorized child-workflow read boundary.
        nested_failures = {"nested_child_not_accepted", "nested_delivery_failed",
                           "nested_delivery_cancelled", "nested_delivery_indeterminate",
                           "nested_delivery_blocked"}
        for spec in ([] if partial else entry["workloads"]):
            key = spec["workload_id"]
            reason = workloads[key].get("failure_reason")
            if states.get(key) == "failed" and reason in nested_failures:
                raise _Blocked("workload_nested_failed:" + key + ":" + reason)
        receipts, outputs = saved.get("outputs", {}), dict(frozen)
        originals = {s["workload_id"]: s for s in original}
        receipt_workloads = (entry["workloads"] if partial else
                             sorted(entry["workloads"], key=lambda item: item["role"] != "worker"))
        for spec in receipt_workloads:
            key = spec["workload_id"]
            if partial and (key not in receipts or states.get(key) not in {'completed', 'failed'}):
                continue
            failed_test = workloads[key].get("failure_reason") == "host_test_failed"
            allowed = {"completed"} if spec["role"] == "worker" and not failed_test else {"completed", "failed"}
            if states.get(key) not in allowed:
                raise _Blocked("workload_state_blocked:" + key)
            if not self._receipt_matches(receipts.get(key), spec):
                raise _Blocked("missing_or_mismatched_output:" + key)
            if spec["role"] == "worker" and not failed_test:
                self._artifact(receipts[key]["artifact"])
                outputs[key] = receipts[key]
        reviews = {}
        for spec in entry["workloads"]:
            if spec["role"] != "reviewer":
                continue
            key = spec["workload_id"]
            if partial and (key not in receipts or states.get(key) not in {'completed', 'failed'}):
                continue
            original_spec = originals[key]
            _, hashes = evidence_prompt(original_spec, outputs, entry["context"],
                                        read_artifact=self._text_artifact, read_public_sources=self._public_source_evidence, read_observations=self._observation_evidence)
            review = parse_workflow_review(
                self._text_artifact(receipts[key]["artifact"]), hashes,
                plan_sha256=entry["context"]["plan_sha256"], worker_ids=original_spec["depends_on"])
            self._review_state(key, review, states)
            if review['verdict'] == 'approved' and workspace_config is not None and 'file_scopes' in workspace_config['policy']:
                from .cli_job_fabric import recorded_own_review, review_edit_dependencies, shared_edit_experiment_id
                from .recorded_model_identity import _output_record
                from .workflow_workspace_review import validate_approval as validate_source_approval
                # Source299: an own-tools reviewer read in its own copy, so AR holds no read receipts for it; its
                # evidence is AR's record of the checked copy (the step's Source298 check, made again here).
                edits = review_edit_dependencies(key, originals)
                shared_experiment_id = shared_edit_experiment_id(
                    self.fabric.task_workspace_authority,
                    edits,
                    originals,
                    workspace_config.get('original_request'),
                )
                if shared_experiment_id is None or not recorded_own_review(
                        self.fabric, worker_experiment_id=shared_experiment_id, workload_id=key,
                        content=self._text_artifact(receipts[key]["artifact"])):
                    _, completed, _ = _output_record(self.fabric, receipts[key])
                    validate_source_approval(self.fabric, workspace_config, spec,
                        operation_id=receipts[key]['operation_id'], attempt=receipts[key]['attempt'],
                        request_id=completed['request_id'])
            if review['verdict'] == 'approved' and any('test_command' in row for row in original):
                from .workflow_test_stage import validate_approval
                try:
                    validate_approval(self.fabric, original_spec, outputs)
                except (ValueError, PermissionError) as exc:
                    raise _Blocked('host_test_approval_invalid:' + key) from exc
            if receipts[key].get('steering', []) == self._steering_manifest(saved):
                reviews[key] = review
        return outputs, reviews

    def _observation_evidence(self, receipt, *, observed_outputs=None, include_execution_deadline=False):
        from .workflow_observation_evidence import observation_evidence
        return observation_evidence(self.fabric, receipt, observed_outputs=observed_outputs,
                                    include_execution_deadline=include_execution_deadline)

    def _public_source_evidence(self, receipt, *, include_failure_details=False, workflow_context=None):
        from .workflow_public_source_evidence import public_source_evidence
        owner = (None if workflow_context is None else
                 self._journal(workflow_context['workflow_id']).snapshot()['config']['owner_capsule_id'])
        return public_source_evidence(self.fabric, receipt, include_failure_details=include_failure_details,
                                      workflow_context=workflow_context, owner_capsule_id=owner)

    def run(self, *, workflow_id, run_id, cancellation=None):
        _bounded_id(run_id)
        journal = self._journal(workflow_id)
        try:
            lease = journal.execution_lease()
        except HarnessExecutionLeaseUnavailable:
            return self._projection(journal.snapshot(), override="busy")
        with lease:
            if journal.snapshot()["status"] == "blocked":
                self._recover_blocked_resources(journal)
                return self.read(workflow_id)
            try:
                result = self._drive(journal, run_id, cancellation)
            except _Blocked as exc:
                snapshot = journal.snapshot()
                if snapshot["desired_control"] == "cancelled" or snapshot["status"] == "cancelled":
                    raise
                blocked_reason = str(exc).split(":", 1)[0]  # The reason's leading code, never its text.
                # AR's own restart under a running step, and the normal endings, are no failure of the work.
                if exc.restart is None and blocked_reason not in NORMAL_BLOCKED_REASONS:
                    note_failure("workflow.blocked",
                                 "The workflow stopped as blocked; the reason is in the workflow's record and the lead's completion notice.",
                                 component="orchestration_workflow", error=exc, code="workflow_blocked",
                                 blocked_reason=blocked_reason,
                                 correlation={"workflow_id": workflow_id, "run_id": run_id},
                                 **self._blocked_passes_on(journal, blocked_reason))
                result = self._finish(journal, "blocked", str(exc)[:300], restart=exc.restart)
            snapshot = journal.snapshot()
            if snapshot["desired_control"] == "cancelled" or snapshot["status"] == "cancelled":
                return self._reconcile_cancelled(journal, run_id, cancellation)
            return result

    def _blocked_passes_on(self, journal, blocked_reason) -> dict:
        """STEP1-G (G-2 b): a block whose only reason is a failed step of the current round (workload_execution_failed)
        passes on the first failed step's code and kind when every failed step of that round was already counted by a
        row further in (recursive_operation_supervisor.counted_end, the supervisor's kept marks). Any other block has a
        reason of its own and counts; so does one whose steps' marks are not known (in doubt). Never raises."""
        try:
            if blocked_reason != "workload_execution_failed":
                return {}
            from .recursive_operation_supervisor import counted_end
            operation_id = journal.snapshot()["rounds"][-1]["operation_id"]
            return counted_end(operation_id, self.fabric._operation_authority(operation_id).snapshot()) or {}
        except Exception:
            return {}

    def _recover_blocked_resources(self, journal, *, admission_check=None):
        """Retry only interrupted resource cleanup; preserve the blocked result.

        The driver lock is held by run(). Each operation lock excludes any live
        executor before the broker verifies recorded owner/child/group evidence.
        This path cannot dispatch pending work or resolve an unknown outcome.
        """
        snapshot = journal.snapshot()
        if snapshot["status"] != "blocked":
            raise ValueError("resource-only recovery requires a blocked workflow")
        broker = self.fabric.resource_broker
        recovered = []
        for entry in snapshot["rounds"]:
            if admission_check is not None:
                admission_check()
            if not self._bound(snapshot["config"], entry):
                raise _Blocked("operation_plan_missing")
            authority = self.fabric._operation_authority(entry["operation_id"])
            key = "recursive-supervisor-" + hashlib.sha256(authority.stream_id.encode()).hexdigest()
            try:
                ownership = authority.event_store.acquire_execution_lease(key)
            except HarnessExecutionLeaseUnavailable:
                return tuple(recovered)
            with ownership:
                for state in authority.snapshot().workloads:
                    if state.state not in {"running", "cancel_requested", "failed"} or state.lease_id is None:
                        continue
                    view = broker.lease_view(state.lease_id)
                    receipt = view.receipt
                    if (receipt.fencing_token != state.fencing_token
                            or receipt.request.operation_id != entry["operation_id"]
                            or receipt.request.workload_id != state.workload_id
                            or receipt.request.owner_instance_id != state.owner_capsule_id):
                        raise ValueError("blocked workload resource receipt mismatch")
                    if admission_check is not None:
                        admission_check()
                    if broker.recover_stopped_local_requests(receipt, now_ns=time.time_ns()):
                        recovered.append(receipt.lease_id)
        return tuple(recovered)

    def _drive(self, journal, run_id, caller):
        from .cli_job_fabric import EDIT_PHASE
        from .staged_self_build import VALIDATION_PHASE

        initial = journal.snapshot()
        if "repeat_parent" in initial["config"]:
            if not self.fabric._workflow_repetitions.child_gate(journal):
                return self.read(initial["workflow_id"])
        if "repeat" in initial["config"]:
            self.fabric._workflow_repetitions.sync_controls(initial)
        self._sync_pause_control(journal)
        snapshot = journal.snapshot()
        config, workflow_id = snapshot["config"], snapshot["workflow_id"]
        original, policy = config["original_workloads"], config["policy"]
        cancellation = caller
        campaign_deadline = config.get('campaign', {}).get('root', {}).get('deadline_unix_ns')
        if snapshot["rounds"] or campaign_deadline is not None:
            cancellation = self._run_cancellation(journal, caller, snapshot)
        stopped = self._stop(journal, cancellation)
        if stopped is not None:
            return stopped
        if waiting_for_start(snapshot, time.time_ns()):
            return self.read(workflow_id)
        self._check_authority(config)
        if waiting_for_message(snapshot):
            message = self.trigger_message(snapshot)
            if message is None:
                return self.read(workflow_id)
            if message.sender_agent_id != snapshot['latest_run_request']['wait_for_message']['sender_capsule_id']:
                return self._finish(journal, 'blocked', 'trigger_sender_mismatch')
            if message.state in {'cancelled', 'rejected', 'expired'}:
                return self._finish(journal, 'blocked', 'trigger_message_inactive')
            observed = time.time_ns()
            if message.deadline_at_ms is not None and message.deadline_at_ms * 1_000_000 <= observed:
                return self._finish(journal, 'blocked', 'trigger_message_expired')
            journal.observe_message({
                **snapshot['latest_run_request']['wait_for_message'],
                'recipient_capsule_id': config['owner_capsule_id'],
                'message_sha256': hashlib.sha256(canonical_bytes(message.as_dict())).hexdigest(),
                'observed_at_ns': observed,
            })
        if "repeat" in config:
            return self.fabric._workflow_repetitions.step(journal)
        if not snapshot["rounds"]:
            from .workflow_campaigns import initial_workloads
            from .workflow_test_stage import review_can_wait
            first = initial_workloads(config)
            if review_can_wait(config):
                # Source199: the review waits; a small change whose own test passes is accepted without it.
                first = [row for row in first if row['role'] != 'reviewer']
            if not self._prepare(journal, 0, first, make_context(
                    workflow_id, 0, original, config.get('campaign', {}).get('prior_outputs', {}), [],
                    original_request=config.get('original_request'), inbox_input=config.get('inbox_input'), project_evidence=config.get('project_evidence'), context_version=config.get('context_version'))):
                return self.read(workflow_id)
            cancellation = self._run_cancellation(journal, caller, journal.snapshot())
        frozen = dict(config.get('campaign', {}).get('prior_outputs', {}))
        coverage, coverage_steering = {}, {}
        test_sources = {}  # Source257: the source each host test stage last ran on, rebuilt from the rounds on resume.
        held = set()  # merge1b (fix 5): host tests and reviews owed a run once no clash marks are left (rebuilt too).
        progress = _RepairProgress() if policy["max_repair_rounds"] is None else None  # Source305
        for index in range(MAX_ROUND_INDEX + 1):
            # Source323a (A6): read each round. A rerun after AR's restart counts as no round, so it moves the limit.
            limit = round_limit(policy, journal.snapshot()["rounds"])
            if index > limit:
                break
            stopped = self._stop(journal, cancellation)
            if stopped is not None:
                return stopped
            self._check_authority(config)
            entry = journal.snapshot()["rounds"][index]
            self.failure_recovery.validate_plan(config, entry, journal.snapshot()["rounds"])
            original = entry['context']['original_workloads']
            affected = {s["workload_id"] for s in entry["workloads"] if s["role"] == "worker"}
            for key in affected:
                frozen.pop(key, None)
            for spec in original:
                if spec["role"] == "reviewer" and (affected.intersection(spec["depends_on"])
                        or any(s["workload_id"] == spec["workload_id"] for s in entry["workloads"])):
                    coverage.pop(spec["workload_id"], None)
                    coverage_steering.pop(spec["workload_id"], None)
            stopped = self._ensure_operation(journal, config, entry, cancellation)
            if stopped is not None:
                return stopped
            stopped = self._stop(journal, cancellation)
            if stopped is not None:
                return stopped
            self._inherit_steering(journal, config, entry)
            saved = self.fabric.run_operation(
                operation_id=entry["operation_id"], run_id="workflow-run-" + _hash(run_id, entry["operation_id"]),
                max_workers=policy["max_workers"], cancellation=cancellation, _workflow_id=workflow_id)
            self._observe(entry["operation_id"], saved)
            supervisor = saved.get("supervisor_status")
            if saved.get("cleanup_error_workload_ids") or supervisor == "cleanup_failed":
                with self._lock:
                    self._observed[entry["operation_id"]] = "cleanup_failed"
                stopped = self._stop(journal, cancellation, pause=False)
                if stopped is not None:
                    return stopped
                raise _Blocked("harness_cleanup_failed")
            stopped = self._stop(journal, cancellation, pause=False)
            if stopped is not None:
                return stopped
            if supervisor in {"draining", "busy"}:
                # An existing supervisor owns its execution lease and settles
                # in-flight work. A pause is not a terminal resource failure.
                return self.read(workflow_id)
            if self._resource_status(journal.snapshot(), saved) != "clear":
                raise _Blocked("harness_resources_not_clear")
            if saved.get("indeterminate_workload_ids") or supervisor == "indeterminate":
                # Source319a: when every unknown step was left by an earlier AR process, the reason says so. (A step
                # whose own-tools job AR's record shows interrupted never gets here: the supervisor failed it, and
                # the recovery below runs it again.)
                restart = self._restart_stop(entry, saved)
                if restart is not None:
                    raise _Blocked(RESTART_REASON, restart=restart)
                raise _Blocked("indeterminate_work")
            if saved.get("blocked_reason") == "steering_requires_review":
                saved = self._seal_stale_review(entry)
                if saved is None:
                    return self.read(workflow_id)
            native = saved["operation"]["status"]
            if native == "cancelled":
                raise _Blocked("predecessor_cancelled")
            if native not in _NATIVE_TERMINAL:
                return self.read(workflow_id)
            if policy.get('failure_recovery') is not None and any(str(w.get('failure_reason', '')).startswith('executor_error:')
                                                   for w in saved['operation']['workloads'] if w['state'] == 'failed'):
                from .orchestrator_fabric import ModelRouteExecutionUnavailable
                from .workflow_failure_recovery import NotAModelFailure, NotRecoverable
                try:
                    frozen, recovered_reviews = self._assess(original, entry, saved, frozen, partial=True, workspace_config=config)
                    coverage.update(recovered_reviews)
                    self._record_reviews(workflow_id, index, recovered_reviews)  # sbfix1 (review 5).
                    coverage_steering.update({key:saved['outputs'][key].get('steering', []) for key in recovered_reviews})
                    rounds = journal.snapshot()['rounds']
                    if len(rounds) > index + 1:
                        following = rounds[index + 1]
                        if 'recovery' in following:
                            self.failure_recovery.validate_plan(config, following, rounds)
                            if following.get('recovery', {}).get('source_operation_id') != entry['operation_id']:
                                raise ValueError('recovery_round_mismatch')
                            continue  # A committed choice survives restart; never reselect it.
                        self.failure_recovery.plan(config, entry, saved, rounds[:index + 1])
                        raise ValueError('recovery_round_mismatch')
                    from .operation_debug_log import task_ids  # Source338a (B1): the plan's rows carry the task.
                    with task_ids(workflow_id=workflow_id, operation_id=entry['operation_id']):
                        effective, recovery = self.failure_recovery.plan(config, entry, saved, rounds)
                    pending = {s['workload_id'] for s in effective if
                               (s['role'] == 'worker' and s['workload_id'] not in frozen)
                               or (s['role'] == 'reviewer' and s['workload_id'] not in coverage)}
                    workers_pending = {s['workload_id'] for s in effective if s['role'] == 'worker' and s['workload_id'] in pending}
                    selected = [{**s, 'depends_on':[wid for wid in s['depends_on'] if wid in workers_pending]}
                                for s in effective if s['workload_id'] in pending]
                    context = make_context(workflow_id, index + 1, effective, frozen, [],
                                           original_request=config.get('original_request'), inbox_input=config.get('inbox_input'), project_evidence=config.get('project_evidence'), context_version=config.get('context_version'))
                    stopped = self._stop(journal, cancellation)
                    if stopped is not None:
                        return stopped
                    if not self._prepare_refresh(cancellation, journal, index + 1, selected, context, recovery=recovery):
                        return self.read(workflow_id)
                    continue
                except ModelRouteExecutionUnavailable as exc:
                    raise _Blocked('model_recovery_blocked:' + exc.code) from exc
                except NotAModelFailure as exc:
                    # No failed model call (Source136), or one that can't be retried safely (Source167): the
                    # workload's own failure below stands, and the user sees that reason.
                    log = getattr(self.fabric, 'operation_log', None)
                    if isinstance(exc, NotRecoverable) and log is not None:
                        log.emit(level='INFO', event_type='workflow.recovery.not_attempted',
                                 component='orchestration.workflow',
                                 message="Model failure recovery was not attempted; the workload's own failure stands.",
                                 # Source339a (e): the round's operation too, as the round row has (its task_ids
                                 # block above has ended by the time this handler runs).
                                 correlation={'workflow_id': workflow_id, 'operation_id': entry['operation_id']},
                                 details={'reason': str(exc)[:200]}, outcome='skipped')
                except (ValueError, KeyError, LookupError) as exc:
                    raise _Blocked('model_recovery_blocked:' + str(exc)[:200]) from exc
            try:
                from .workflow_test_stage import failed_test_findings
                # A failed test goes straight to repair, so its review has no output to assess.
                # merge1: so does a step whose capture met a clash (its files named, like a failed test's).
                clash_findings = self._clash_findings(config, original, saved)
                test_findings = failed_test_findings(self.fabric, original, saved) + clash_findings
                frozen, reviews = self._assess(original, entry, saved, frozen, partial=bool(test_findings),
                                               workspace_config=config)
            except HarnessReportableError as exc:
                # Source281: the review evidence is over a limit AR enforces; the work itself was not found invalid.
                raise _Blocked(exc.reportable_code) from exc
            except (ValueError, UnicodeError, KeyError) as exc:
                raise _Blocked("review_or_output_invalid:" + str(exc)[:200]) from exc
            coverage.update(reviews)
            # merge1b (fix 5): a round in which a capture met a clash ran its host tests and reviews on a copy whose
            # recorded files held marks (any text AR writes with marks is a clash, cli_job_fabric._take_file). They
            # do not count against their steps: only the clash findings stand, and each such test and review is held
            # and runs again, alone, once no marks are left. Decided from the saved round, so a resume walks the
            # same way.
            held, test_findings, voided = hold_checks(held, original, entry, clash_findings, test_findings)
            for key in voided:
                coverage.pop(key, None)
                coverage_steering.pop(key, None)
            # sbfix1 (4): the reviews this round counts, once each (a resume walks saved rounds again).
            self._record_reviews(workflow_id, index, {key: value for key, value in reviews.items()
                                                      if key not in voided})
            # merge1b (fix 5, round 2): every round does its bookkeeping before the held branch decides: the source
            # each host test ran on, and the steering of this round's reviews that count (never a voided one).
            unchanged = []
            if (config.get("context_version") or 0) >= 20:
                try:
                    current = _round_test_sources(self.fabric, original, saved, entry["operation_id"])
                except (ValueError, KeyError) as exc:
                    raise _Blocked("review_or_output_invalid:" + str(exc)[:200]) from exc
                if index > 0 and current and all(test_sources.get(key) == value for key, value in current.items()):
                    unchanged = sorted(current)
                test_sources.update(current)
            coverage_steering.update({key: saved["outputs"][key].get("steering", [])
                                      for key in reviews if key not in voided})
            if held and not test_findings:
                if len(journal.snapshot()["rounds"]) == index + 1:
                    marked = self._marks_left(config)
                    if marked:
                        raise _Blocked(("unresolved_clash:" + ", ".join(marked))[:200])
                    if index >= limit:
                        raise _Blocked("repair_budget_exhausted" if progress is None else "repair_round_guard")
                selected = held_round(original, held)
                context = make_context(workflow_id, index + 1, original, frozen, [],
                                       original_request=config.get('original_request'),
                                       inbox_input=config.get('inbox_input'), project_evidence=config.get('project_evidence'), context_version=config.get('context_version'))
                stopped = self._stop(journal, cancellation)
                if stopped is not None:
                    return stopped
                if not self._prepare_refresh(cancellation, journal, index + 1, selected, context):
                    return self.read(workflow_id)
                continue
            workers ={s["workload_id"] for s in original if s["role"] == "worker"}
            reviewers = {s["workload_id"] for s in original if s["role"] == "reviewer"}
            if not test_findings and not workers <= frozen.keys():
                raise _Blocked("worker_output_coverage_missing")
            if (not test_findings and reviewers and index == 0
                    and not any(row['role'] == 'reviewer' for row in entry['workloads'])):
                # Source199: round 0 held its review back. Accept on the fast-path check; otherwise the review runs
                # next, as the stale-review round below. If the check raises, the review decides.
                from .workflow_test_stage import FAST_PATH_ACCEPTED, fast_path
                try:
                    reason = fast_path(self.fabric, [row for row in original if row['role'] != 'reviewer'], frozen)
                except (ValueError, KeyError, PermissionError) as noted:
                    note_failure("workflow.fast_path_check_failed",
                                 "The fast-path check could not decide in round 0; the held-back review runs instead.",
                                 component="orchestration_workflow", error=noted, code="fast_path_unchecked",
                                 correlation={"workflow_id": workflow_id}, round_index=index)
                    reason = None
                if reason == FAST_PATH_ACCEPTED:
                    if len(journal.snapshot()["rounds"]) != index + 1:
                        raise _Blocked("unexpected_round_after_approval")
                    stopped = self._stop(journal, cancellation, pause=False)
                    return stopped if stopped is not None else self._finish(journal, "accepted", reason)
            expected_steering = self._steering_manifest(saved)
            stale = {key for key in reviewers
                     if coverage_steering.get(key) != expected_steering}
            if stale and not test_findings:
                if index >= limit:
                    raise _Blocked("steering_requires_review")
                # A fresh review checks frozen outputs before authorizing any
                # repair. Reuse reviews that already saw this exact direction.
                selected = [{**spec, "depends_on": []} for spec in original
                            if spec["workload_id"] in stale]
                context = make_context(workflow_id, index + 1, original, frozen, [],
                                       original_request=config.get('original_request'),
                                       inbox_input=config.get('inbox_input'), project_evidence=config.get('project_evidence'), context_version=config.get('context_version'))
                stopped = self._stop(journal, cancellation)
                if stopped is not None:
                    return stopped
                if not self._prepare_refresh(cancellation, journal, index + 1, selected, context):
                    return self.read(workflow_id)
                continue
            if not test_findings and not reviewers:
                # Source196, the fast path: one editing worker and its host test, no reviewer. Accepted only on its
                # own passing test of the files there now; otherwise it blocks, saying why.
                from .workflow_test_stage import FAST_PATH_ACCEPTED, fast_path
                try:
                    reason = fast_path(self.fabric, original, frozen)
                except (ValueError, KeyError, PermissionError) as exc:
                    raise _Blocked("fast_path_invalid:" + str(exc)[:200]) from exc
                if reason != FAST_PATH_ACCEPTED:
                    raise _Blocked(reason)
                if len(journal.snapshot()["rounds"]) != index + 1:
                    raise _Blocked("unexpected_round_after_approval")
                stopped = self._stop(journal, cancellation, pause=False)
                return stopped if stopped is not None else self._finish(journal, "accepted", reason)
            if not test_findings and not reviewers <= coverage.keys():
                raise _Blocked("required_review_coverage_missing")
            if not test_findings and all(coverage[key]["verdict"] == "approved" for key in reviewers):
                if len(journal.snapshot()["rounds"]) != index + 1:
                    raise _Blocked("unexpected_round_after_approval")
                stopped = self._stop(journal, cancellation, pause=False)
                # G4 (Source159): say when acceptance rests on reviewer approval alone, with no host test stage.
                tested = any('test_command' in row for row in original)
                return stopped if stopped is not None else self._finish(
                    journal, "accepted", "reviews_accepted" if tested else "reviews_accepted_untested")
            try:
                selected, findings = select_repairs(original, coverage, test_findings)
                if not selected:
                    raise ValueError("review_blocked:no_repairs")
                # OW14: stop review-only / immutable-candidate workflows instead of
                # looping across rounds when no selected worker can edit or author
                # a new candidate (e.g., max_candidates=0 review-only grant or
                # repeated identical handoff on an already-sealed candidate).
                selected_workers = [w for w in selected if w["role"] == "worker"]
                if index == 0 and selected_workers and all(
                    w.get("routing_phase") not in (AUTHOR_PHASE, COMBINED_PHASE, EDIT_PHASE, VALIDATION_PHASE)
                    and "test_command" not in w for w in selected_workers
                ) and isinstance(frozen, dict) and any(
                    self._sealed_candidate_id_from_output(frozen, wid) is not None for wid in frozen
                ):
                    raise ValueError("review_blocked:immutable_candidate")
                if selected_workers and all(
                    w.get("routing_phase") == COMBINED_PHASE and "test_command" not in w
                    for w in selected_workers
                ):
                    immutable = False
                    if index == 0:
                        tba = getattr(self.fabric, "task_build_authority", None)
                        if tba is not None:
                            try:
                                ws = tba.workflow_status(workflow_id)
                                if ws.get("state") == "granted" and ws.get("max_candidates") == 0:
                                    immutable = True
                            except Exception:
                                pass
                        if not immutable:
                            # Also check chat-request task build grant for max_candidates == 0.
                            try:
                                origin = (config.get("completion_delivery") or {}).get("origin") or {}
                                if origin.get("kind") == "user_message" and tba is not None:
                                    owner = self.fabric._chat_capsule(origin["capsule_id"])
                                    ev = self.fabric.event_store.read_event(origin["stream_id"], origin["event_id"])
                                    if ev is not None:
                                        recs = tba._records(owner, ev.correlation_id)
                                        if recs and recs[0].payload.get("options", {}).get("max_candidates") == 0:
                                            immutable = True
                            except Exception:
                                pass
                    elif index >= 1:
                        prev_round = journal.snapshot()["rounds"][index - 1]
                        prev_saved = self._saved(prev_round["operation_id"])
                        prev_outputs = (prev_saved.get("outputs") if isinstance(prev_saved, dict) else None) or {}
                        cur_round_outputs = saved.get("outputs") or {}

                        def _art_sha(mapping, wid):
                            row = mapping.get(wid) if isinstance(mapping, dict) else None
                            art = row.get("artifact") if isinstance(row, dict) else None
                            sha = art.get("sha256") if isinstance(art, dict) else None
                            return sha if isinstance(sha, str) and sha else None

                        worker_ids = [w["workload_id"] for w in selected_workers]
                        if isinstance(cur_round_outputs, dict) and all(wid in cur_round_outputs for wid in worker_ids):
                            immutable = all(
                                (sha := _art_sha(prev_outputs, wid)) is not None and sha == _art_sha(frozen, wid)
                                for wid in worker_ids
                            ) or all(
                                (cid := self._sealed_candidate_id_from_output(prev_outputs, wid)) is not None
                                and cid == self._sealed_candidate_id_from_output(frozen, wid)
                                for wid in worker_ids
                            )
                    if immutable:
                        raise ValueError("review_blocked:immutable_candidate")
                if unchanged:
                    # Source257: the repair left the tested source exactly as it was, so another round can't change
                    # the review or the test; the planning agent gets the outputs and decides.
                    raise _Blocked("no_progress:" + unchanged[0])
                # Classify nonrepairable findings even when no repair was allowed.
                # Budget exhaustion only explains an otherwise eligible repair.
                if progress is not None:
                    # Each run re-walks the saved rounds. Only the newest one is new: older rounds were offered
                    # to the root when they were newest, and are not judged again by a rule added since.
                    newest = len(journal.snapshot()["rounds"]) == index + 1
                    progress.check(findings, test_findings, newest)
                    tried = (workflow_id, index)
                    if progress.progressed and newest and tried not in self._extension_tried:
                        if len(self._extension_tried) >= 4096:
                            self._extension_tried.clear()
                        self._extension_tried.add(tried)
                        self._extend_root(config, "round", index)  # Source309c
                if index >= limit:
                    # No review was written this round, so the reason is all the planning agent gets.
                    stages = [w["workload_id"] for w in saved["operation"]["workloads"]
                              if w.get("failure_reason") == "host_test_failed"]
                    reason = "repair_budget_exhausted" if progress is None else "repair_round_guard"
                    if progress is not None and progress.progressed:
                        self._save_handover(config, index, findings, stages, original)  # Source309d
                        reason = HANDOVER
                    raise _Blocked(reason + (":failed_test:" + stages[0] if stages else ""))
                context = make_context(workflow_id, index + 1, original, frozen, findings,
                                       original_request=config.get('original_request'), inbox_input=config.get('inbox_input'), project_evidence=config.get('project_evidence'), context_version=config.get('context_version'))
            except ValueError as exc:
                raise _Blocked(str(exc)) from exc
            stopped = self._stop(journal, cancellation)
            if stopped is not None:
                return stopped
            if not self._prepare_refresh(cancellation, journal, index + 1, selected, context):
                return self.read(workflow_id)
        raise _Blocked("repair_budget_exhausted" if progress is None else "repair_round_guard")


# sbfix1 (3): said by the repeat guard when a workflow was blocked by the request's self-build candidate limit.
_LIMIT_SAID = ("This request's self-build candidate limit was used up (each sealed candidate takes one, review rounds "
               "included); the setting \"Self-build candidates per request\" sets it for new requests. ")


def _review_rows(fabric, workflow_id, round_index, reviews) -> None:
    """sbfix1 (4): one row per review a round counts: the reviewer step, its verdict, how many blocking findings, and
    each finding's step and a 16-hex hash of its words. Never the words (they stay in the review's saved output, which
    the workflow's page shows). It can't fail a round."""
    import hashlib
    try:
        for key, review in sorted(reviews.items()):
            findings = review.get("blocking_findings") or []
            # sv1 (K3): a reviewer's verdict is a decision, not a failure of AR: the row's outcome is "recorded" and the
            # verdict stays in its own key (a "rejected" outcome read as a failure; the round's own rows say that).
            fabric._emit(level="INFO", event_type="workflow.review.recorded",
                         message="A review a workflow round counts", outcome="recorded",
                         details={"workflow_id": workflow_id, "round_index": round_index, "reviewer": key,
                                  "verdict": review.get("verdict"), "blocking_count": len(findings),
                                  "findings": [{"workload_id": f.get("workload_id"),
                                                "sha16": hashlib.sha256(str(f.get("detail", "")).encode(
                                                    "utf-8")).hexdigest()[:16]} for f in findings[:32]]})
    except Exception:
        pass
