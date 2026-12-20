"""Watch one model call as it runs, whichever route carries it.

A route reports what it sees and this decides what that means, so the rules live in one place. A call
hasn't started, is thinking, is writing, or has gone quiet. A route that can't tell thinking from writing
reports only `alive`, which proves the connection and nothing else.

`timeout_seconds` on a route is the backstop for a call with no text yet. Once text arrives, a clock
doesn't end the call: going quiet does, or the turn's own budget through its cancellation signal.

A stop raises `timeout`, so every path that already handles a timed-out call handles this one: its
retry, its saved output and its failure record. `watch_reason` says which limit ended it.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Callable

from .log_failure_note import note_failure
from .model_provider import ModelProviderError


@dataclass(frozen=True)
class WatchLimits:
    first_event: float | None  # None: nothing may be expected yet, as with a local model loading.
    quiet: float
    thinking: float
    stop_thinking: bool = False  # Recorded only, until the failure table has a next step for it.
    enforce: bool = True  # False: record only, a route's first stage. `would_stop` names the limit; nothing stops.
    # thinkfit1: the thinking a local call's reply leaves room for, in streamed thinking pieces (about one token each):
    # its reply size less the smallest answer its route has written (model_thinking.local_limits). Past it with nothing
    # written, the call can't answer and is ended at once.
    thinking_tokens: int | None = None


# First values. `P81-GROK-STREAM.txt`: first thought at 2.5 s and a 35.0 s silent gap inside thinking.
# `P81-CALL-TABLE.txt`: real calls reach first text within 166.1 s. The watcher's records tune these.
# The start limit covers a process that prints nothing at all. A cold disk after a restart is slow, and a stop costs a retry.
CLI_LIMITS = WatchLimits(first_event=120.0, quiet=120.0, thinking=200.0)
HOSTED_LIMITS = WatchLimits(first_event=30.0, quiet=120.0, thinking=200.0)
LOCAL_LIMITS = WatchLimits(first_event=None, quiet=120.0, thinking=200.0)


def learned_limits(base: WatchLimits, *, deadline: float, route: str, model: str | None, kind: str, effort: str,
                   request, route_key: str | None = None) -> tuple[WatchLimits, dict]:
    """A hosted or CLI call's first event and quiet limits from its key's own calls (model_call_record
    watch_samples and watch_limit), and the basis its row shows. They may only rise above `base`, never past
    `deadline`, the route's saved limit that already ends a call with no text: learned from healthy calls, or
    probing one step (twice the limit that cut the key's latest calls); a lower learned value is the basis's shadow
    only. `route_key` (model_call_record.route_identity) keeps two endpoints or logins of one provider apart. With
    too few calls and no stop to probe after, no record, or any trouble: `base` exactly. If the record was busy, only
    the rows not yet written count and the basis says `reason: record_busy`. Never raises."""
    basis = {"first_event_basis": "fixed", "quiet_basis": "fixed", "samples": 0}
    try:
        from .model_call_record import RAISE_MIN_SAMPLES, input_bucket, watch_limit, watch_samples
        from .model_provider import ModelRequest
        if not isinstance(request, ModelRequest):
            return base, basis
        samples = watch_samples(route=route, route_key=route_key, model=model, kind=kind, effort=effort,
                                role="interactive" if request.stream else "worker",
                                bucket=input_bucket(sum(len(message.content) for message in request.messages)))
        if samples is None:
            return base, basis
        if "reason" in samples:
            basis["reason"] = samples["reason"]
        ceiling = float(deadline)
        basis.update(samples=len(samples["first_event"]), samples_needed=RAISE_MIN_SAMPLES, ceiling=ceiling)
        limits = base
        for clock in ("first_event", "quiet"):
            fixed = getattr(base, clock)
            if fixed is None:
                continue
            probe = samples["probe"][clock]
            value, how, shadow = watch_limit(samples[clock], fixed=fixed, ceiling=ceiling,
                                             probe_after=None if probe is None else probe[1])
            limits = replace(limits, **{clock: value})
            basis[f"{clock}_basis"] = how
            if shadow is not None:
                basis[f"shadow_{clock}"] = shadow
            if how == "probing":  # The step, and the limit the newest stop of this clock ran past.
                basis.update({f"{clock}_probe_step": probe[0], f"{clock}_probe_after": probe[1]})
        return limits, basis
    except Exception as noted:
        note_failure("model_call_watch.learned_limits_failed",
                     "A call's watch limits could not be learned from its route's calls; the fixed limits were used.",
                     component="model_call_watch", error=noted, code="learned_limits_failed")
        return base, {"first_event_basis": "fixed", "quiet_basis": "fixed", "samples": 0}


_log = None  # The app's operation log, handed over once at start. Unset in tests and short-lived tools.


def use_log(log) -> None:
    global _log
    _log = log


STOP_WORDS = {  # thinkfit1 (c): what a person reads when the watch ended a local call.
    "no_start": "The local model was loaded and ready but sent nothing in {limit} seconds.",
    "gone_quiet": "The local model stopped sending for {limit} seconds in the middle of its reply.",
    "thinking_too_long": "The local model wrote nothing in {limit} seconds.",
    "thinking_used_reply": ("The local model thought for {pieces} tokens with nothing written, past the {limit} its "
                            "reply had for thinking, leaving less room than the smallest answer this model has "
                            "written; AR ended the call."),
    "saved_limit": "The local model's call reached its time limit of {limit} seconds.",
}


def record_call(watch: "CallWatch | None", *, provider_id: str, request_id: str | None,
                error: BaseException | None = None, model: str | None = None, local: bool = False,
                saved_seconds: float | None = None, prompt_tokens: int | None = None,
                context_tokens: int | None = None) -> None:
    """One row per watched call: what tunes the limits, and which limit ended it. It can't fail a call. thinkfit1 (c):
    on a local route, a call the watch ended also gets one durable row a person can read: which limit, whole numbers."""
    if watch is not None:
        watch.ended = True  # Source307b
    if _log is None or watch is None:
        return
    code = None if error is None else getattr(error, "code", None) or type(error).__name__
    stopped_by = (getattr(error, "watch_reason", None) or getattr(watch, "cut", None)
                  or ("saved_limit" if code == "timeout" else None))
    summary = watch.summary()
    try:  # STEP1-C (C4): the provider's HTTP status the error carries; a raising property loses only this fact.
        status = getattr(error, "status_code", None)
        status = status if type(status) is int and 100 <= status <= 599 else None
    except Exception:
        status = None
    watched = None  # STEP1-G review H10: the watched row as written, which the stop's own row then passes on.
    try:
        from .failure_mark import passing_on, written
        details = {**summary, "stopped_by": stopped_by, "error_code": code,
                   **({"http_status": status} if status is not None else {}),
                   **({} if type(prompt_tokens) is not int else {"prompt_tokens": prompt_tokens, **(
                       {"room_left": context_tokens - prompt_tokens} if type(context_tokens) is int else {})}),
                   **({"watch_limits": watch.applied_limits()}
                      if getattr(watch, "limit_basis", None) is not None else {})}
        # STEP1-G (G-2 c): a failure a row further in already counted (the native CLI's) passes on; else this counts.
        # Review H4: no provider on this path keeps an error object past one call (each raise is new): no stale mark.
        details = passing_on(error, event_type="model_call.watched", outcome=code or "completed", details=details)
        _log.emit(level="INFO", event_type="model_call.watched", component="harness.model-call-watch",
                  message="A model call ended", correlation={"provider_id": provider_id, "model": model, "request_id": request_id},
                  details=details, outcome=code or "completed", durable=False)
        watched = {"event_type": "model_call.watched", "outcome": code or "completed", "details": details}
        written(error, event_type="model_call.watched", outcome=code or "completed", details=details)
    except Exception:
        pass
    if not local or stopped_by not in STOP_WORDS or not watch.limits.enforce:
        return
    limits = watch.limits
    limit = {"no_start": limits.first_event, "gone_quiet": limits.quiet, "thinking_too_long": limits.thinking,
             "thinking_used_reply": limits.thinking_tokens, "saved_limit": saved_seconds}[stopped_by]
    whole = None if limit is None else int(round(limit))
    try:
        _log.emit(level="WARNING", event_type="model_call.local_stopped", component="harness.model-call-watch",
                  message=STOP_WORDS[stopped_by].format(limit=whole, pieces=watch.thinking_pieces),
                  correlation={"provider_id": provider_id, "model": model, "request_id": request_id},
                  details={"stopped_by": stopped_by, "limit": whole,
                           "limit_unit": "thinking_tokens" if stopped_by == "thinking_used_reply" else "seconds",
                           "seconds": int(round(summary["seconds"])), "thinking_tokens": watch.thinking_pieces,
                           "first_event_seconds": (None if summary["first_event_seconds"] is None
                                                   else int(round(summary["first_event_seconds"]))),
                           **_stop_passes_on(watched)},
                  outcome="stopped", durable=True)
    except Exception:
        pass


def _stop_passes_on(watched: dict | None) -> dict:
    """STEP1-G review H10: a local stop's readable row is the same stop the watched row of this call, written just
    before, counted (or passed on): it passes that on. With no watched row written it counts. Never raises."""
    try:
        from .log_failure import failure_of, passed_on_fields
        if watched is None:
            return {}
        details = watched["details"]
        if details.get("failure_passed_on") is True:
            return passed_on_fields(details["passed_on_code"], details["passed_on_kind"])
        block = failure_of(watched)
        return {} if block is None else passed_on_fields(block["code"], block["kind"])
    except Exception:
        return {}


def record_route_state(provider_id: str, row: dict, counted: list | None = None) -> None:
    """A login (or a model) was marked cooling or out, or its mark was cleared. It can't fail a call. Source332a
    review F10: durable, so the record of every mark and clear is kept in AR's own log. Source338a (C): `counted`,
    the failures that made this mark (when, code, status and the task IDs of each call), is logged with it only; the
    saved mark is unchanged. The task IDs of the call that made it come from its task_ids block (B1)."""
    if _log is None:
        return
    try:
        _log.emit(level="INFO", event_type="model_route.marked", component="harness.model-call-watch",
                  message="A login was marked for route choice", correlation={"provider_id": provider_id},
                  details={**row, **({"counted": counted} if counted else {})}, outcome=row["state"], durable=True)
    except Exception:
        pass


def record_step(event_type: str, message: str, provider_id: str | None, details: dict, outcome: str, *,
                correlation: dict | None = None, component: str = "harness.model-call-watch",
                durable: bool = True) -> bool:
    """Source332a review F10: one durable row for a step AR took about an account or a route's limits (a balance
    read, a refusal before sending, a learned limit saved or cleared, Claude's limit facts changing). Typed fields
    only: never a key, a header or response text. It can't fail a call. Source338a: `correlation` adds the task's
    IDs (a task_ids block adds them too, B1); `component` names the part of AR the row is about. A durable row's
    disk sync runs on the log's own thread, so no caller waits for it. STEP1-G (G-1): True only when the log's write
    returned (a writer marks its error only then); False with no log or a failed write."""
    if _log is None:
        return False
    try:
        _log.emit(level="INFO", event_type=event_type, component=component, message=message,
                  correlation={"provider_id": provider_id, **(correlation or {})}, details=details, outcome=outcome,
                  durable=durable)
        return True
    except Exception:
        return False


def app_log():
    """Source338a: the app's operation log for a part of AR that holds none of its own (None in tests and tools)."""
    return _log


def attach_watch(signal, watch) -> None:
    """Source307b: hand a watched call to the signals that judge progress (a step's budget, a workflow's hard end).
    It can't fail a call."""
    attach = getattr(signal, "attach_watch", None)
    if attach is None or watch is None:
        return
    try:
        attach(watch)
    except Exception as noted:
        note_failure("model_call.watch_attach_failed",
                     "A call's watch could not be handed to the step budget; its progress is not seen by that signal.",
                     component="model_call_watch", error=noted, code="watch_not_attached")


def streaming(watch) -> bool:
    """Source307b: the call hasn't ended and saw an event within its quiet window."""
    if watch is None or getattr(watch, "ended", True) or watch.last_event_at is None:
        return False
    return watch._clock() - watch.last_event_at < getattr(watch, "progress_quiet", watch.limits.quiet)


class HardEndGrace:
    """Source307b (auditor): at a hard end (a workflow's catch-all or set ceiling), a call actively streaming gets its
    quiet window once to finish its answer, then the end applies. A quiet call, or no call, gets none."""

    def __init__(self) -> None:
        self.watch = None
        self.until: float | None = None

    def attach_watch(self, watch) -> None:
        self.watch = watch

    def holds(self) -> bool:
        watch = self.watch
        if not streaming(watch):
            return False
        now = watch._clock()
        if self.until is None:
            self.until = now + getattr(watch, "progress_quiet", watch.limits.quiet)
        return now < self.until


class CallWatch:
    """Reported from one thread and checked from the same one or by polling. Only plain assignments cross."""

    def __init__(self, limits: WatchLimits, *, clock: Callable[[], float] = time.monotonic,
                 on_state: Callable[[str], None] | None = None) -> None:
        self.limits = limits
        self._clock = clock
        self.on_state = on_state
        self.started_at = clock()
        from .route_call_line import ADMISSION_WAIT, QUEUE_SECONDS
        self.queue_seconds = QUEUE_SECONDS.get()  # Set only inside a route line's call.
        held = ADMISSION_WAIT.get()
        if held:  # The workload's wait for its lease, on its first call only.
            self.queue_seconds = round((self.queue_seconds or 0.0) + held.pop(), 3)
        self.connected_at: float | None = None
        self.first_event_at: float | None = None
        self.first_text_at: float | None = None
        self.last_event_at: float | None = None
        self.longest_gap = 0.0
        self.state = "starting"
        self.would_stop: str | None = None
        self.ended = False  # Source307b: set when the call ends, so a finished call is never taken for progress.
        self.thinking_pieces = 0  # thinkfit1: streamed thinking pieces before any text.
        self.cut: str | None = None  # thinkfit1: the limit that ended this call; a later check never ends it again.
        self.limit_basis: dict | None = None  # learned_limits' basis, set on hosted and CLI calls; None elsewhere.
        # The quiet window others judge this call's progress by (streaming(), HardEndGrace): the fixed number where a
        # learned or probing one was applied, so a raised watch limit never lengthens a step's budget or a hard end.
        self.progress_quiet = limits.quiet

    def applied_limits(self) -> dict:
        """The first event and quiet limits this call ran with, and whether each was fixed or learned."""
        return {"first_event": self.limits.first_event, "quiet": self.limits.quiet, **(self.limit_basis or {})}

    def _basis_words(self, reason: str) -> str:
        field = {"no_start": "first_event", "gone_quiet": "quiet"}.get(reason)
        basis = self.limit_basis or {}
        how = None if field is None else basis.get(f"{field}_basis")
        if how in ("learned", "observed"):
            return f" (this route's limit, learned from {basis.get('samples')} of its calls)"
        if how == "probing":
            return (f" (this route's limit, raised to probe after {basis.get(f'{field}_probe_step')} stop(s), the "
                    f"newest at {basis.get(f'{field}_probe_after'):.0f} seconds)")
        return ""

    def _move(self, state: str) -> None:
        now = self._clock()
        if self.last_event_at is not None:
            self.longest_gap = max(self.longest_gap, now - self.last_event_at)
        self.last_event_at = now
        if self.first_event_at is None:
            self.first_event_at = now
        if state != self.state:
            self.state = state
            if self.on_state is not None:
                self.on_state(state)

    def alive(self) -> None:
        """A keep-alive: the connection is up. It starts the call but proves no progress."""
        if self.connected_at is None:
            self.connected_at = self._clock()

    def thinking(self) -> None:
        # A thought after text still proves life, but the call stays in writing.
        if self.first_text_at is None:
            self.thinking_pieces += 1
        self._move("thinking" if self.first_text_at is None else "writing")

    def writing(self) -> None:
        self._move("writing")
        if self.first_text_at is None:
            self.first_text_at = self.last_event_at

    @property
    def has_text(self) -> bool:
        return self.first_text_at is not None

    def past_backstop(self, deadline: float) -> bool:
        """`deadline` is the route's saved limit. A visible thinker gets at least the thinking limit."""
        if not self.limits.enforce:
            return self._clock() >= deadline  # Record only: the saved limit is the stop, as it was.
        if self.has_text or self.cut is not None:
            return False
        if self.state == "thinking":
            deadline = max(deadline, self.started_at + self.limits.thinking)
        return self._clock() >= deadline

    def _stop(self, reason: str, message: str) -> None:
        if not self.limits.enforce:
            self.would_stop = self.would_stop or reason
            return
        self.cut = reason
        error = ModelProviderError("timeout", message + self._basis_words(reason))
        error.watch_reason = reason
        raise error

    def check(self) -> None:
        if self.cut is not None:
            return  # Already ended: the call is being closed.
        now = self._clock()
        limits = self.limits
        if (self.first_event_at is None and self.connected_at is None and limits.first_event is not None
                and now - self.started_at >= limits.first_event):
            self._stop("no_start", f"The model sent nothing in {limits.first_event:.0f} seconds")
        # A keep-alive doesn't reset this. Local routes wait for a first event: a big prompt can take minutes.
        since = self.last_event_at if self.last_event_at is not None else (
            None if limits.first_event is None else self.connected_at)
        if since is not None and now - since >= limits.quiet:
            self._stop("gone_quiet", f"The model went quiet for {limits.quiet:.0f} seconds")
        if limits.stop_thinking and self.first_text_at is None and now - self.started_at >= limits.thinking:
            self._stop("thinking_too_long", f"The model wrote nothing in {limits.thinking:.0f} seconds")
        if (limits.thinking_tokens is not None and self.first_text_at is None
                and self.thinking_pieces > limits.thinking_tokens):
            self._stop("thinking_used_reply", f"The model thought for {self.thinking_pieces} tokens with nothing "
                                              f"written, past the {limits.thinking_tokens} its reply had for "
                                              f"thinking: less room is left than its smallest answer")

    def summary(self) -> dict:
        """Seconds from the start of the call, for the record that tunes the limits."""
        def since(value):
            return None if value is None else round(value - self.started_at, 3)
        now = self._clock()
        tail = 0.0 if self.last_event_at is None else now - self.last_event_at
        row = {"state": self.state, "seconds": round(now - self.started_at, 3),
               "first_event_seconds": since(self.first_event_at), "first_text_seconds": since(self.first_text_at),
               "longest_gap_seconds": round(max(self.longest_gap, tail), 3)}
        if not self.limits.enforce:
            row["would_stop"] = self.would_stop
        if self.limits.thinking_tokens is not None:  # Only where a reserve applies: the row keeps its shape elsewhere.
            row["thinking_pieces"] = self.thinking_pieces
            row["thinking_room"] = self.limits.thinking_tokens
        if self.queue_seconds is not None:
            row["queue_seconds"] = self.queue_seconds
        return row
