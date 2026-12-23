"""Source291 (Phase 1): watch a CLI that is doing a whole job, live, with the clocks only as a safety net.

At each moment the job is in one state, read from its event stream and its processes:
- waiting_on_model: nothing running and no model events just now; the proxy shows whether the connection is
  open and whether bytes are arriving;
- model_active: model events are arriving;
- running_tool: a command or edit started and has not finished, or tool processes are alive;
- waiting_for_input: a job process is blocked reading a terminal, or the CLI asked for approval.

Each wait has its own live check, and wrong states stop the job at once:
- the provider refuses (rate limit, sign-in, quota) or the context is full: stop with that code;
- transport retries are counted, never progress; `retry_run` in a row with no real step between stops;
- an approval or input request, or a process blocked on a terminal with nothing else happening: stop;
- the same step with the same result `loop_repeats` times in a row: stop as looping;
- no connection to the model, no events and no CPU anywhere for `connection_gone_seconds`: stop as unavailable.
A tool whose processes use no CPU or I/O for `tool_flat_seconds` is shown as "looks stuck"; a learned "normal
for this route" shows "slower than normal". Both are shown, not stopped: the no-progress limit stops them.

Safety net: `no_progress_seconds` with no event and no tool CPU/I/O, and `ceiling_seconds` for the whole job,
whether or not text has arrived. Honest limit: a provider thinking on its server and sending nothing, not even
pings, looks like an open, quiet connection. Then the learned normal for the route is the judge and the
no-progress limit the backstop.

Source317a (TRIAL17B: a workflow's time limit cut a job this watch saw as model_active, and the round's work was
lost). `vouched()` is the one question a clock asks before it ends a job: is it alive (progress within the
no-progress limit) and has it made new ground within one ceiling period. New ground is a finished step whose
(call, result) pair this job has not produced before. Inside a workflow step the ceiling no longer extends for being
alive alone: a whole period with nothing new stops the job as `nothing_new`, so a job that only thinks, or goes
round the same steps, has a last stop. A refused lease renewal is tried again while the watch vouches.

Source320a (baby step 5, build 3): the period for new ground is a window learned per route from that route's own
finished jobs (model_call_record.job_window), no longer the fixed ceiling, and it is looked at all the time, not only
when a period ends. A job that goes its window without new ground stops as `nothing_new`, inside a step or not. The
window's clock stands still while a step is open and its processes used CPU or I/O at the last sample, so one long
honest command (a test run, a build) costs the window nothing; a process an earlier step left behind (alive at two
samples in a row with no step open) does not hold it. What bounds the standing clock is `command_seconds`: when it has
stood still that long in all since the last new ground, the job stops as `long_command`. That is measured on the
clock, not on one step's age, so it also ends commands that take turns with results seen before, and every case
where the clock is held wrongly; a step whose finish line never came, or a wrapper step open around healthy inner
steps, ends nothing.
"""
from __future__ import annotations

import hashlib
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from .model_provider import ModelProviderError

_log = logging.getLogger(__name__)

STATES = ("starting", "waiting_on_model", "model_active", "running_tool", "waiting_for_input")
_READ_SYSCALL = "0"  # x86_64 read(2)
# CLI65: Linux PF_FORKNOEXEC (include/linux/sched.h), /proc/<pid>/stat flags; the kernel clears it at execve().
_PF_FORKNOEXEC = 0x40
MODEL_ACTIVE_SECONDS = 5.0
BYTES_ONLY_SECONDS = 60.0  # A stretch this long with model bytes as the only progress is counted.
MAX_JOB_PROCESSES = 4096  # A walk of the job's process tree stops here (a fork bomb is still bounded by the ceiling).
STARTUP_TOTAL_SECONDS = 90
STARTUP_IDLE_SECONDS = 60
STARTUP_STAGES = ("started", "request_read", "sdk_imported", "sdk_started")
# Source317a: one job's distinct (call, result) pairs kept, about 10 MB at most. Past it the oldest is forgotten, so
# a pair that old may count as new once more.
MAX_PAIRS_KEPT = 65536
# failfact1: why a model connection failed, as a closed set (the rows carry nothing else: no CLI text, no message, no
# header, no address, no path). Anything not recognised is "other".
FAILURE_KINDS = ("no_response", "timeout", "connection_reset", "connection_refused", "connection_timeout", "dns", "tls",
                 "http_status", "auth", "usage_limit", "rate_limit", "cli_exit", "other")
MAX_ATTEMPTS_KEPT = 16  # Seconds kept per attempt; `attempts` still counts them all, up to MAX_ATTEMPTS_COUNTED.
MAX_ATTEMPTS_COUNTED = 999  # Fix round (4): a count past it reads as this.
# The stops that are a model connection failure (fix round (2): a turn the model itself failed is not one).
_REASON_KINDS = {"rate_limited": "rate_limit", "signed_out": "auth", "quota": "usage_limit",
                 "never_connected": "no_response", "connection_gone": "no_response"}
_CONNECTION_STOPS = frozenset({"retrying", *_REASON_KINDS})
# Slice 5 (a): stops the CLI named itself that are not a connection failure. When the CLI gave an HTTP status, that
# fact reaches the rows (kind "http_status"); with none, the facts stay empty (failfact1 fix round (2)): the run's own
# code and stop already say which stop it was, and no kind is invented.
_NAMED_STOPS = frozenset({"provider_failed", "model_unavailable", "model_access_refused", "context_full"})
# Slice 5 (a): which limit each of AR's own stops is (the JobLimits field, or the learned value it read).
STOP_LIMITS = {"looping": "loop_repeats", "retrying": "retry_run", "job_ceiling": "ceiling_seconds",
               "nothing_new": "window_seconds", "long_command": "command_seconds",
               "no_progress": "no_progress_seconds", "never_connected": "never_connected_seconds",
               "connection_gone": "connection_gone_seconds", "learned_quiet": "learned_quiet",
               "lease_end": "lease",
               # Review round (8): a deadline cancel names its deadline.
               "workflow_deadline": "workflow_deadline", "application_deadline": "application_deadline"}
# Review round (5)(6): the Claude SDK's whole set of api_retry error labels. A retry's label is kept only when it is
# one of these, checked here where it is read (claude_sdk_worker runs alone and keeps the same set as _RETRY_ERRORS; a
# test holds the two equal). It goes on rows as `retry_label`, a name log_failure does not read as a code, so a row's
# code stays AR's own.
RETRY_LABELS = frozenset({"authentication_failed", "billing_error", "rate_limit", "invalid_request", "server_error",
                          "unknown", "max_output_tokens"})


def failure_fields(facts) -> dict:
    """failfact1: the four fields every row carries (None when the model connection did not fail), from a
    failure_facts() dict, re-checked so a row holds only the closed set."""
    facts = facts if isinstance(facts, dict) else {}
    kind = facts.get("failure_kind")
    attempts = facts.get("attempts")
    seconds = facts.get("attempt_seconds")
    if kind is None:
        return {"failure_kind": None, "http_status": None, "attempts": None, "attempt_seconds": None}
    kind, status = failure_kind(kind, facts.get("http_status"))
    label = facts.get("retry_label")
    return {"failure_kind": kind, "http_status": status,
            # Slice 5 (a): the SDK's own label for the last attempt (RETRY_LABELS), only when it gave one.
            **({"retry_label": label} if isinstance(label, str) and label in RETRY_LABELS else {}),
            "attempts": min(attempts, MAX_ATTEMPTS_COUNTED) if type(attempts) is int and attempts >= 0 else None,
            "attempt_seconds": [round(float(s), 3) for s in seconds[:MAX_ATTEMPTS_KEPT]
                                if type(s) in (int, float) and s >= 0] if isinstance(seconds, list) else None}


def failure_kind(kind, http_status=None) -> tuple[str, int | None]:
    """failfact1: (kind, status) cleaned to the closed set: an unknown kind is "other"; a status is a whole number
    100-599 or None."""
    status = http_status if type(http_status) is int and 100 <= http_status <= 599 else None
    return (kind if kind in FAILURE_KINDS else "other"), status


@dataclass(frozen=True)
class JobLimits:
    """Settings, with these defaults (auditor 160500/162500). The learned normal can lower `quiet_stop` only."""
    no_progress_seconds: float = 300.0
    ceiling_seconds: float = 3600.0
    loop_repeats: int = 5
    retry_run: int = 5
    tool_flat_seconds: float = 60.0
    # Ride out transient ~30 s host/router dropouts before aborting a live CLI job.
    connection_gone_seconds: float = 45.0
    never_connected_seconds: float = 60.0
    input_wait_seconds: float = 5.0
    sample_seconds: float = 2.0
    slower_than_normal_start: float = 120.0  # Until the route has learned its own.
    # Source320a: a job's commands may work this long in all without new ground (cli_job_command_minutes).
    command_seconds: float = 3600.0

    def __post_init__(self) -> None:
        if not 60 <= self.no_progress_seconds <= 3600 or not self.no_progress_seconds <= self.ceiling_seconds <= 4 * 3600:
            raise ValueError("job limits are out of range")
        if not 600 <= self.command_seconds <= 4 * 3600:
            raise ValueError("the limit for working commands is out of range")
        if not 2 <= self.loop_repeats <= 50 or not 1 <= self.retry_run <= 20:
            raise ValueError("job repeat limits are out of range")


class JobStopped(ModelProviderError):
    """A live check or the safety net stopped the job. `watch_reason` names which."""


def _stop(code: str, reason: str, message: str, said: str | None = None) -> JobStopped:
    """`said`: the stop in the lead's plain words, when the fixed words for its reason can't give its real length."""
    error = JobStopped(code, message)
    error.watch_reason = reason
    error.said = said
    return error


def _length(seconds: float) -> str:
    return f"{seconds:.0f} seconds" if seconds < 120 else f"{seconds / 60:.0f} minutes"


# Source320a: whose window it was, for the stop's words. The basis is model_call_record.job_window's.
WINDOW_WORDS = {"start": "the start value: this route has no learned window yet",
                "early": "this route's window from its first jobs",
                "learned": "this route's learned window"}


def _gone(error: BaseException) -> bool:
    """Source327a (item 3): a reading failed because its process (or thread) no longer exists. That is known: it
    ended. Any other failure (no permission, an I/O error, no file handles left, text that cannot be parsed) leaves
    the reading not known."""
    return isinstance(error, (FileNotFoundError, ProcessLookupError, NotADirectoryError))


_KNOWN_SUBCOMMANDS = frozenset({"exec", "app-server", "exec-server", "sandbox", "mcp", "resume", "login"})


def _argv_head(argv: list[str]) -> tuple[str, str]:
    arg0 = os.path.basename(argv[0]) if argv else ""
    arg1 = argv[1] if len(argv) > 1 else ""
    return arg0, arg1


def _sanitize_arg0(arg0: str) -> str:
    return "".join(ch for ch in arg0 if ch.isprintable() and not ch.isspace())[:64]


def _sanitize_arg1(arg1: str) -> str:
    if not arg1:
        return ""
    if arg1.startswith("-") and not any(ch.isspace() or not ch.isprintable() for ch in arg1):
        return arg1.split("=", 1)[0][:64]
    if arg1 in _KNOWN_SUBCOMMANDS:
        return arg1
    return "<positional>"


def _is_multicall_helper(program: str, argv: list[str]) -> bool:
    """Return True when a trusted multicall CLI binary was invoked as an internal tool helper."""
    arg0, arg1 = _argv_head(argv)
    if program == "claude":
        return arg0 == "rg" or arg1 == "--ripgrep"
    if program == "codex":
        if (
            arg0 in ("codex-linux-sandbox", "apply_patch", "applypatch")
            or arg1 in ("exec-server", "sandbox", "codex-linux-sandbox", "apply_patch", "applypatch")
            or arg1.startswith("--codex-run-as-")
        ):
            return True
        # OW18: Codex 0.172+ may pass one or more leading --config/-c flags before
        # invoking its internal sandbox/helper subcommand (never an interactive/exec agent).
        idx = 1
        while idx < len(argv):
            tok = argv[idx]
            if tok in ("-c", "--config"):
                idx += 2
                continue
            if tok.startswith("--config=") or tok.startswith("-c="):
                idx += 1
                continue
            return (
                tok in ("exec-server", "sandbox", "codex-linux-sandbox", "apply_patch", "applypatch")
                or tok.startswith("--codex-run-as-")
            )
    return False


def _is_antigravity_internal_child(argv: list[str]) -> bool:
    """Return True for Antigravity CLI's bare direct child helper (`agy` with no flags/prompt)."""
    if len(argv) != 1:
        return False
    return os.path.basename(argv[0]) == "agy"


def step_key(*parts: object) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(repr(part).encode("utf-8", errors="surrogatepass"))
        digest.update(b"\x1f")
    return digest.hexdigest()[:24]


@dataclass
class _Proc:
    ticks: int
    io: int


@dataclass
class JobWatch:
    """Fed by the CLI's parser (events) and polled by the process loop (`check`). One thread uses it."""

    limits: JobLimits = field(default_factory=JobLimits)
    proxy: object | None = None  # cli_job_proxy.JobProxy: signal() for the model connection
    agent_programs: tuple[tuple[str, str], ...] = ()  # (trusted resolved program path, family or SDK worker)
    program_roots: tuple[str, ...] = ()  # The CLI's own program folders: its processes are not "tools".
    learned_quiet: float | None = None  # The route's learned model gap once it has MIN_SAMPLES, else None.
    learned_warning: float | None = None  # The route's learned value for the warning, from the start.
    # Source320a: this route's window for new ground and where it came from ("start", "early" or "learned":
    # model_call_record.job_window). None: no record to learn from, so the ceiling.
    window: float | None = None
    window_basis: str = "start"
    on_state: Callable[[dict], None] | None = None
    clock: Callable[[], float] = time.monotonic
    proc_root: str = "/proc"
    provider: str | None = None

    def __post_init__(self) -> None:
        now = self.clock()
        self.catalog_deadline = None
        self.master_discovery = False
        self.startup_stamps = None
        self.startup_stage = "sandbox launch"
        self.vendor_started_at = None
        self._catalog_ready_at = None
        self.on_catalog_ready = None
        self.capture_discovery = None
        self.inference_refused = None
        self.catalog_delivery_failed = None
        self.started_at = now
        self.last_progress_at = now
        self.last_event_at: float | None = None
        self.last_model_event_at: float | None = None
        self.state = "starting"
        self.state_since = now
        self.note: str | None = None  # "command looks stuck", "slower than normal", ...
        self.open_tools: dict[str, float] = {}
        self.retries_in_row = 0
        self.retries_total = 0
        # failfact1: the last connection failure's kind and status, and each failed attempt's seconds.
        self.failure_kind: str | None = None
        self.failure_status: int | None = None
        self.retry_label: str | None = None  # Slice 5 (a): the SDK's own label for the last failed attempt.
        self.attempts = 0
        self.attempt_seconds: list[float] = []
        self._last_retry_at: float | None = None
        self.steps = 0
        self.events = 0
        self.recent_steps: deque[tuple[str, str]] = deque(maxlen=self.limits.loop_repeats)
        self.pending: JobStopped | None = None
        self.root_pid: int | None = None
        self._procs: dict[int, _Proc] = {}
        self._tool_pids: set[int] = set()
        # CLI65: (pid, parent, program) of agent copies deferred for one sample as forked but not yet exec'd.
        self._forking_agents: set[tuple[int, int, str]] = set()
        self._next_sample = now
        self.tool_activity_at: float | None = None
        self.cli_activity_at: float | None = None
        self.input_blocked_since: float | None = None
        self.longest_model_gap = 0.0
        self.longest_tool_run = 0.0
        self.longest_quiet = 0.0
        self._ns_level: int | None = None  # The job's namespace level in each NSpid line.
        # Stretches over BYTES_ONLY_SECONDS where model bytes were the only progress (keep-alives would show here).
        self.kept_by_bytes = 0
        self._bytes_seen_at: float | None = None
        self._other_seen_at: float | None = None
        self._bytes_only_counted = False
        self._gap_from: float | None = now
        self.stopped_by: str | None = None
        # Source307b part 2: at the ceiling a job that hasn't stalled gets another ceiling's worth (the own-tools start
        # value). Source327a (item 2): with or without a step's hard end; the job process's own far limit
        # (cli_job_runner.job_hard_seconds) bounds them all.
        self.ceiling_at = now + self.limits.ceiling_seconds
        self.ceiling_extensions = 0
        # The step's lease (step_lease.current() as the job starts) and its hard end (a pause moves it): the lease is
        # renewed to cover the job. Unset outside a step.
        self.lease = None
        self.hard_end: Callable[[], int | None] | None = None
        self._lease_reach: int | None = None
        self._lease_retry_at = now
        # Source317a: new ground, and what a clock that asks vouched() needs. `finished` is set by the runner when the
        # job's process has ended (not named `ended`: a call watch has that name, and code that reads it expects one).
        self._pairs: dict[tuple[str, str], None] = {}
        self.new_steps = 0
        self.new_ground_at: float | None = None
        self.finished = False
        # Source320a: (seconds without new ground, counted up to when, is the clock standing still, seconds it has
        # stood still since the last new ground). One value, replaced whole: vouched() reads it from other threads.
        self._ground: tuple[float, float, bool, float] = (0.0, now, False, 0.0)
        self.longest_no_new = 0.0
        # Tool processes an earlier step left behind (a server it started): alive at two samples in a row with no
        # step open at either. One look is not enough: a job's lines are read in batches, so a command can be seen
        # a moment before its own step's start line is, and a step's own command must never be taken for one.
        self._left_behind: set[int] = set()
        self._seen_idle: set[int] = set()  # Alive at the last sample, with no step open then.
        self.stop_said: str | None = None
        # Source327a (item 3): samples in which a process reading could not be taken (not: the process was gone).
        # Such a sample is "not known", never "idle" (_sample).
        self.unread_samples = 0
        self._sample_unread = False
        # 5b: AR's chat tool server holds a real card inside the CLI's call (hold_card, from the server's thread; one
        # value replaced whole). While it is held the job waits on the person, not on itself: the watch's own clocks
        # stand still and resume as they were (`_card_ground`) when the hold ends.
        self.card_since: float | None = None
        self._card_ground: tuple[float, float] | None = None
        self.card_seconds = 0.0

    def hold_card(self, held: bool) -> None:
        """5b: only AR's chat tool server calls this, around a card the executor wrote; nothing the job prints can."""
        self.card_since = self.clock() if held else None

    def _card(self, now: float) -> bool:
        """5b: True while a card is held. When the hold ends, the window and command clocks and the quiet clock (fix
        round (5)) go on from where they stood when it began, so the wait is in none of them and quiet time before the
        card still counts."""
        since = self.card_since
        if since is not None:
            if self._card_ground is None:
                began = min(now, since)  # Where the clocks stood when the hold began (not when a check first saw it).
                self._card_ground = (self._no_new(began), self._stood(began), max(0.0, began - self.last_progress_at))
                self._card_started = began
            return True
        if self._card_ground is not None:
            no_new, stood, quiet = self._card_ground
            self._ground = (no_new, now, self._ground[2], stood)
            self.card_seconds += max(0.0, now - self._card_started)
            self._card_ground = None
            self.last_progress_at = max(self.last_progress_at, now - quiet)
        return False

    # Events from the parser ------------------------------------------------------------------------------
    def _event(self, now: float) -> None:
        self.events += 1
        self.last_event_at = now
        self.last_progress_at = now

    def model_event(self) -> None:
        now = self.clock()
        self._event(now)
        if self._gap_from is not None and not self.open_tools:
            self.longest_model_gap = max(self.longest_model_gap, now - self._gap_from)
        self._gap_from = now
        self.last_model_event_at = now
        self.retries_in_row = 0
        self._recovered()
        if not self.open_tools:
            self._set_state("model_active", now)

    def other_event(self) -> None:
        self._event(self.clock())

    def tool_started(self, key: str, label: str = "") -> None:
        now = self.clock()
        self._event(now)
        self.retries_in_row = 0
        self._recovered()
        self.open_tools[key] = now
        self._set_state("running_tool", now, note=None, step=label[:200] or None)

    def tool_finished(self, key: str, step: str, result: str, label: str = "") -> None:
        """`step` and `result` are hashes of the call and what it returned: equal pairs in a row mean a loop."""
        now = self.clock()
        self._event(now)
        self.retries_in_row = 0
        self._recovered()
        self.steps += 1
        started = self.open_tools.pop(key, None)
        if started is not None:
            self.longest_tool_run = max(self.longest_tool_run, now - started)
        if not self.open_tools:
            self._count(now, held=False)  # Source320a: no step is open any more, so the window's clock runs.
        self.recent_steps.append((step, result))
        if (step, result) not in self._pairs:  # Source317a: new ground.
            if len(self._pairs) >= MAX_PAIRS_KEPT:
                del self._pairs[next(iter(self._pairs))]
            self._pairs[(step, result)] = None
            self.new_steps += 1
            self.new_ground_at = now
            self.longest_no_new = max(self.longest_no_new, self._no_new(now))
            self._count(now, reset=True)
        if (len(self.recent_steps) == self.limits.loop_repeats
                and len(set(self.recent_steps)) == 1 and self.pending is None):
            self.pending = _stop("job_looping", "looping",
                                 f"The same step returned the same result {self.limits.loop_repeats} times in a row")
            self.note = label[:200] or None
        self._gap_from = now
        if not self.open_tools:
            self._set_state("waiting_on_model", now)

    def _attempt(self, kind, http_status, code=None) -> None:
        """failfact1: one failed attempt: its kind and status, and its seconds since the last event or retry. Slice 5
        (a): and the CLI's own label for it, when it gave one."""
        now = self.clock()
        start = max(t for t in (self.last_event_at, self._last_retry_at, self.started_at) if t is not None)
        self.failure_kind, self.failure_status = failure_kind(kind, http_status)
        self.retry_label = code if isinstance(code, str) and code in RETRY_LABELS else None
        self.attempts = min(self.attempts + 1, MAX_ATTEMPTS_COUNTED)
        if len(self.attempt_seconds) < MAX_ATTEMPTS_KEPT:
            self.attempt_seconds.append(round(max(0.0, now - start), 3))
        self._last_retry_at = now

    def _recovered(self) -> None:
        """failfact1 fix round (1): the call came back (a model or tool event): its failed attempts are over. A stop
        already asked for keeps its facts."""
        if self.pending is None and self.failure_kind is not None:
            self.failure_kind, self.failure_status, self.attempts = None, None, 0
            self.retry_label = None
            self.attempt_seconds = []

    def retry(self, kind: str = "other", http_status: int | None = None, code: str | None = None) -> None:
        """A transport retry inside the CLI: shown and counted, never progress. failfact1: with what the CLI said of
        it, as a kind of FAILURE_KINDS and an HTTP status (or None); slice 5 (a): and its own label (or None)."""
        if self.pending is None:
            self._attempt(kind, http_status, code)
        self.retries_in_row += 1
        self.retries_total += 1
        self.note = f"model connection retry {self.retries_in_row}"
        if self.retries_in_row >= self.limits.retry_run and self.pending is None:
            self.pending = _stop("provider_unavailable", "retrying",
                                 f"The model connection failed {self.retries_in_row} times in a row")
        self._emit()

    def failure(self, code: str, reason: str, message: str, kind: str | None = None,
                http_status: int | None = None) -> None:
        """Rate limit, sign-in, quota, context full, approval: stop at once. The first one stands. failfact1: a
        connection failure (rate limit, sign-in, quota, a failed CLI turn) is kept as its kind and status."""
        if self.pending is None:
            if reason in _NAMED_STOPS:
                # Review round (4): a stop the CLI named carries only its own facts: the earlier retries' kind, status,
                # attempts, seconds and label are cleared first, and an attempt is recorded only with its own status.
                self.failure_kind, self.failure_status, self.attempts = None, None, 0
                self.retry_label = None
                self.attempt_seconds = []
                if http_status is not None:
                    self._attempt(kind or "http_status", http_status)
            elif kind is not None or reason in _REASON_KINDS:
                self._attempt(kind or _REASON_KINDS[reason], http_status)
            self.pending = _stop(code, reason, message)
        if reason == "approval_requested":
            self._set_state("waiting_for_input", self.clock(), note="asked for approval")

    # The process loop ------------------------------------------------------------------------------------
    def bind_process(self, pid: int) -> None:
        self.root_pid = pid

    def past_backstop(self, deadline: float) -> bool:
        del deadline  # A job has its own ceiling, whether or not text has arrived.
        return False

    @property
    def window_seconds(self) -> float:
        """Source320a: the window in force. Its own bounds: never under the alive limit, never over the ceiling."""
        if self.window is None:
            return self.limits.ceiling_seconds
        return min(self.limits.ceiling_seconds, max(self.limits.no_progress_seconds, self.window))

    def _no_new(self, now: float) -> float:
        """Source320a: seconds without new ground up to `now` (from the job's start, before its first new step), the
        time its clock stood still left out. Only reads."""
        counted, at, held, _ = self._ground
        return counted if held else counted + max(0.0, now - at)

    def _stood(self, now: float) -> float:
        """Source320a: seconds the window's clock has stood still, in all, since the last new ground. Only reads."""
        _, at, held, stood = self._ground
        return stood + max(0.0, now - at) if held else stood

    def _count(self, now: float, *, held: bool | None = None, reset: bool = False) -> None:
        """Count up to `now` under the state that held until now, then stand still or run on as `held` says. New
        ground (`reset`) starts both counts again."""
        state = self._ground[2] if held is None else held
        self._ground = (0.0, now, state, 0.0) if reset else (self._no_new(now), now, state, self._stood(now))

    def vouched(self) -> bool:
        """Source317a: the watch vouches for a running job that is alive (progress within the no-progress limit) and
        has made new ground within its window (Source320a; from its start, before its first finished step). A clock
        asks this before it ends a job. Read from other threads: plain values only."""
        if self.finished or self.pending is not None or self.stopped_by is not None:
            return False
        if self.card_since is not None:
            return True  # 5b: waiting on the person's card, which has its own bound.
        now = self.clock()
        if self.master_discovery and self.catalog_deadline is not None:
            return now < self.catalog_deadline
        if now - self.last_progress_at >= self.limits.no_progress_seconds:
            return False
        return self._no_new(now) < self.window_seconds

    def named_stop(self) -> None:
        """Raise the stop a line of the job has already asked for, if any; nothing else is looked at. Source326a:
        the job's runner asks this once more after the lines a CLI printed as it exited have been read."""
        if self.inference_refused is not None and self.inference_refused.is_set():
            self.failure("cli_tool_bridge_unavailable", "response_before_list",
                         "The agent began answering before AR delivered its tool list")
        if self.inference_refused is not None and self.proxy.worker_hooks_missing.is_set():
            self.failure("cli_tool_bridge_unavailable", "catalog_hooks_missing",
                         "The agent did not activate AR's startup tool checks")
        if self.pending is not None:
            self._raise(self.pending)

    def start_discovery(self, read_stamps, seconds):
        self.master_discovery = read_stamps is not None
        self.startup_stamps = read_stamps
        self.discovery_seconds = seconds
        self._startup_since = self.clock()
        self._startup_rank = -1
        self._next_startup_sample = self._startup_since
        self._startup_cap = self._startup_since + STARTUP_TOTAL_SECONDS
        self.catalog_deadline = self._startup_since + (min(STARTUP_IDLE_SECONDS, STARTUP_TOTAL_SECONDS)
                                                      if self.master_discovery else seconds)

    def _sample_startup(self, now):
        if now < self._next_startup_sample and now < self.catalog_deadline:
            return
        self._next_startup_sample = now + 1
        stamps = self.startup_stamps()
        for rank, stage in enumerate(STARTUP_STAGES):
            at = stamps.get(stage)
            if rank > self._startup_rank and at is not None and self._startup_since <= at <= min(self.catalog_deadline, now):
                self._startup_rank, self.startup_stage = rank, stage
                self.catalog_deadline = min(self._startup_cap, at + STARTUP_IDLE_SECONDS)
        vendor = stamps.get("vendor_started")
        if vendor is not None and self._startup_since <= vendor <= now:
            self.vendor_started_at = min(vendor, self.vendor_started_at or vendor)
        if self.vendor_started_at is not None and self.vendor_started_at <= self.catalog_deadline:
            self.startup_stage = "vendor_started"
            self.catalog_deadline = self.vendor_started_at + self.discovery_seconds
            self.startup_stamps = None

    def check(self) -> None:
        now = self.clock()
        discovering = self.catalog_deadline is not None and not self.proxy.catalog_ready.is_set()
        if discovering:
            if self.startup_stamps is not None:
                self._sample_startup(now)
            if self.catalog_delivery_failed is not None and self.catalog_delivery_failed.is_set():
                self.failure("cli_tool_bridge_unavailable", "list_undelivered", "The CLI did not receive AR's tool list")
            elif now >= self.catalog_deadline:
                if self.capture_discovery is not None:
                    self.capture_discovery()
                reason = "startup_stalled" if self.startup_stamps is not None else "bridge_refused"
                self.failure("cli_tool_bridge_unavailable", reason, "The CLI did not load AR's tool catalog")
        elif self.catalog_deadline is not None:
            self.catalog_deadline = None
            self.startup_stamps = None
            if self.master_discovery:
                self._catalog_ready_at = self.last_progress_at = now
                self._count(now, reset=True)
            if self.on_catalog_ready is not None:
                self.on_catalog_ready()
        self.named_stop()
        if self._card(now):
            if self.provider and now >= self._next_sample:
                self._next_sample = now + self.limits.sample_seconds
                self._check_agents(self._job_pids())
                self.named_stop()
            # 5b: a held card. The lease stays covered and the ceiling renews; the job's other clocks wait for it.
            if now >= self.ceiling_at:
                self.ceiling_at = now + self.limits.ceiling_seconds
                self.ceiling_extensions += 1
            self._cover_lease(now)
            return
        if now >= self._next_sample:
            self._next_sample = now + self.limits.sample_seconds
            self._sample(now)
            if self.pending is not None:
                self._raise(self.pending)
        self._bytes_progress()
        if discovering and self.master_discovery:
            # Process boundaries and cancellation remain active; silence before discovery is not a model stall.
            self._cover_lease(now)
            return
        # Source327a (item 2): outside a workflow step too, the ceiling renews for a job that is alive (below); the
        # window for new ground and the limit for working commands end it, as they do inside a step. Before, a job
        # with no step's hard end stopped here at its first ceiling however well it was working.
        if now >= self.ceiling_at and now - self.last_progress_at >= self.limits.no_progress_seconds:
            self._raise(_stop("timeout", "job_ceiling",
                              f"The job reached its {self.limits.ceiling_seconds / 60:.0f}-minute ceiling"))
        # Source317a: alive is not enough. Source320a: the job must make new ground within its route's window, and
        # that is looked at here every time, not only when a period ends.
        if self._no_new(now) >= self.window_seconds:
            whose = WINDOW_WORDS.get(self.window_basis if self.window is not None else "start", self.window_basis)
            length = _length(self.window_seconds)
            self._raise(_stop("timeout", "nothing_new",
                              f"The job was busy for {length} without one new step result ({whose})",
                              f"it was busy but did nothing new for {length} ({whose})"))
        if self._stood(now) >= self.limits.command_seconds:
            # Source320a: the window's clock stands still under working commands, so the standing itself is bounded.
            length = _length(self.limits.command_seconds)
            self._raise(_stop("timeout", "long_command",
                              f"The job's commands worked for {length} without one new step result",
                              f"its commands kept working for {length} without one new result"))
        if now >= self.ceiling_at:
            self.ceiling_at = now + self.limits.ceiling_seconds
            self.ceiling_extensions += 1
        self._cover_lease(now)
        if now - self.last_progress_at >= self.limits.no_progress_seconds:
            self._raise(_stop("timeout", "no_progress",
                              f"The job made no progress for {self.limits.no_progress_seconds:.0f} seconds"))
        if self.state == "model_active" and self.last_model_event_at is not None \
                and now - self.last_model_event_at >= MODEL_ACTIVE_SECONDS:
            self._set_state("waiting_on_model", now)
        if self.state in ("waiting_on_model", "starting"):
            self._check_model_wait(now)

    def _hard_end_ns(self) -> int | None:
        """The step's hard end now (a pause moves it); None outside a step or when it can't be read."""
        try:
            return None if self.hard_end is None else self.hard_end()
        except Exception:
            return None

    def _cover_lease(self, now: float) -> None:
        """Source307b part 2: the step's lease covers the job until its ceiling or its step's hard end, whichever is
        first, plus a minute; it is renewed as either moves (a ceiling extension, a pause, its workflow's limit).
        Refused, the job runs as far as the lease reaches. Source317a: while the watch vouches for the job the renewal
        is tried again at each sample; the job stops at the lease's reach only if it is still refused then."""
        if self.lease is None:
            return
        wall = time.time_ns()
        needed = wall + int((self.ceiling_at - now) * 1_000_000_000)
        hard = self._hard_end_ns()
        if hard is not None:
            needed = min(needed, hard)
        if needed <= self.lease.close_ns:
            self._lease_reach = None  # The lease reaches far enough (another holder may have renewed it).
        elif self._lease_reach is None or (now >= self._lease_retry_at and self.vouched()):
            reach = self.lease.cover(needed)
            self._lease_retry_at = now + self.limits.sample_seconds
            self._lease_reach = reach if reach < needed else None
        if self._lease_reach is not None and wall >= self._lease_reach:
            self._raise(_stop("timeout", "lease_end", "The job's resource lease could not be extended"))

    def _bytes_progress(self) -> None:
        """Source292 (auditor 172000 item 7): model bytes arriving through the proxy are progress, as the model is
        working even when the CLI prints nothing (a long reasoning item). The ceiling stays the backstop.
        Phase 2: only bytes from the CLI's own model and login hosts count; other hosts' bytes are a tool's I/O while
        a tool runs and nothing otherwise, so telemetry or a background connection can't keep a stuck job alive."""
        signal = self.proxy.signal() if self.proxy is not None else None
        if not signal:
            return
        other = signal.get("last_receive_at")
        if other is not None and other != self._other_seen_at:
            self._other_seen_at = other
            if self.open_tools and other != signal.get("model_receive_at"):
                self.tool_activity_at = max(self.tool_activity_at or other, other)
        received = signal.get("model_receive_at")
        if received is None or received == self._bytes_seen_at:
            return
        self._bytes_seen_at = received
        if received > self.last_progress_at:
            others = [t for t in (self.last_event_at, self.tool_activity_at, self.cli_activity_at) if t is not None]
            if received - max(others or [self.started_at]) >= BYTES_ONLY_SECONDS:
                if not self._bytes_only_counted:
                    self.kept_by_bytes += 1
                    self._bytes_only_counted = True
            else:
                self._bytes_only_counted = False
            self.last_progress_at = received

    def job_ended(self) -> None:
        """The job's process has ended: it is never vouched for again (Source317a), and its stretch without new
        ground ends here, not when its summary is read."""
        self._count(self.clock(), held=True)
        self.finished = True

    def _raise(self, error: JobStopped) -> None:
        if error.watch_reason in ("never_connected", "connection_gone"):
            self._attempt(_REASON_KINDS[error.watch_reason], None)  # failfact1: no answer came.
        self.stopped_by = error.watch_reason
        self.stop_said = getattr(error, "said", None)
        raise error

    def _check_model_wait(self, now: float) -> None:
        signal = self.proxy.signal() if self.proxy is not None else None
        quiet_since = max(t for t in (self.last_event_at, self.cli_activity_at, self.tool_activity_at,
                                        self._catalog_ready_at, self.started_at) if t is not None)
        if signal is not None:
            if signal["opened_total"] == 0:
                if now - quiet_since >= self.limits.never_connected_seconds:
                    self._raise(_stop("provider_unavailable", "never_connected",
                                      "The CLI never connected to its model"))
            elif signal["open"] == 0:
                closed = signal["last_close_at"] or quiet_since
                if now - max(closed, quiet_since) >= self.limits.connection_gone_seconds:
                    self._raise(_stop("provider_unavailable", "connection_gone",
                                      "The model connection closed and nothing else is happening"))
            else:
                last_bytes = signal.get("model_receive_at") or quiet_since
                quiet = now - max(last_bytes, quiet_since)
                self.longest_quiet = max(self.longest_quiet, quiet)
                warning = self.learned_warning or self.limits.slower_than_normal_start
                note = "slower than normal" if quiet >= warning else (
                    "model working" if signal.get("model_receive_at") and now - signal["model_receive_at"] < 5 else None)
                if note != self.note:
                    self.note = note
                    self._emit()
                if self.learned_quiet is not None and quiet >= self.learned_quiet:
                    self._raise(_stop("timeout", "learned_quiet",
                                      f"The model went quiet longer than this route's learned limit "
                                      f"({self.learned_quiet:.0f} seconds)"))

    # Processes in the job's pid namespace -----------------------------------------------------------------
    def _nspid(self, pid: int) -> list[str]:
        status = open(f"{self.proc_root}/{pid}/status").read()
        return next((line.split()[1:] for line in status.splitlines() if line.startswith("NSpid:")), [])

    def _job_pids(self) -> list[int]:
        """Every descendant of the job's root process (bwrap), found by walking each thread's children. A CLI's own
        sandbox (Codex's nested bwrap) puts its tools in a further pid namespace; they are still the job's."""
        if self.root_pid is None:
            return []
        found, seen, queue = [], set(), [self.root_pid]
        self._parents = {}
        while queue and len(found) < MAX_JOB_PROCESSES:
            parent = queue.pop()
            try:
                threads = os.listdir(f"{self.proc_root}/{parent}/task")
            except OSError as error:
                self._sample_unread |= not _gone(error)
                continue
            for thread in threads:
                if len(found) >= MAX_JOB_PROCESSES:
                    break
                try:
                    with open(f"{self.proc_root}/{parent}/task/{thread}/children") as handle:
                        children = handle.read().split()
                except OSError as error:
                    self._sample_unread |= not _gone(error)
                    continue
                for child in children:
                    if len(found) >= MAX_JOB_PROCESSES:
                        break
                    pid = int(child)
                    if pid not in seen:
                        seen.add(pid)
                        self._parents[pid] = parent
                        found.append(pid)
                        queue.append(pid)
        if self._ns_level is None and found:
            try:
                self._ns_level = len(self._nspid(found[0])) - 1  # bwrap's reaper: pid 1 of the job's namespace
            except (OSError, IndexError):
                pass
        return found

    def discovery_children(self):
        """Sample the vendor agent before kill. The SDK worker and bwrap have children of their own."""
        pids = self._job_pids()
        parents = set(getattr(self, "_parents", {}).values())
        agents = [pid for pid in pids if self._agent_program(pid) in ("claude", "cli.js", "codex", "grok")]
        complete = self.root_pid is not None and not self._sample_unread and len(pids) < MAX_JOB_PROCESSES
        seen = bool(agents)
        return {"agent_process_seen": seen,
                "agent_has_child": True if any(pid in parents for pid in agents) else False if complete else None}

    def _is_cli(self, pid: int) -> bool:
        try:
            nspid = self._nspid(pid)
            level = self._ns_level if self._ns_level is not None else len(nspid) - 1
            if level < len(nspid) and nspid[level] in ("1", "2"):
                return True  # bwrap's reaper and the gate that became the CLI, in the job's own namespace
            exe = os.readlink(f"{self.proc_root}/{pid}/exe")
            if any(exe.startswith(root.rstrip("/") + "/") for root in self.program_roots):
                return True
            return self._agent_program(pid) is not None
        except OSError as error:
            self._sample_unread |= not _gone(error)
            return True  # Gone or unreadable: not a tool we can judge.

    def _read_argv(self, pid: int) -> list[str]:
        with open(f"{self.proc_root}/{pid}/cmdline", "rb") as stream:
            return [os.fsdecode(arg) for arg in stream.read(8192).split(b"\0") if arg]

    def _cmdline_head(self, pid: int) -> tuple[str, str]:
        try:
            argv = self._read_argv(pid)
        except OSError:
            return "", ""
        arg0, arg1 = _argv_head(argv)
        return _sanitize_arg0(arg0), _sanitize_arg1(arg1)

    def _agent_program(self, pid):
        """Match the actual executable, or the exact installed entry point of an interpreter."""
        try:
            root = f"{self.proc_root}/{pid}"
            exe = os.path.realpath(os.readlink(root + "/exe"))
            trusted = dict(self.agent_programs)
            argv = self._read_argv(pid)
            program = trusted.get(exe)
            if program and _is_multicall_helper(program, argv):
                return None
            if program:
                return program
            if os.path.basename(exe).startswith(("python", "node", "bun")):
                for arg in argv[1:]:
                    if arg in ("-c", "-m", "-e", "--eval"):
                        return None
                    if not arg.startswith("-"):
                        path = arg if os.path.isabs(arg) else os.path.join(os.readlink(root + "/cwd"), arg)
                        return trusted.get(os.path.realpath(path))
        except OSError:
            pass
        return None

    def _is_fork_before_exec(self, pid: int) -> bool:
        """CLI65: the process was forked and has not called execve() yet (PF_FORKNOEXEC). Unreadable: False."""
        try:
            with open(f"{self.proc_root}/{pid}/stat", "rb") as stream:
                fields = stream.read().rsplit(b")", 1)[1].split()
            return bool(int(fields[6]) & _PF_FORKNOEXEC)
        except (OSError, ValueError, IndexError):
            return False

    def _read_argv_safe(self, pid: int) -> list[str]:
        try:
            return self._read_argv(pid)
        except OSError:
            return []

    def _check_agents(self, pids):
        detected = [(pid, program) for pid in pids if (program := self._agent_program(pid))]
        by_pid = dict(detected)
        programs = set()
        next_forking: set[tuple[int, int, str]] = set()
        agy_helpers_per_parent: dict[int, int] = {}
        for pid, program in detected:
            family = "claude" if program == "cli.js" else program.split("_")[0].split(".")[0]
            parent = getattr(self, "_parents", {}).get(pid)
            provider_mismatch = bool(self.provider and family != self.provider.removesuffix("-sdk"))
            untrusted_parent = bool(parent and parent != self.root_pid and not self._is_cli(parent))
            # CLI65: an agent's own fork shows the agent's exe and cmdline until its execve(). Defer that copy for
            # one sample only; still there with PF_FORKNOEXEC on the next sample, it fails closed below.
            if (not provider_mismatch and not untrusted_parent and parent is not None
                    and by_pid.get(parent) == program and self._is_fork_before_exec(pid)):
                key = (pid, parent, program)
                if key not in self._forking_agents:
                    next_forking.add(key)
                    continue
            # Antigravity (`agy`) spawns a direct bare internal helper child (`argv == ["agy"]`) whose parent is
            # the legitimate `antigravity` root process. Allow up to 4 such direct internal helpers per parent;
            # any prompt/flag invocation, bash-spawned `agy`, or cross-provider CLI still fails closed below.
            if (self.provider == "antigravity" and program == "antigravity"
                    and not provider_mismatch and not untrusted_parent
                    and parent is not None and by_pid.get(parent) == "antigravity"
                    and _is_antigravity_internal_child(self._read_argv_safe(pid))):
                count = agy_helpers_per_parent.get(parent, 0) + 1
                if count <= 4:
                    agy_helpers_per_parent[parent] = count
                    continue
            if self.vendor_started_at is None and program in ("claude", "cli.js", "codex", "grok", "antigravity"):
                self.vendor_started_at = self.clock()
            if program in programs or provider_mismatch or untrusted_parent:
                arg0, arg1 = self._cmdline_head(pid)
                _log.warning(
                    "second_agent detected: pid=%s program=%s arg0=%s arg1=%s parent=%s provider=%s",
                    pid, program, arg0, arg1, parent, self.provider,
                )
                self.failure("cli_tool_boundary", "second_agent", "A second agent process started in the job")
                return
            programs.add(program)
        self._forking_agents = next_forking

    def _usage(self, pid: int) -> _Proc | None:
        try:
            fields = open(f"{self.proc_root}/{pid}/stat", "rb").read().rsplit(b")", 1)[1].split()
            ticks = int(fields[11]) + int(fields[12])
            io = 0
            for line in open(f"{self.proc_root}/{pid}/io").read().splitlines():
                if line.startswith(("rchar:", "wchar:")):
                    io += int(line.split()[1])
            return _Proc(ticks, io)
        except (OSError, ValueError, IndexError) as error:
            self._sample_unread |= not _gone(error)
            return None

    def _blocked_on_terminal(self, pid: int) -> bool:
        try:
            call = open(f"{self.proc_root}/{pid}/syscall").read().split()
            if len(call) < 2 or call[0] != _READ_SYSCALL or int(call[1], 16) != 0:
                return False
            target = os.readlink(f"{self.proc_root}/{pid}/fd/0")
            return target.startswith(("/dev/pts/", "/dev/tty", "/dev/console"))
        except (OSError, ValueError):
            return False

    def _sample(self, now: float) -> None:
        self._sample_unread = False
        pids = self._job_pids()
        seen, tools, cli_moved, tool_moved, blocked = {}, set(), False, False, False
        worked: set[int] = set()  # Source320a: the tool processes that used CPU or I/O since the last sample.
        self._check_agents(pids)
        if self.pending:
            return
        for pid in pids:
            usage = self._usage(pid)
            if usage is None:
                continue
            seen[pid] = usage
            before = self._procs.get(pid)
            moved = before is None or usage.ticks != before.ticks or usage.io != before.io
            if self._is_cli(pid):
                cli_moved |= moved and before is not None
            else:
                tools.add(pid)
                tool_moved |= moved
                if moved:
                    worked.add(pid)
            blocked |= self._blocked_on_terminal(pid)
        if tools != self._tool_pids:
            tool_moved = True  # A tool process started or ended.
            worked |= tools ^ self._tool_pids
        # Source320a: the window's clock stands still only while a step is open and a process of its own worked.
        self._left_behind = (self._left_behind | (set() if self.open_tools else self._seen_idle)) & tools
        self._seen_idle = set() if self.open_tools else set(tools)
        # Source327a (item 3): a reading that could not be taken says nothing about whether the job's processes
        # worked. Before, it counted as "did not work": the window's clock ran, and the no-progress limit counted,
        # under a command that was working. Now such a sample is not known: under an open step the window's clock
        # stands still as if a process had worked (what bounds that is the limit for working commands, as for every
        # standing clock), and it is no stretch without progress. It is counted for the job's record.
        unread = self._sample_unread
        self._count(now, held=bool(self.open_tools) and (unread or bool(worked - self._left_behind)))
        if unread:
            self.unread_samples += 1
            self.last_progress_at = now
        self._procs, self._tool_pids = seen, tools
        if cli_moved:
            self.cli_activity_at = now
        if tool_moved:
            self.tool_activity_at = now
            self.last_progress_at = now
        if tools and self.state != "running_tool":
            self._set_state("running_tool", now)
        elif tools and self.tool_activity_at is not None and now - self.tool_activity_at >= self.limits.tool_flat_seconds:
            if self.note != "command looks stuck":
                self.note = "command looks stuck"
                self._emit()
        elif not tools and not self.open_tools and self.state == "running_tool":
            self._set_state("waiting_on_model", now)
        recent = max(t for t in (self.last_event_at, self.started_at) if t is not None)
        signal = self.proxy.signal() if self.proxy is not None else None
        bytes_recent = signal is not None and signal["last_receive_at"] is not None \
            and now - signal["last_receive_at"] < self.limits.input_wait_seconds
        if blocked and not bytes_recent and now - recent >= self.limits.input_wait_seconds:
            self.input_blocked_since = self.input_blocked_since or now
            if now - self.input_blocked_since >= self.limits.input_wait_seconds and self.pending is None:
                self._set_state("waiting_for_input", now, note="waiting for terminal input")
                self.pending = _stop("job_waiting_input", "waiting_for_input",
                                     "A job process is waiting for terminal input and nothing else is happening")
        else:
            self.input_blocked_since = None

    # The live view --------------------------------------------------------------------------------------
    def _set_state(self, state: str, now: float, *, note: str | None = None, step: str | None = None) -> None:
        if state != self.state or step is not None:
            self.state, self.state_since = state, now
            self.note = note
            self._emit(step)

    def _emit(self, step: str | None = None) -> None:
        if self.on_state is None:
            return
        try:
            self.on_state({"state": self.state, "note": self.note, "step": step,
                           "for_seconds": round(self.clock() - self.state_since, 1), "steps": self.steps,
                           "retries": self.retries_total})
        except Exception:
            pass

    def summary(self) -> dict:
        now = self.clock()
        return {"seconds": round(now - self.started_at, 3), "state": self.state, "events": self.events,
                "steps": self.steps, "retries": self.retries_total, "stopped_by": self.stopped_by,
                "longest_model_gap_s": round(self.longest_model_gap, 3),
                "longest_tool_run_s": round(self.longest_tool_run, 3),
                "longest_quiet_s": round(self.longest_quiet, 3), "kept_by_bytes": self.kept_by_bytes,
                "ceiling_extensions": self.ceiling_extensions, "new_steps": self.new_steps,
                "since_new_step_s": (None if self.new_ground_at is None else round(now - self.new_ground_at, 3)),
                # Source320a: the job's longest stretch without new ground (what the route's window is learned
                # from), the window that applied and its basis, and a stop's own words.
                "longest_no_new_s": round(max(self.longest_no_new, self._no_new(now)), 3),
                "window_s": round(self.window_seconds, 3),
                "window_basis": self.window_basis if self.window is not None else "start",
                "stop_said": self.stop_said,
                # Source327a (item 3): how many samples had a process reading that could not be taken.
                "unread_samples": self.unread_samples,
                "failure": self.failure_facts()}

    def failure_facts(self) -> dict | None:
        """failfact1: the connection failure's facts for the rows, or None when the model connection never failed.
        Fix round (1): only for the call that finally failed: the job stopped on a connection failure; a job that
        succeeded, was cancelled or stopped for another reason carries none."""
        if self.failure_kind is None or self.stopped_by not in _CONNECTION_STOPS | _NAMED_STOPS:
            return None
        return {"failure_kind": self.failure_kind, "http_status": self.failure_status, "attempts": self.attempts,
                "attempt_seconds": list(self.attempt_seconds),
                **({"retry_label": self.retry_label} if self.retry_label else {})}
