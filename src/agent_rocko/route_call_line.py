"""One route's line for model calls: use a free slot now, otherwise wait for a turn.

The route owner keeps its slot count and makes the final check, outside this module's lock, so its stop,
route-change and health checks run again on every attempt and no owner lock is held during a wait. The
line only decides who asks next: admission classes other than batch first, then arrival order, except
that one waiting batch call goes after each protected call so that children still make progress.
A wait stops a phase budget's clock. There is no time limit of its own, because every holder is capped by
its call timeout: Stop, shutdown, the workflow deadline and the resource lease end a wait.
"""
from __future__ import annotations

import bisect
import math
import contextvars
import itertools
import threading
import time
from contextlib import contextmanager

from .model_cancellation import raise_model_cancellation
from .step_lease import current as current_step_lease
from .model_provider import ModelProviderError, ModelRouteBusy

_TICK_SECONDS = 0.25  # Only a fallback; a release or a departure wakes the line at once.
_CALL_CLASS = contextvars.ContextVar("route_call_class", default=("batch", None))


@contextmanager
def route_call_class(name, lease_expires_at_ns=None):
    """Name the admission class and lease end of the model call made on this thread."""
    token = _CALL_CLASS.set((name, lease_expires_at_ns))
    try:
        yield
    finally:
        _CALL_CLASS.reset(token)


QUEUE_SECONDS = contextvars.ContextVar("route_call_queue_seconds", default=None)
# Source337a: a caller's own list; each call it makes adds (seconds it waited in its route's line, of them seconds the
# route's own cooldown kept it out). R3: only the second is the route's fault; a wait for a free slot is no one's.
WAITS = contextvars.ContextVar("route_call_waits", default=None)
# A workload's wait for its lease, in a one-item list its first model call takes (Source128).
ADMISSION_WAIT = contextvars.ContextVar("workload_admission_wait", default=None)
_monotonic = time.monotonic  # Its own reference: timing a wait must never fail the call.


def _timed(call):
    """Time the wait from arrival to a slot; the call's watch reads it as queue_seconds while the call runs."""
    started = _monotonic()

    def timed(entered):
        def mark():
            QUEUE_SECONDS.set(round(_monotonic() - started, 3))
            entered()
        token = QUEUE_SECONDS.set(None)
        try:
            return call(mark)
        finally:
            QUEUE_SECONDS.reset(token)
    return timed


class RouteCallLine:
    def __init__(self):
        self._changed = threading.Condition()
        self._waiting = {}
        self._deferred = {}
        self._after_protected = {}
        self._changes = 0
        self._arrivals = itertools.count()

    def waiting(self, key=None):
        with self._changed:
            return len(self._waiting.get(key, ()))

    def released(self):
        """A slot came free. Waking is optional; a waiter would still see it on its next tick."""
        with self._changed:
            self._deferred.clear()
            self._changes += 1
            self._changed.notify_all()

    def _next(self, key):
        line = self._waiting[key]
        deferred = self._deferred.get(key)
        eligible = [t for t in line if not deferred or t not in deferred]
        if not eligible:
            if deferred:
                deferred.clear()
            eligible = line
        if eligible[0][0] >= 0 and self._after_protected.get(key) and eligible[-1][0] == 1:
            return next(ticket for ticket in eligible if ticket[0] == 1)
        return eligible[0]

    def _defer(self, key, ticket):
        """Yield head-of-line only for caller-specific blocks (cooldown or per-model slot cap)."""
        with self._changed:
            line = self._waiting.get(key)
            if not line or ticket not in line:
                return
            deferred = self._deferred.setdefault(key, set())
            deferred.add(ticket)
            if any(other not in deferred for other in line):
                self._changes += 1
                self._changed.notify_all()

    def attempt(self, key=None, *, call, busy, cancellation=None, stop=None, ready=None, cooldown_left=None,
                call_timeout_seconds=None, master=False, on_wait=None):
        """Return `call(entered)` when it gets in.

        `call` raises `busy` while the route is full and calls `entered()` as soon as it holds a slot.
        After that a busy error is a real failure, never retried, since work may have started.
        `ready` is an optional cheap check, for owners whose `call` is too costly to repeat.
        `cooldown_left` optionally gives the seconds a rate limit still blocks the route.
        A waiting call leaves once its lease no longer outlasts that wait plus `call_timeout_seconds`: a late
        result would be refused after its tokens were spent. It leaves as a busy route, so a repair round can
        retry it. A cooldown is checked before any waiting, so a hopeless call never sits out its lease.
        With no cancellation signal nothing could end a wait, so the caller gets an immediate answer.
        """
        call = _timed(call)
        if cancellation is None:
            return call(lambda: None)
        admission_class, lease_expires_at_ns = _CALL_CLASS.get()
        step_lease = current_step_lease()  # Source307b part 2: a renewal moves the lease's end while this call waits

        def lease_end():
            if lease_expires_at_ns is None or step_lease is None:
                return lease_expires_at_ns
            return max(lease_expires_at_ns, step_lease.expires_at_ns)
        ticket = (-1 if master else 1 if admission_class == "batch" else 0, next(self._arrivals))
        hold_clock = getattr(cancellation, "hold_clock", None)
        resume_clock = None
        waited = False
        left = False
        arrived, cooled, since = _monotonic(), 0.0, None  # Source337a R3: time spent while the route cooled.

        def leave():
            nonlocal left
            if resume_clock is not None:
                resume_clock()
            with self._changed:
                if left:
                    return
                left = True
                line = self._waiting[key]
                line.remove(ticket)
                deferred = self._deferred.get(key)
                if deferred is not None:
                    deferred.discard(ticket)
                if not line:
                    del self._waiting[key]
                    self._deferred.pop(key, None)
                self._changes += 1
                self._changed.notify_all()

        def entered():
            waits = WAITS.get()
            if waits is not None:
                waits.append((_monotonic() - arrived, cooled))
            with self._changed:
                self._after_protected[key] = ticket[0] == 0
            leave()

        with self._changed:
            bisect.insort(self._waiting.setdefault(key, []), ticket)
        try:
            while True:
                if cancellation.is_set():
                    raise_model_cancellation(cancellation)
                cooldown = 0.0 if cooldown_left is None else cooldown_left()
                now = _monotonic()
                cooled, since = cooled + (0.0 if since is None else now - since), (now if cooldown else None)
                if ((waited or cooldown) and lease_expires_at_ns is not None and call_timeout_seconds is not None
                        and lease_end() - time.time_ns() < (cooldown + call_timeout_seconds) * 1_000_000_000):
                    raise ModelRouteBusy(
                        f"This route is cooling down for another {math.ceil(cooldown)} seconds after a rate limit, "
                        "longer than this request's resource lease allows. Nothing was sent to the model."
                        if cooldown else "This request's resource lease is too short to wait for its route and "
                        "finish a call. Nothing was sent to the model.")
                stopping = stop is not None and stop.is_set()
                with self._changed:
                    seen = self._changes
                    turn = self._next(key) == ticket
                if stopping or turn:
                    if not stopping and ready is not None and not ready():
                        self._defer(key, ticket)
                    else:
                        try:
                            return call(entered)
                        except busy as error:
                            if stopping or left:
                                raise
                            if on_wait is not None:
                                on_wait(error)
                            if getattr(error, "defer_only_self", False):
                                self._defer(key, ticket)
                        except ModelProviderError as error:
                            # Another call can start a cooldown between ready() and slot admission.
                            if (stopping or left or error.status_code != 429
                                    or cooldown_left is None or not cooldown_left()):
                                raise
                            self._defer(key, ticket)
                waited = True
                if resume_clock is None and hold_clock is not None:
                    resume_clock = hold_clock()
                with self._changed:
                    if self._changes == seen:
                        self._changed.wait(_TICK_SECONDS)
        finally:
            leave()
